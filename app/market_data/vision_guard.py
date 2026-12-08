"""Daily Binance Vision validation guard.

Downloads the previous UTC day's official archive for a small symbol set and
records field-level validation results.  It never writes or repairs Kline rows.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Iterable, Optional

from .vision import validate_day

log = logging.getLogger(__name__)


class VisionGuard:
    def __init__(self, http, kline_db, store, symbols: Iterable[str], *,
                 interval: str = "5m", scan_interval_s: float = 21600.0,
                 validator: Optional[Callable] = None,
                 sleep: Optional[Callable] = None) -> None:
        self.http = http
        self.kline_db = kline_db
        self.store = store
        self.symbols = [s.upper() for s in symbols]
        self.interval = interval
        self.scan_interval_s = max(3600.0, float(scan_interval_s))
        self.validator = validator or validate_day
        self._sleep = sleep or asyncio.sleep
        self._task: Optional[asyncio.Task] = None
        self.status = {"running": False, "runs": 0, "last_error": "",
                       "last_started_at": None, "last_finished_at": None,
                       "last_results": []}

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._run(), name="v2-vision-guard")
        log.info("Vision guard 已启动：%s %s", self.symbols, self.interval)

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
                self.status["last_error"] = f"{type(exc).__name__}: {exc}"
                log.warning("Vision guard 失败: %s", exc)
            await self._sleep(self.scan_interval_s)

    async def scan_once(self, day: Optional[date] = None) -> dict:
        target = day or (datetime.now(timezone.utc).date() - timedelta(days=1))
        self.status.update(running=True, last_started_at=int(time.time() * 1000),
                           last_error="", last_results=[])
        results = []
        try:
            for symbol in self.symbols:
                try:
                    result = await self.validator(
                        self.http, self.kline_db, symbol, self.interval, target)
                except Exception as exc:  # noqa: BLE001 - one symbol only
                    result = {"symbol": symbol, "interval": self.interval,
                              "date": target.isoformat(), "quality": "error",
                              "error": f"{type(exc).__name__}: {exc}"}
                result["checked_at"] = int(time.time() * 1000)
                await asyncio.to_thread(self.store.record_vision_check, result)
                results.append(result)
            self.status["last_results"] = [
                {k: r.get(k) for k in ("symbol", "interval", "date", "quality",
                                       "compared", "mismatch_count")}
                for r in results]
            self.status["runs"] += 1
            return {"date": target.isoformat(), "results": results}
        finally:
            self.status["running"] = False
            self.status["last_finished_at"] = int(time.time() * 1000)

    def snapshot(self) -> dict:
        return dict(self.status)
