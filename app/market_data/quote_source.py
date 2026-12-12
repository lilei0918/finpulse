"""Cryptofeed-backed authoritative crypto quote source (opt-in).

This source is a drop-in replacement for the BinanceFuturesSource quote role:
- Cryptofeed provides trades, funding/mark, open interest and book ticker events.
- CCXT provides the 24h ticker metadata (percentage/volume/quote volume).
- Kline history and indicators remain owned by the V2 REST/history paths.

It is enabled only with ``FINPULSE_MARKET_DATA_V2_QUOTES=v2`` and requires
Python 3.13 + cryptofeed 3.x.  The V1 source must not be started at the same time.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional

from ..models import QUALITY_REALTIME, SESSION_247, SourceStatus, Tick
from ..sources.base import DataSource, EmitFn, now_ms
from ..paths import env
from .cryptofeed_feed import CryptofeedRealtime
from .instruments import instrument_for_source
from .model import as_float

log = logging.getLogger(__name__)

#: 451 / 403 是地域或合规限制，重连不会改变结果；短重试只会持续打接口。
_LEGAL_MARKERS = ("451", "legal", "restricted location", "restricted")


def _is_legal_restriction(detail: str | None) -> bool:
    text = str(detail or "").lower()
    return any(marker in text for marker in _LEGAL_MARKERS)


def _transient_restart_delay(failures: int) -> float:
    """短断线快重连：5/10/20/40/60 秒，避免 15 秒固定节奏。"""
    return min(60.0, 5.0 * (2 ** max(0, min(failures - 1, 4))))


class CryptofeedQuoteSource(DataSource):
    name = "binance_futures"
    source_kinds = ("binance_futures",)

    def __init__(self, items, status_cb, adapter, *, ticker_interval_s: float = 20.0,
                 exchange: str = "binanceusdm", name: str = "binance_futures",
                 source_kinds: tuple[str, ...] = ("binance_futures",),
                 should_pause: Any = None, is_legal: Any = None,
                 on_recovered: Any = None) -> None:
        self.status_cb = status_cb
        self.adapter = adapter
        self.ticker_interval_s = ticker_interval_s
        self.exchange = exchange
        self.name = name
        self.source_kinds = source_kinds
        self.items = [it for it in items if it.source in source_kinds]
        self.by_symbol: dict[str, list] = {}
        self.instruments = {}
        for item in self.items:
            self.by_symbol.setdefault(item.symbol, []).append(item)
            if item.symbol not in self.instruments:
                inst = instrument_for_source(item.symbol, item.source)
                if inst is not None:
                    self.instruments[item.symbol] = inst
        self._emit: Optional[EmitFn] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._feed: Optional[CryptofeedRealtime] = None
        self._task: Optional[asyncio.Task] = None
        self._connected = False
        self._last_msg: Optional[int] = None
        self._errors = 0
        self._reconnects = 0
        self._detail = "stopped"
        self._ticker_ok = False
        # 封禁期间不要重启 feed：cryptofeed 启动时会调 /fapi/v1/exchangeInfo，
        # 它走自己的 aiohttp，绕过我们的限频门 —— 重启一次就多一次 418，
        # 实测 supervisor 15 秒重试会把封禁越拖越久。
        self._should_pause = should_pause
        self._is_legal = is_legal
        self._on_recovered = on_recovered
        self._restart_lock = asyncio.Lock()
        self._supervisor_task: Optional[asyncio.Task] = None
        self._failures = 0
        self._legal_logged = False

    def status(self) -> SourceStatus:
        feed_stats = self._feed.stats if self._feed is not None else None
        return SourceStatus(
            name=self.name, connected=self._connected,
            last_msg_ts=self._last_msg, error_count=self._errors,
            reconnects=self._reconnects, detail=self._detail,
            msg_count=feed_stats.messages if feed_stats else 0,
        )

    def health(self) -> tuple[bool, str]:
        if not self._connected:
            return False, self._detail or "disconnected"
        return True, "cryptofeed"

    def _push(self) -> None:
        self.status_cb(self.status())

    def _emit_all(self, symbol: str, **fields) -> None:
        if self._emit is None:
            return
        for item in self.by_symbol.get(symbol, []):
            fields_for_item = dict(fields)
            fields_for_item.setdefault("source", self.name)
            self._emit(Tick(
                key=item.key, source=self.name, symbol=symbol, market=item.market,
                quality=QUALITY_REALTIME, session=SESSION_247,
                ts_exchange=fields_for_item.pop("ts_exchange", None),
                **{k: v for k, v in fields_for_item.items()
                   if k in ("price", "change_pct", "bid", "ask", "volume", "extra")},
            ))

    async def _create_feed(self) -> None:
        # funding / open_interest 这两个频道由 cryptofeed 走 REST 轮询
        # （日志里的 "polling /fapi/v1/openInterest" 就是它），是 418 限频的
        # 主要来源之一。用户关掉衍生品指标后就不再订阅。
        derivative_channels = env("DERIVATIVES", "1") not in ("0", "false", "no")
        channels = ["trades", "ticker"]
        if derivative_channels and self.exchange != "binance":
            channels = ["trades", "funding", "open_interest", "ticker"]
        self._feed = CryptofeedRealtime(
            exchange=self.exchange, symbols=list(self.by_symbol),
            channels=channels,
            loop=self._loop, on_event=self._on_event,
        )
        await self._feed.start()

    def _on_event(self, payload: dict) -> None:
        self._last_msg = int(payload.get("received_at") or now_ms())
        self._failures = 0
        # 出口 IP/地区恢复后 feed 可能先于探测恢复：拿到真实消息就立即清
        # 旧 451 记录，恢复 ticker 和回切，不再被历史 legal 状态压制。
        if self._legal_logged or (self._is_legal is not None and self._is_legal()):
            if self._on_recovered is not None:
                try:
                    self._on_recovered()
                except Exception:  # noqa: BLE001
                    pass
            self._legal_logged = False
        symbol = str(payload.get("symbol") or "")
        if symbol not in self.by_symbol:
            return
        kind = payload.get("type")
        if kind == "trade":
            self._connected = True
            self._ticker_ok = True
            self._emit_all(symbol, price=payload.get("price"),
                           ts_exchange=payload.get("ts"))
        elif kind == "ticker":
            self._emit_all(symbol, bid=payload.get("bid"), ask=payload.get("ask"),
                           ts_exchange=payload.get("ts"))
        elif kind == "funding":
            raw = payload.get("raw") if isinstance(payload.get("raw"), dict) else {}
            extra = {
                "mark_price": payload.get("mark_price"),
                "index_price": as_float(raw.get("i")),
                "funding_rate": payload.get("rate"),
                "next_funding_ts": int(raw.get("T") or 0) or None,
                "mark_ts": payload.get("ts"),
            }
            self._emit_all(symbol, extra={k: v for k, v in extra.items() if v is not None},
                           ts_exchange=payload.get("ts"))
        elif kind == "open_interest":
            self._emit_all(symbol, extra={"open_interest": payload.get("amount"),
                                          "oi_ts": payload.get("ts")})
        self._push()

    async def start(self, emit: EmitFn) -> None:
        if self._feed is not None:
            return
        self._emit = emit
        self._loop = asyncio.get_running_loop()
        await self._create_feed()
        self._task = asyncio.create_task(self._ticker_loop(), name="v2-quote-ticker")
        self._supervisor_task = asyncio.create_task(
            self._supervisor_loop(), name="v2-quote-supervisor")
        self._detail = "starting cryptofeed"
        log.info("[%s] V2 Cryptofeed quote source 启动：%d 个品种",
                 self.name, len(self.by_symbol))
        self._push()

    async def stop(self) -> None:
        if self._supervisor_task is not None:
            self._supervisor_task.cancel()
            await asyncio.gather(self._supervisor_task, return_exceptions=True)
            self._supervisor_task = None
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._feed is not None:
            await self._feed.stop()
            self._feed = None
        self._connected = False
        self._detail = "stopped"
        self._push()

    async def _probe_recovery(self) -> bool:
        """451 期间的轻量探测：一次公开 ticker 即可判断出口 IP 是否恢复。"""
        if self.adapter is None or not self.instruments:
            return False
        inst = next(iter(self.instruments.values()))
        try:
            await self.adapter.fetch_ticker(inst)
            return True
        except Exception:  # noqa: BLE001 - 451/网络错误都继续等
            return False

    async def _supervisor_loop(self) -> None:
        while True:
            # 短断线用 5 秒巡检，不再固定 15 秒才动。
            await asyncio.sleep(5)
            feed = self._feed
            if feed is None or feed.is_alive():
                continue
            self._connected = False
            detail = str(getattr(feed.stats, "detail", "") or "")
            now = time.monotonic()
            legal = (_is_legal_restriction(detail)
                     or bool(self._is_legal is not None and self._is_legal()))
            if legal:
                # 不重启 cryptofeed（它启动必打 exchangeInfo，451 时只会刷错误）；
                # 每 15 秒用轻量 CCXT ticker 探测。IP/地区恢复后立即清 legal 并拉起 feed。
                if not self._legal_logged:
                    self._legal_logged = True
                    log.warning("[%s] Binance 451，每 15 秒探测，恢复后立即回切", self.name)
                self._detail = "451 地域限制：每 15 秒探测恢复"
                self._push()
                recovered = await self._probe_recovery()
                if not recovered:
                    await asyncio.sleep(15)
                    continue
                if self._on_recovered is not None:
                    try:
                        self._on_recovered()
                    except Exception:  # noqa: BLE001
                        pass
                self._legal_logged = False
                log.info("[%s] 451 已恢复，立即重启 Binance feed", self.name)
            if self._should_pause is not None and self._should_pause():
                # 418/429 封禁中：保持静默，等解禁后再拉起，避免持续制造请求。
                self._detail = "banned: 暂停重启"
                self._push()
                await asyncio.sleep(60)
                continue
            self._failures += 1
            self._reconnects += 1
            self._detail = "cryptofeed restarting"
            self._push()
            try:
                async with self._restart_lock:
                    await feed.stop()
                    if self._emit is not None:
                        await self._create_feed()
                log.warning("[%s] Cryptofeed feed 已重启（第 %d 次）",
                            self.name, self._failures)
            except Exception as exc:  # noqa: BLE001
                self._errors += 1
                self._detail = f"restart failed: {type(exc).__name__}"
                log.warning("[%s] Cryptofeed 重启失败: %s", self.name, exc)
            delay = _transient_restart_delay(self._failures)
            await asyncio.sleep(delay)

    async def _ticker_loop(self) -> None:
        await asyncio.sleep(2)
        while True:
            if self._is_legal is not None and self._is_legal():
                # 451 地域限制期间继续请求只会刷日志，也让 legal 记录永不过期。
                self._detail = "451 地域限制：仅使用 WebSocket/归档/OKX 通道"
                self._push()
                await asyncio.sleep(60)
                continue
            for symbol, inst in self.instruments.items():
                try:
                    ticker = await self.adapter.fetch_ticker(inst)
                    extra = {}
                    if ticker.get("quote_volume") is not None:
                        extra["turnover"] = ticker["quote_volume"]
                    self._emit_all(
                        symbol, price=ticker.get("price"),
                        change_pct=ticker.get("change_pct"),
                        volume=ticker.get("volume"), extra=extra or None,
                        ts_exchange=ticker.get("ts"),
                    )
                    self._ticker_ok = True
                except Exception as exc:  # noqa: BLE001 - per-symbol failure only
                    self._errors += 1
                    log.debug("[%s] V2 ticker %s 失败: %s", self.name, symbol, exc)
            self._connected = self._feed is not None and self._feed.stats.connected
            self._detail = "cryptofeed+ticker" if self._connected else "ticker only"
            self._push()
            await asyncio.sleep(self.ticker_interval_s)

    def sync_items(self, items) -> None:
        """Config watcher hook: rebuild subscriptions on the running loop."""
        self.items = [it for it in items if it.source in self.source_kinds]
        self._rebuild_map()
        self._schedule_restart()

    def _rebuild_map(self) -> None:
        self.by_symbol = {}
        self.instruments = {}
        for item in self.items:
            self.by_symbol.setdefault(item.symbol, []).append(item)
            inst = instrument_for_source(item.symbol, item.source)
            if inst is not None:
                self.instruments[item.symbol] = inst

    def _schedule_restart(self) -> None:
        if self._loop is None or self._feed is None:
            return

        async def restart() -> None:
            async with self._restart_lock:
                emit = self._emit
                await self.stop()
                if emit is not None:
                    await self.start(emit)

        try:
            self._loop.call_soon_threadsafe(lambda: asyncio.create_task(restart()))
        except RuntimeError:
            pass

    def add_item(self, item) -> bool:
        if item.source not in self.source_kinds:
            return False
        if item.key in {it.key for it in self.items}:
            return False
        self.items.append(item)
        self.by_symbol.setdefault(item.symbol, []).append(item)
        inst = instrument_for_source(item.symbol, item.source)
        if inst is not None:
            self.instruments[item.symbol] = inst
        self._schedule_restart()
        return True

    def remove_item(self, key: str) -> bool:
        before = len(self.items)
        self.items = [it for it in self.items if it.key != key]
        if len(self.items) == before:
            return False
        self._rebuild_map()
        self._schedule_restart()
        return True
