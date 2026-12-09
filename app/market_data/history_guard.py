"""Periodic history guard: detect gaps and enqueue repair, never synthesize bars.

The guard scans a bounded symbol/interval set, uses the existing KlineRepairQueue
and Binance archive/REST fetcher, and leaves the actual repair to the queue so it
shares the global rate budget.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

from ..kline_integrity import analyze

log = logging.getLogger(__name__)

# 默认扫描周期。1m 必须在内：图表默认周期和交易上下文都用它，而历史实现只扫
# 5m/15m/1h，导致 1m 出现空洞（实测 BTCUSDT 1m 缺 894 根）却永远不会被入队修复。
DEFAULT_GUARD_INTERVALS = ("1m", "5m", "15m", "1h")


def parse_intervals(value: str | None, default: tuple[str, ...] = DEFAULT_GUARD_INTERVALS) -> tuple[str, ...]:
    """把 "1m,5m,15m" 解析成元组；空/非法一律退回默认值。"""
    if not value:
        return default
    items = tuple(item.strip() for item in str(value).split(",") if item.strip())
    return items or default


@dataclass
class GuardStatus:
    running: bool = False
    runs: int = 0
    gaps_found: int = 0
    queued: int = 0
    last_started_at: Optional[int] = None
    last_finished_at: Optional[int] = None
    last_error: str = ""
    last_series: int = 0
    by_series: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"running": self.running, "runs": self.runs,
                "gaps_found": self.gaps_found, "queued": self.queued,
                "last_started_at": self.last_started_at,
                "last_finished_at": self.last_finished_at,
                "last_error": self.last_error, "last_series": self.last_series,
                "by_series": self.by_series}


class HistoryGuard:
    def __init__(self, db, repair, symbols: Iterable[str], intervals: Iterable[str],
                 *, scan_interval_s: float = 1800.0, market: str = "futures",
                 sleep: Optional[Callable[[float], any]] = None) -> None:
        self.db = db
        self.repair = repair
        self.symbols = [s.upper() for s in symbols]
        self.intervals = list(intervals)
        self.scan_interval_s = max(60.0, float(scan_interval_s))
        self.market = market
        self._sleep = sleep or asyncio.sleep
        self._task: Optional[asyncio.Task] = None
        self.status = GuardStatus()

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._run(), name="v2-history-guard")
        log.info("V2 history guard 已启动：%d symbols × %d intervals",
                 len(self.symbols), len(self.intervals))

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _run(self) -> None:
        while True:
            try:
                await self.scan_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.status.last_error = f"{type(exc).__name__}: {exc}"
                log.warning("V2 history guard 扫描失败: %s", exc)
            await self._sleep(self.scan_interval_s)

    async def scan_once(self) -> dict:
        self.status.running = True
        self.status.last_started_at = int(time.time() * 1000)
        self.status.last_error = ""
        total_gaps = queued = 0
        try:
            for symbol in self.symbols:
                for interval in self.intervals:
                    rows = await asyncio.to_thread(
                        self.db.load_bars, symbol, interval, market=self.market)
                    if not rows:
                        continue
                    report = await asyncio.to_thread(
                        analyze, symbol, interval, list(rows.values()),
                        check_trailing=False)
                    self.status.last_series += 1
                    entry = {"gaps": len(report.gaps), "missing": report.missing_count,
                             "count": report.count}
                    self.status.by_series[f"{symbol}:{interval}"] = entry
                    total_gaps += len(report.gaps)
                    for start, end in report.gaps[:10]:
                        if self.repair.enqueue(
                                symbol, interval, int(start), int(end),
                                reason="v2-history-guard", priority=1):
                            queued += 1
            self.status.gaps_found += total_gaps
            self.status.queued += queued
            self.status.runs += 1
            return {"series": self.status.last_series, "gaps": total_gaps,
                    "queued": queued}
        finally:
            self.status.running = False
            self.status.last_finished_at = int(time.time() * 1000)

    def snapshot(self) -> dict:
        return self.status.to_dict()
