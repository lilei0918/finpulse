"""Bounded background synchronization for V2 native metric series.

The scheduler exists to avoid loading market data on the FastAPI request path.
It has one task per metric family, a global concurrency cap and an explicit status
surface.  It never overlaps a previous run of the same family and never writes to
V1 tables.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

log = logging.getLogger(__name__)

DEFAULT_OI_INTERVAL_S = 300
DEFAULT_RATIO_INTERVAL_S = 900
DEFAULT_FUNDING_INTERVAL_S = 900
MAX_CONCURRENCY = 2


@dataclass
class SyncStatus:
    family: str
    running: bool = False
    last_started_at: Optional[int] = None
    last_finished_at: Optional[int] = None
    last_ok: bool = False
    last_error: str = ""
    runs: int = 0
    points: int = 0
    next_run_at: Optional[int] = None

    def to_dict(self) -> dict:
        return {
            "family": self.family, "running": self.running,
            "last_started_at": self.last_started_at,
            "last_finished_at": self.last_finished_at,
            "last_ok": self.last_ok, "last_error": self.last_error,
            "runs": self.runs, "points": self.points,
            "next_run_at": self.next_run_at,
        }


class MarketDataV2Scheduler:
    def __init__(
        self,
        engine,
        instruments: Callable[[], Iterable[Any]],
        *,
        oi_interval_s: int = DEFAULT_OI_INTERVAL_S,
        ratio_interval_s: int = DEFAULT_RATIO_INTERVAL_S,
        funding_interval_s: int = DEFAULT_FUNDING_INTERVAL_S,
        initial_limit: int = 10_000,
        recent_limit: int = 2,
        sleep: Optional[Callable[[float], Any]] = None,
    ) -> None:
        self.engine = engine
        self.instruments = instruments
        self.oi_interval_s = max(30, int(oi_interval_s))
        self.ratio_interval_s = max(60, int(ratio_interval_s))
        self.funding_interval_s = max(60, int(funding_interval_s))
        self.initial_limit = max(1, int(initial_limit))
        self.recent_limit = max(1, int(recent_limit))
        self._sleep = sleep or asyncio.sleep
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
        self._tasks: list[asyncio.Task] = []
        self._stop = False
        self._initial_done = False
        self.status: dict[str, SyncStatus] = {
            family: SyncStatus(family) for family in ("oi", "ratios", "funding")
        }

    def _perp_instruments(self) -> list[Any]:
        seen = set()
        out = []
        for inst in self.instruments():
            if not getattr(inst, "is_perp", False):
                continue
            if inst.identity in seen:
                continue
            seen.add(inst.identity)
            out.append(inst)
        return out

    async def _run_family(self, family: str, fn, interval_s: int, initial: bool) -> None:
        status = self.status[family]
        if status.running:
            return
        status.running = True
        status.last_started_at = int(time.time() * 1000)
        limit = self.initial_limit if initial else self.recent_limit
        points = 0
        errors = []
        try:
            for inst in self._perp_instruments():
                async with self._semaphore:
                    try:
                        result = await fn(inst, limit)
                        points += int((result or {}).get("written") or 0)
                    except Exception as exc:  # noqa: BLE001 - one symbol must not stop family
                        errors.append(f"{inst.native_symbol}: {type(exc).__name__}: {exc}")
            status.last_ok = not errors
            status.points = points
            status.last_error = "; ".join(errors[:3])
        finally:
            status.running = False
            status.last_finished_at = int(time.time() * 1000)
            status.runs += 1
            status.next_run_at = status.last_finished_at + interval_s * 1000

    async def _family_loop(self, family: str, fn, interval_s: int) -> None:
        initial = True
        while not self._stop:
            try:
                await self._run_family(family, fn, interval_s, initial)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                status = self.status[family]
                status.last_ok = False
                status.last_error = f"{type(exc).__name__}: {exc}"
                log.warning("V2 %s 同步失败: %s", family, exc)
            initial = False
            try:
                await self._sleep(interval_s)
            except asyncio.CancelledError:
                break

    async def start(self) -> None:
        if self._tasks:
            return
        self._stop = False
        self._tasks = [
            asyncio.create_task(self._family_loop("oi", self._sync_oi, self.oi_interval_s),
                                name="v2-sync-oi"),
            asyncio.create_task(self._family_loop("ratios", self._sync_ratios,
                                                  self.ratio_interval_s),
                                name="v2-sync-ratios"),
            asyncio.create_task(self._family_loop("funding", self._sync_funding,
                                                   self.funding_interval_s),
                                name="v2-sync-funding"),
        ]
        log.info("Market Data V2 同步调度已启动：OI/%ss, ratio/%ss, funding/%ss",
                 self.oi_interval_s, self.ratio_interval_s, self.funding_interval_s)

    async def stop(self) -> None:
        self._stop = True
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    async def _sync_oi(self, inst, limit: int) -> dict:
        return await self.engine.sync_oi(inst, "5m", limit=limit)

    async def _sync_ratios(self, inst, limit: int) -> dict:
        return await self.engine.sync_ratios(inst, "5m", limit=limit)

    async def _sync_funding(self, inst, limit: int) -> dict:
        return await self.engine.sync_funding(inst, limit=limit)

    def snapshot(self) -> dict:
        return {
            "enabled": bool(self._tasks),
            "running": any(not task.done() for task in self._tasks),
            "families": {k: v.to_dict() for k, v in self.status.items()},
            "max_concurrency": MAX_CONCURRENCY,
            "initial_limit": self.initial_limit,
            "recent_limit": self.recent_limit,
        }
