"""Async CCXT adapter with a single exchange pool and explicit rate budget.

CCXT is the only REST transport used by V2.  Raw exchange endpoints are called
through the same CCXT client so API keys are never needed for public data and
CCXT's rate limiter remains authoritative.

All missing values stay ``None``.  No OHLCV row is synthesised here.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Iterable, Optional

from ..kline_integrity import expected_next
from .capabilities import BINANCE_OI_INTERVALS, capability_for
from .model import (
    Bar, FundingPoint, Instrument, OpenInterestPoint, RatioPoint, as_float,
    utc_ms,
)
from .normalize import binance_bar, binance_funding, binance_oi, binance_ratio

log = logging.getLogger(__name__)


class CcxtUnavailable(RuntimeError):
    pass


class RateLimited(RuntimeError):
    """币安封禁窗口内不发请求（由共享限频器判定）。"""


class CcxtAdapter:
    def __init__(self, *, max_concurrency: int = 6, timeout_ms: int = 20_000,
                 exchanges: Optional[dict[str, Any]] = None,
                 limiter: Any = None) -> None:
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._timeout_ms = timeout_ms
        self._exchanges = exchanges or {}
        self._owns = not exchanges
        self._lock = asyncio.Lock()
        # 共享限频器（app.binance_ratelimit.BinanceRateLimiter）。V2 自己的 K 线 /
        # OI / 资金费率请求与 V1 共用同一个出口 IP，封禁必须共享：否则 V1 已经知道
        # 被 418 封到某个时刻，V2 仍每 300 秒继续打，可能延长封禁。
        self._limiter = limiter
        self._requests = 0
        self._errors = 0
        self._last_error = ""

    async def _exchange(self, name: str):
        if name in self._exchanges:
            return self._exchanges[name]
        async with self._lock:
            if name in self._exchanges:
                return self._exchanges[name]
            try:
                import ccxt  # type: ignore
            except ImportError as exc:  # pragma: no cover - optional at runtime
                raise CcxtUnavailable("ccxt is not installed") from exc
            factory = getattr(ccxt, name, None)
            if factory is None:
                raise CcxtUnavailable(f"unknown CCXT exchange: {name}")
            self._exchanges[name] = factory({
                "enableRateLimit": True,
                "timeout": self._timeout_ms,
                "options": {"defaultType": "swap" if name == "binanceusdm" else "spot"},
            })
        return self._exchanges[name]

    async def close(self) -> None:
        if not self._owns:
            return
        for exchange in self._exchanges.values():
            close = getattr(exchange, "close", None)
            if close:
                result = close()
                if asyncio.iscoroutine(result):
                    await result
        self._exchanges.clear()

    async def _call(self, name: str, fn, *args, **kwargs):
        # 已知封禁窗口内不发送请求：Binance 会延长封禁，而 V2 的 K 线/OI 同步
        # 完全可以在本地库陈旧窗口里先顶着（调用方会回落 V1/本地）。
        if self._limiter is not None:
            try:
                if self._limiter.is_banned():
                    raise RateLimited(
                        f"binance banned for {self._limiter.ban_remaining_s():.0f}s; request skipped")
            except RateLimited:
                self._errors += 1
                self._last_error = "rate limited (ban window)"
                raise
            except Exception:  # noqa: BLE001 - 限频器异常不能阻断行情
                pass
        exchange = await self._exchange(name)
        async with self._semaphore:
            try:
                self._requests += 1
                return await asyncio.wait_for(
                    asyncio.to_thread(getattr(exchange, fn), *args, **kwargs),
                    timeout=max(30, self._timeout_ms / 1000 * 3),
                )
            except Exception as exc:
                self._errors += 1
                self._last_error = f"{type(exc).__name__}: {exc}"
                # 让共享限频器也知道这次撞上了限频/封禁，V1 侧随之进入冷却。
                if self._limiter is not None:
                    try:
                        text = str(exc)
                        status = int(getattr(exc, "status", 0) or 0)
                        if status in (418, 429) or "banned until" in text.lower():
                            self._limiter.observe_response(status or 418, None, text)
                    except Exception:  # noqa: BLE001
                        pass
                raise

    @staticmethod
    def _limit(limit: Optional[int], default: int, maximum: int) -> int:
        return max(1, min(int(limit or default), maximum))

    async def fetch_bars(self, instrument: Instrument, interval: str,
                         limit: int = 500, since: Optional[int] = None) -> list[Bar]:
        cap = capability_for(instrument.exchange, instrument.market_type)
        if interval not in cap.intervals:
            raise ValueError(f"{instrument.identity} does not support interval {interval}")
        limit = self._limit(limit, 500, 20000)
        name = instrument.ccxt_exchange
        now_ms = int(time.time() * 1000)
        if instrument.exchange == "binance":
            fn = "fapiPublicGetKlines" if instrument.is_perp else "publicGetKlines"
            collected: dict[int, Any] = {}
            end_time: Optional[int] = None
            remaining = limit
            while remaining > 0:
                page = min(1500 if instrument.is_perp else 1000, remaining)
                params = {"symbol": instrument.native_symbol, "interval": interval,
                          "limit": page}
                if since is not None:
                    params["startTime"] = int(since)
                if end_time is not None:
                    params["endTime"] = int(end_time)
                rows = await self._call(name, fn, params) or []
                if not rows:
                    break
                for row in rows:
                    try:
                        collected[int(row[0])] = row
                    except (TypeError, ValueError, IndexError):
                        continue
                first = min(int(row[0]) for row in rows)
                if len(rows) < page:
                    break
                end_time = first - 1
                remaining -= len(rows)
                if since is not None and first <= int(since):
                    break
            ordered = [collected[key] for key in sorted(collected)]
            if since is not None:
                ordered = [row for row in ordered if int(row[0]) >= int(since)]
            return [binance_bar(row, interval, source="ccxt-binance-rest", now_ms=now_ms)
                    for row in ordered[-limit:]]
        rows = await self._call(name, "fetch_ohlcv", instrument.ccxt_symbol,
                                timeframe=interval, since=since, limit=limit)
        return [Bar(ts=utc_ms(row[0]), open=as_float(row[1]), high=as_float(row[2]),
                    low=as_float(row[3]), close=as_float(row[4]),
                    volume=as_float(row[5]), closed=expected_next(utc_ms(row[0]), interval) <= now_ms,
                    source="ccxt-ohlcv", raw=list(row))
                for row in rows or []]

    async def fetch_oi_current(self, instrument: Instrument) -> Optional[OpenInterestPoint]:
        if instrument.exchange != "binance" or not instrument.is_perp:
            return None
        data = await self._call(instrument.ccxt_exchange, "fetch_open_interest",
                                instrument.ccxt_symbol)
        ts = utc_ms(data.get("timestamp") or time.time() * 1000)
        amount = as_float(data.get("openInterestAmount", data.get("openInterest")))
        if amount is None:
            return None
        contract_size = instrument.contract_size
        base = amount * contract_size if contract_size else None
        return OpenInterestPoint(
            ts=ts, amount=amount, amount_unit="contracts",
            value=as_float(data.get("openInterestValue")),
            value_currency="quote", base_quantity=base, interval="snapshot",
            source="ccxt-binance-openInterest", raw=data.get("info") or data,
        )

    async def fetch_oi_history(self, instrument: Instrument, interval: str = "5m",
                               limit: int = 500) -> list[OpenInterestPoint]:
        if instrument.exchange != "binance" or not instrument.is_perp:
            raise ValueError(f"{instrument.identity} has no native history OI endpoint")
        if interval not in BINANCE_OI_INTERVALS:
            raise ValueError(f"Binance OI interval must be one of {BINANCE_OI_INTERVALS}")
        collected: dict[int, Any] = {}
        end_time: Optional[int] = None
        remaining = self._limit(limit, 500, 10_000)
        while remaining > 0:
            page = min(500, remaining)
            params = {"symbol": instrument.native_symbol, "period": interval,
                      "limit": page}
            if end_time is not None:
                params["endTime"] = int(end_time)
            rows = await self._call(instrument.ccxt_exchange,
                                    "fapiDataGetOpenInterestHist", params) or []
            if not rows:
                break
            for row in rows:
                try:
                    collected[int(row["timestamp"])] = row
                except (KeyError, TypeError, ValueError):
                    continue
            first = min(int(row["timestamp"]) for row in rows)
            if len(rows) < page:
                break
            end_time = first - 1
            remaining -= len(rows)
        return [binance_oi(collected[key], interval,
                           contract_size=instrument.contract_size)
                for key in sorted(collected)]

    async def fetch_funding_history(self, instrument: Instrument, limit: int = 200) -> list[FundingPoint]:
        if instrument.exchange != "binance" or not instrument.is_perp:
            return []
        rows = await self._call(
            instrument.ccxt_exchange, "fetch_funding_rate_history",
            instrument.ccxt_symbol, limit=self._limit(limit, 200, 1000),
        )
        out: list[FundingPoint] = []
        for row in rows or []:
            info = row.get("info") or {}
            out.append(binance_funding(info) if info else FundingPoint(
                ts=utc_ms(row.get("timestamp")), rate=as_float(row.get("fundingRate")),
                source="ccxt-funding", raw=row,
            ))
        return out

    async def fetch_ratio_history(self, instrument: Instrument, kind: str,
                                  interval: str = "5m", limit: int = 500) -> list[RatioPoint]:
        if instrument.exchange != "binance" or not instrument.is_perp:
            return []
        fn = {
            "global_account": "fapiDataGetGlobalLongShortAccountRatio",
            "top_account": "fapiDataGetTopLongShortAccountRatio",
            "top_position": "fapiDataGetTopLongShortPositionRatio",
            "taker": "fapiDataGetTakerlongshortRatio",
        }.get(kind)
        if fn is None:
            raise ValueError(f"unsupported ratio kind: {kind}")
        rows = await self._call(instrument.ccxt_exchange, fn, {
            "symbol": instrument.native_symbol, "period": interval,
            "limit": self._limit(limit, 500, 500),
        })
        return [binance_ratio(row, kind, interval) for row in rows or []]

    async def fetch_mark_index(self, instrument: Instrument) -> dict:
        if instrument.exchange != "binance" or not instrument.is_perp:
            return {}
        data = await self._call(instrument.ccxt_exchange, "fetch_mark_price",
                                instrument.ccxt_symbol)
        return {
            "ts": utc_ms(data.get("timestamp") or time.time() * 1000),
            "mark_price": as_float(data.get("markPrice")),
            "index_price": as_float(data.get("indexPrice")),
            "source": "ccxt-binance-premiumIndex",
        }

    async def fetch_orderbook(self, instrument: Instrument, limit: int = 20) -> dict:
        data = await self._call(instrument.ccxt_exchange, "fetch_order_book",
                                instrument.ccxt_symbol, self._limit(limit, 20, 100))
        return {
            "ts": utc_ms(data.get("timestamp") or time.time() * 1000),
            "bids": data.get("bids") or [], "asks": data.get("asks") or [],
            "source": f"ccxt-{instrument.exchange}-orderbook",
        }

    async def fetch_trades(self, instrument: Instrument, limit: int = 100) -> list[dict]:
        rows = await self._call(instrument.ccxt_exchange, "fetch_trades",
                                instrument.ccxt_symbol, self._limit(limit, 100, 1000))
        return [{
            "ts": utc_ms(row.get("timestamp") or time.time() * 1000),
            "price": as_float(row.get("price")), "amount": as_float(row.get("amount")),
            "side": row.get("side"), "id": row.get("id"),
            "source": f"ccxt-{instrument.exchange}-trades",
        } for row in rows or []]

    def stats(self) -> dict:
        return {"requests": self._requests, "errors": self._errors,
                "last_error": self._last_error,
                "exchanges": sorted(self._exchanges)}

    async def fetch_ticker(self, instrument: Instrument) -> dict:
        data = await self._call(instrument.ccxt_exchange, "fetch_ticker",
                                instrument.ccxt_symbol)
        return {
            "ts": utc_ms(data.get("timestamp") or time.time() * 1000),
            "price": as_float(data.get("last") or data.get("close")),
            "change_pct": as_float(data.get("percentage")),
            "volume": as_float(data.get("baseVolume")),
            "quote_volume": as_float(data.get("quoteVolume")),
            "bid": as_float(data.get("bid")),
            "ask": as_float(data.get("ask")),
            "source": f"ccxt-{instrument.exchange}-ticker",
        }
