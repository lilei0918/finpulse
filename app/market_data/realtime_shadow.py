"""Optional Cryptofeed realtime shadow capture.

This is a migration/safety surface, not a second production feed.  It is only
started when ``FINPULSE_MARKET_DATA_V2_REALTIME=shadow`` and never feeds the V1
broadcaster.  It records event counts/last values for the health center and
deliberately does not write raw trades into the authoritative store yet.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Any, Callable, Iterable, Optional

from .cryptofeed_feed import CryptofeedRealtime
from .model import LiquidationEvent

log = logging.getLogger(__name__)

# A trade and the V1 ticker are different ingestion paths.  Require them to be
# within one second, and flag only clearly larger price differences; normal
# propagation lag remains visible in max_bps but is not a data-quality failure.
MAX_COMPARE_AGE_MS = 1_000
MISMATCH_BPS = 10.0


class RealtimeShadow:
    def __init__(self, instruments: Iterable[Any], *,
                 channels: Optional[list[str]] = None,
                 feed_factory: Optional[Callable[..., Any]] = None,
                 store: Optional[Any] = None,
                 authoritative: bool = False,
                 snapshot_provider: Optional[Callable[[], dict]] = None,
                 tick_keys: Optional[dict[str, list[str]]] = None) -> None:
        self.instruments = [inst for inst in instruments if inst.is_perp]
        self.channels = channels or ["trades"]
        self.feed_factory = feed_factory or CryptofeedRealtime
        self.store = store
        self.authoritative = authoritative
        self.snapshot_provider = snapshot_provider
        self.tick_keys = tick_keys or {}
        self._symbols = {inst.ccxt_symbol: inst.native_symbol for inst in self.instruments}
        self.quote_compare = {"compared": 0, "mismatched": 0, "max_bps": 0.0,
                              "sum_bps": 0.0, "skipped_stale": 0, "last": None}
        self._quote_by_symbol: dict[str, dict] = {}
        self._flush_task: Optional[asyncio.Task] = None
        self.feeds: list[Any] = []
        self.events = 0
        self.errors = 0
        self.last_event: Optional[dict] = None
        self.events_by_type: dict[str, int] = {}
        self._recent: deque[dict] = deque(maxlen=500)
        self._task: Optional[asyncio.Task] = None

    def _on_event(self, payload: dict) -> None:
        self.events += 1
        kind = str(payload.get("type") or "unknown")
        self.events_by_type[kind] = self.events_by_type.get(kind, 0) + 1
        self.last_event = payload
        self._recent.append(payload)
        if kind == "trade" and self.snapshot_provider is not None:
            self._compare_quote(payload)
        if (self.store is not None and kind == "liquidation"
                and payload.get("price") is not None):
            exchange = "binance" if payload.get("exchange") == "binanceusdm" else payload.get("exchange")
            market_type = "usdm_perp" if exchange == "binance" else "okx_swap"
            symbol = self._symbols.get(str(payload.get("symbol")), str(payload.get("symbol")))
            event = LiquidationEvent(
                ts=int(payload["ts"]), side=str(payload.get("side") or ""),
                price=payload.get("price"), quantity=payload.get("amount"),
                notional=payload.get("notional"),
                source=str(payload.get("source") or "cryptofeed"),
                exchange_event_id=str(payload.get("id") or ""),
                raw=payload,
            )
            try:
                self.store.write_liquidations(exchange, market_type, symbol, [event])
            except Exception as exc:  # noqa: BLE001
                self.errors += 1
                log.warning("Cryptofeed 强平落库失败: %s", exc)

    def _compare_quote(self, payload: dict) -> None:
        """Compare Cryptofeed trade price with the current V1 tick (shadow only)."""
        price = payload.get("price")
        if price is None:
            return
        native = self._symbols.get(str(payload.get("symbol")), str(payload.get("symbol")))
        try:
            ticks = (self.snapshot_provider() or {}).get("ticks") or {}
        except Exception:  # noqa: BLE001
            return
        compare = self.quote_compare
        for key in self.tick_keys.get(native, []):
            tick = ticks.get(key)
            if not isinstance(tick, dict):
                continue
            old = tick.get("price")
            if old in (None, 0):
                continue
            tick_ts = tick.get("ts_exchange")
            event_ts = payload.get("ts")
            # Compare only ticks generated at (approximately) the same instant.
            # V1 is a 1s broadcaster; a 2s window avoids counting normal
            # REST/trade propagation lag as a data mismatch.
            if tick_ts is not None and event_ts is not None:
                if abs(int(event_ts) - int(tick_ts)) > MAX_COMPARE_AGE_MS:
                    compare["skipped_stale"] = compare.get("skipped_stale", 0) + 1
                    return
            bps = abs(float(price) - float(old)) / abs(float(old)) * 10_000
            compare["compared"] += 1
            compare["max_bps"] = max(compare["max_bps"], bps)
            compare["sum_bps"] += bps
            if bps > MISMATCH_BPS:  # >0.1% is a migration mismatch, not normal tick timing
                compare["mismatched"] += 1
            compare["last"] = {"native_symbol": native, "v1_price": old,
                              "cryptofeed_price": float(price), "diff_bps": round(bps, 3),
                              "v1_ts": tick.get("ts_exchange")}
            slot = self._quote_by_symbol.setdefault(native, {
                "compared": 0, "mismatched": 0, "sum_bps": 0.0, "max_bps": 0.0,
                "last_v1": old, "last_cryptofeed": float(price), "last_ts": payload.get("ts")})
            slot["compared"] += 1
            slot["mismatched"] += 1 if bps > MISMATCH_BPS else 0
            slot["sum_bps"] += bps
            slot["max_bps"] = max(slot["max_bps"], bps)
            slot["last_v1"] = old
            slot["last_cryptofeed"] = float(price)
            slot["last_ts"] = payload.get("ts")
            return

    async def _flush_quotes(self) -> None:
        if self.store is None or not self._quote_by_symbol:
            return
        batch = self._quote_by_symbol
        self._quote_by_symbol = {}
        try:
            for symbol, stats in batch.items():
                hour_ts = int(time.time() * 1000) // 3_600_000 * 3_600_000
                self.store.record_shadow_quotes(
                    symbol, hour_ts=hour_ts, compared=int(stats["compared"]),
                    mismatched=int(stats["mismatched"]), sum_bps=float(stats["sum_bps"]),
                    max_bps=float(stats["max_bps"]), last_v1=stats.get("last_v1"),
                    last_cryptofeed=stats.get("last_cryptofeed"),
                    last_ts=stats.get("last_ts"))
        except Exception as exc:  # noqa: BLE001
            self.errors += 1
            log.warning("Cryptofeed 影子统计落库失败: %s", exc)

    async def _flush_loop(self) -> None:
        while True:
            await asyncio.sleep(15)
            await self._flush_quotes()

    async def start(self) -> None:
        if self._task and not self._task.done():
            return

        async def run() -> None:
            for exchange, symbols in self._group():
                try:
                    feed = self.feed_factory(
                        exchange=exchange, symbols=symbols, channels=self.channels,
                        loop=asyncio.get_running_loop(), on_event=self._on_event)
                    await feed.start()
                    self.feeds.append(feed)
                except Exception as exc:  # noqa: BLE001
                    self.errors += 1
                    log.warning("Cryptofeed shadow 启动失败 %s: %s", exchange, exc)
            while True:
                await asyncio.sleep(60)

        self._task = asyncio.create_task(run(), name="v2-realtime-shadow")
        if self.store is not None:
            self._flush_task = asyncio.create_task(
                self._flush_loop(), name="v2-shadow-quote-flush")
        log.info("Cryptofeed shadow 已启动：%d 个永续标的", len(self.instruments))

    def _group(self):
        groups: dict[str, list[str]] = {}
        for inst in self.instruments:
            exchange = "binanceusdm" if inst.exchange == "binance" else "okx"
            groups.setdefault(exchange, []).append(inst.ccxt_symbol)
        return groups.items()

    async def stop(self) -> None:
        await self._flush_quotes()
        if self._flush_task is not None:
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass
            self._flush_task = None
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        for feed in self.feeds:
            try:
                await feed.stop()
            except Exception:  # noqa: BLE001
                pass
        self.feeds.clear()

    def snapshot(self) -> dict:
        return {
            "enabled": self._task is not None and not self._task.done(),
            "events": self.events,
            "errors": self.errors,
            "events_by_type": dict(self.events_by_type),
            "last_event": self.last_event,
            "feeds": [feed.stats.to_dict() for feed in self.feeds],
            "server_ts": int(time.time() * 1000),
            "authoritative": self.authoritative,
            "quote_compare": {**self.quote_compare,
                              "avg_bps": round(self.quote_compare["sum_bps"] / self.quote_compare["compared"], 3)
                              if self.quote_compare["compared"] else None},
        }
