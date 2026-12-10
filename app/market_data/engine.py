"""V2 orchestration and shadow comparison.

The engine never downloads in the request path unless explicitly asked.  REST
calls are wrapped by CCXT's rate limiter; OI/funding/ratio sync is scheduled by
the caller so that history work cannot block WebSocket processing.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from ..kline_integrity import (INTERVAL_MS, expected_next, missing_ranges,
                               window_slots)
from ..paths import env
from .capabilities import matrix_dicts, capability_for
from .ccxt_adapter import CcxtAdapter
from .model import Bar, OpenInterestPoint, gaps_in_bars, oi_change
from .store import MarketDataV2Store

log = logging.getLogger(__name__)

VALID_MODES = ("v1", "v2", "shadow")


def engine_mode() -> str:
    value = env("MARKET_DATA_ENGINE", "v1").strip().lower()
    return value if value in VALID_MODES else "v1"


@dataclass
class ShadowDiff:
    symbol: str
    interval: str
    compared: int
    only_v1: int
    only_v2: int
    mismatched: int
    first_mismatch: Optional[dict]
    quality: str

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol, "interval": self.interval,
            "compared": self.compared, "only_v1": self.only_v1,
            "only_v2": self.only_v2, "mismatched": self.mismatched,
            "first_mismatch": self.first_mismatch, "quality": self.quality,
        }


def compare_bars(v1: Iterable[Bar], v2: Iterable[Bar], *, symbol: str,
                 interval: str) -> ShadowDiff:
    """Compare common timestamps field by field; no source is trusted blindly."""
    a = {bar.ts: bar for bar in v1}
    b = {bar.ts: bar for bar in v2}
    common = sorted(set(a) & set(b))
    mismatched = 0
    first = None
    for ts in common:
        left, right = a[ts], b[ts]
        fields = {
            "open": (left.open, right.open), "high": (left.high, right.high),
            "low": (left.low, right.low), "close": (left.close, right.close),
            "volume": (left.volume, right.volume),
            "quote_volume": (left.quote_volume, right.quote_volume),
        }
        delta = {}
        for name, (x, y) in fields.items():
            if x is None and y is None:
                continue
            if x is None or y is None or abs(x - y) > max(1e-12, abs(x) * 1e-9):
                delta[name] = [x, y]
        if delta:
            mismatched += 1
            if first is None:
                first = {"ts": ts, "fields": delta}
    return ShadowDiff(
        symbol=symbol, interval=interval, compared=len(common),
        only_v1=len(set(a) - set(b)), only_v2=len(set(b) - set(a)),
        mismatched=mismatched, first_mismatch=first,
        quality="ok" if mismatched == 0 and len(common) else "diff",
    )


class MarketDataEngine:
    def __init__(self, *, adapter: Optional[CcxtAdapter] = None,
                 store: Optional[MarketDataV2Store] = None,
                 kline_db: Optional[Any] = None,
                 feeds: Optional[Any] = None) -> None:
        self.adapter = adapter or CcxtAdapter()
        self.store = store or MarketDataV2Store()
        self.kline_db = kline_db
        # 实时写入器：复用 V1 的 `FuturesKlines.ensure_feed()`（带 LRU 上限、
        # 断线回补、120s 空闲释放）。V2 自己不做第二套 WS 客户端。
        self.feeds = feeds
        self.mode = engine_mode()
        self.last_error = ""
        self._lock = asyncio.Lock()

    async def close(self) -> None:
        await self.adapter.close()
        self.store.close()

    def capabilities(self) -> dict:
        return {"mode": self.mode, "generated_at": int(time.time() * 1000),
                "matrix": matrix_dicts()}

    async def fetch_bars(self, instrument, interval: str, limit: int = 500) -> list[Bar]:
        return await self.adapter.fetch_bars(instrument, interval, limit=limit)

    async def bars(self, instrument, interval: str, limit: int = 500) -> list[Bar]:
        """Local KlineStore-first bars for V2; refresh only when stale/gapped.

        The shared KlineStore remains the single bar store.  V2 writes CCXT bars
        with source ``ccxt``; it never writes V1's local/archive rows.
        """
        limit = max(1, min(int(limit), 20_000))
        market = "spot" if instrument.market_type == "spot" else "futures"
        # 方案 A：先确保这条序列有实时 WS 写入，再读本地库。
        # 否则本地库只有「请求时有 REST 补一下」，末根会滞后几分钟，
        # 健康检查也会把没人请求的那几分钟误报成缺口。
        # 首次读取仍可能不新鲜，下面的 REST 兜底照常生效，不改变正确性。
        if self.feeds is not None and market == "futures" and interval != "1y":
            try:
                await self.feeds.ensure_feed(instrument.native_symbol, interval)
            except Exception as exc:  # noqa: BLE001 - 实时流失败不能挡住读盘
                log.debug("V2 启动 K 线 WS 失败 %s %s: %s",
                          instrument.native_symbol, interval, exc)
        if self.kline_db is not None:
            try:
                # 带上权威元数据：source/rank/closed/updated_at 由库给出，
                # 转换层不再自己编（DQ-02）。
                local, meta = await asyncio.to_thread(
                    self.kline_db.load_recent, instrument.native_symbol, interval,
                    limit, market=market, with_meta=True)
            except Exception:  # noqa: BLE001 - corrupt/missing local is a miss
                local = {}
            if local:
                stamps = sorted(local)
                step = INTERVAL_MS.get(interval, 60_000)
                now_ms = int(time.time() * 1000)
                newest = stamps[-1]
                fresh = newest + step + 30_000 >= now_ms
                # 用**真实周期栅格**核对覆盖率，而不是"末根新鲜 + 相邻不跳变"。
                # 旧判据的漏洞：本地只有 50 根连续新鲜数据时，请求 1500 根也会命中
                # 短路返回，调用方（/api/klines）据此认为拿到了完整历史。
                # 另外 1M/1y 长度不固定，固定步长会在月末/跨年错位。
                slots = window_slots(interval, newest, limit)
                missing = [t for t in slots if t not in local]
                if fresh and not missing and len(stamps) >= limit:
                    return [self._bar_from_row(
                        local[ts], interval,
                        (meta.get(ts) or {}).get("source") or "kline-local",
                        closed=(meta.get(ts) or {}).get(
                            "closed", expected_next(ts, interval) <= now_ms))
                        for ts in slots]
                # 不完整：把能定位的缺口交给修复队列，然后返回空 →
                # 调用方回退 V1（REST + 归档 + 限频 + 修复），不在 V2 里假装完整。
                if missing:
                    # 只报"序列内"的缺口；窗口延伸到上市前的那一段无从判断，不入队。
                    inside = [t for t in missing if t >= stamps[0]]
                    if inside:
                        self._enqueue_missing(instrument, interval, market, slots, inside)
                    log.debug("V2 bars 窗口不完整 %s %s：缺 %d/%d 根（窗口内 %d），回退 V1",
                              instrument.native_symbol, interval, len(missing),
                              len(slots), len(inside))
                elif not fresh:
                    log.debug("V2 bars 末根不新鲜 %s %s（%d 秒前），回退 V1",
                              instrument.native_symbol, interval,
                              max(0, (now_ms - newest) // 1000))
        # 不再用 CCXT 拉 K 线写库。
        #
        # 原因：CCXT 走自己的 HTTP 客户端，绕过了 app/binance_ratelimit 的
        # 全局权重与 418 冷却，是限频封禁的另一半来源；而且它写进来的行
        # 没有 quote_volume / trades / taker_buy 这些列，与 REST/归档的
        # 同一条 K 线字段不等价，等于让一条序列有两个"生产路径"。
        # 这里返回空 → 调用方回退到 V1 管线（REST + 归档 + 限频器 + 修复队列），
        # 保证「一个标的、一个周期、一个写入者」。
        return []

    def _enqueue_missing(self, instrument, interval: str, market: str,
                         slots: list[int], missing: list[int]) -> None:
        """把缺失时间戳按连续区间交给现有修复队列（去重由队列负责）。"""
        if self.kline_db is None or not missing:
            return
        try:
            for start, end in missing_ranges(slots, missing):
                self.kline_db.enqueue_repair(
                    instrument.native_symbol, interval, int(start), int(end),
                    "integrity", priority=1, market=market,
                    detail="V2 读窗口不完整，自动入队")
        except Exception as exc:  # noqa: BLE001 - 入队失败不能挡住读
            log.debug("V2 缺口入队失败 %s %s: %s", instrument.native_symbol, interval, exc)

    @staticmethod
    def _bar_from_row(row: list, interval: str, source: str,
                      closed: bool = True) -> Bar:
        """把库里的 12 列行转成 Bar。source/closed 由调用方从**库的元数据**传入，
        不再在这里写死。"""
        return Bar(
            ts=int(row[0]), open=row[1], high=row[2], low=row[3], close=row[4],
            volume=row[5], quote_volume=row[7] if len(row) > 7 else None,
            trades=int(row[8]) if len(row) > 8 and row[8] is not None else None,
            taker_buy_base=row[9] if len(row) > 9 else None,
            taker_buy_quote=row[10] if len(row) > 10 else None,
            # 不能一律标 True：正在形成的那根本来没收盘，
            # 上游（前端）会把它当"已定稿"用于指标与信号（DQ-02 的一部分）。
            closed=closed, source=source, raw=list(row),
        )

    @staticmethod
    def _row_from_bar(bar: Bar, interval: str) -> list:
        step = INTERVAL_MS.get(interval, 60_000)
        return [bar.ts, bar.open, bar.high, bar.low, bar.close, bar.volume,
                bar.ts + step - 1, bar.quote_volume, bar.trades,
                bar.taker_buy_base, bar.taker_buy_quote, None]

    async def sync_oi(self, instrument, interval: str = "5m", limit: int = 500) -> dict:
        """Persist native OI samples; never aggregate or fill them."""
        if not instrument.is_perp:
            return {"quality": "unsupported", "reason": "spot has no OI"}
        cap = capability_for(instrument.exchange, instrument.market_type)
        if interval not in cap.oi_intervals:
            return {"quality": "unsupported", "reason": f"OI interval {interval} is not native"}
        async with self._lock:
            try:
                points = await self.adapter.fetch_oi_history(instrument, interval, limit)
                current = await self.adapter.fetch_oi_current(instrument)
                count = self.store.write_oi(
                    instrument.exchange, instrument.market_type,
                    instrument.native_symbol, interval, points,
                )
                if points:
                    self.store.set_series_meta(
                        instrument.exchange, instrument.market_type,
                        instrument.native_symbol, interval,
                        coverage_start=min(p.ts for p in points),
                        coverage_end=max(p.ts for p in points),
                    )
                return {"quality": "ok" if points else "insufficient",
                        "written": count, "points": len(points),
                        "amount_unit": "contracts",
                        "native_sampling": True,
                        "current": current.to_dict() if current else None,
                        "coverage_start": min((p.ts for p in points), default=None),
                        "coverage_end": max((p.ts for p in points), default=None)}
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"{type(exc).__name__}: {exc}"
                self.store.set_series_meta(
                    instrument.exchange, instrument.market_type,
                    instrument.native_symbol, interval, last_error=self.last_error)
                raise

    async def sync_funding(self, instrument, limit: int = 500) -> dict:
        if not instrument.is_perp:
            return {"quality": "unsupported", "reason": "spot has no funding"}
        points = await self.adapter.fetch_funding_history(instrument, limit=limit)
        count = self.store.write_funding(instrument.exchange, instrument.market_type,
                                         instrument.native_symbol, points)
        if points:
            self.store.set_series_meta(
                instrument.exchange, instrument.market_type, instrument.native_symbol,
                "funding", coverage_start=min(p.ts for p in points),
                coverage_end=max(p.ts for p in points))
        return {"quality": "ok" if points else "insufficient",
                "written": count, "points": len(points),
                "coverage_start": min((p.ts for p in points), default=None),
                "coverage_end": max((p.ts for p in points), default=None)}

    async def sync_ratios(self, instrument, interval: str = "5m",
                          limit: int = 500) -> dict:
        if not instrument.is_perp:
            return {"quality": "unsupported", "reason": "spot has no ratios"}
        kinds = ("global_account", "top_account", "top_position", "taker")
        written = 0
        errors = []
        for kind in kinds:
            try:
                points = await self.adapter.fetch_ratio_history(
                    instrument, kind, interval=interval, limit=limit)
                written += self.store.write_ratios(
                    instrument.exchange, instrument.market_type,
                    instrument.native_symbol, kind, interval, points)
            except Exception as exc:  # noqa: BLE001 - a kind may be unsupported
                errors.append(f"{kind}: {type(exc).__name__}: {exc}")
        return {"quality": "ok" if written else "insufficient",
                "written": written, "errors": errors}

    def oi(self, instrument, interval: str = "5m", hours: int = 24) -> dict:
        since = int(time.time() * 1000) - max(1, min(hours, 24 * 30)) * 3_600_000
        rows = self.store.oi_series(instrument.exchange, instrument.market_type,
                                     instrument.native_symbol, interval, since, 20000)
        points = [OpenInterestPoint(
            ts=r["ts"], amount=r["amount"], amount_unit=r["amount_unit"],
            value=r["value"], value_currency=r["value_currency"],
            base_quantity=r["base_quantity"], interval=interval,
            source=r["source"], native_sampling=r["native_sampling"])
            for r in rows]
        step = INTERVAL_MS.get(interval)
        gaps = []
        if step:
            gaps = [(a, b) for a, b in zip(
                [p.ts for p in points], [p.ts for p in points][1:])
                if b - a > step * 1.5]
        changes = oi_change(points, interval_ms=step or 300_000)
        return {
            "symbol": instrument.native_symbol,
            "identity": instrument.identity,
            "interval": interval,
            "quality": "ok" if points else "insufficient",
            "source": "binance-fapi openInterestHist" if instrument.exchange == "binance" else "exchange-native",
            "native_sampling": True,
            "amount_unit": "contracts",
            "value_currency": "quote",
            "coverage_start": points[0].ts if points else None,
            "coverage_end": points[-1].ts if points else None,
            "gaps": [{"start": a, "end": b} for a, b in gaps],
            "gap_count": len(gaps),
            "latest": points[-1].to_dict() if points else None,
            "latest_change": changes[-1] if changes else None,
            "points": [p.to_dict() for p in points],
        }

    async def health(self) -> dict:
        query_stats = self.adapter.stats()
        return {
            "mode": self.mode,
            "server_ts": int(time.time() * 1000),
            "capabilities": len(matrix_dicts()),
            "rest": query_stats,
            "store": self.store.stats(),
            "last_error": self.last_error,
            "degraded": bool(self.last_error),
        }

    async def compare_and_record(self, instrument, interval: str,
                                 v1_bars: Iterable[Bar], limit: int = 500) -> dict:
        v2 = await self.fetch_bars(instrument, interval, limit=limit)
        diff = compare_bars(v1_bars, v2, symbol=instrument.native_symbol, interval=interval)
        payload = diff.to_dict()
        payload["identity"] = instrument.identity
        payload["v2_count"] = len(v2)
        self.store.record_health(f"shadow:{instrument.identity}:{interval}", payload)
        return payload


def make_engine() -> MarketDataEngine:
    return MarketDataEngine()
