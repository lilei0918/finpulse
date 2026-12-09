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
                 sleep: Optional[Callable] = None,
                 max_lookback_days: int = 3) -> None:
        self.http = http
        self.kline_db = kline_db
        self.store = store
        self.symbols = [s.upper() for s in symbols]
        self.interval = interval
        self.scan_interval_s = max(3600.0, float(scan_interval_s))
        # 归档发布延迟不确定（实测 T+1 当天仍可能 404），允许回看最近几天。
        self.max_lookback_days = max(0, int(max_lookback_days))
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
            # Binance Vision 的日归档不是 T+1 零点就有（实测 2026-12-08 的 5m
            # 归档在 12-09 04:43 UTC 仍是 404）。只扫「昨天」会让每日对账永远
            # 落在未发布的那一天，自检等于失效。这里向前回退，直到拿到已发布
            # 的那一天；最多回看 MAX_LOOKBACK_DAYS 天。
            chosen = target
            if day is None:
                for back in range(0, self.max_lookback_days + 1):
                    candidate = target - timedelta(days=back)
                    probe = await self._probe(candidate)
                    if probe == "published":
                        chosen = candidate
                        break
                    if probe == "unknown":
                        # 探测本身失败（网络/异常），不要一路回退，直接用昨天。
                        chosen = target
                        break
                else:
                    chosen = target
            for symbol in self.symbols:
                try:
                    result = await self.validator(
                        self.http, self.kline_db, symbol, self.interval, chosen)
                except Exception as exc:  # noqa: BLE001 - one symbol only
                    result = {"symbol": symbol, "interval": self.interval,
                              "date": chosen.isoformat(), "quality": "error",
                              "error": f"{type(exc).__name__}: {exc}"}
                result["checked_at"] = int(time.time() * 1000)
                await asyncio.to_thread(self.store.record_vision_check, result)
                results.append(result)
            self.status["last_results"] = [
                {k: r.get(k) for k in ("symbol", "interval", "date", "quality",
                                       "compared", "mismatch_count")}
                for r in results]
            self.status["runs"] += 1
            return {"date": chosen.isoformat(), "results": results}
        finally:
            self.status["running"] = False
            self.status["last_finished_at"] = int(time.time() * 1000)

    async def _probe(self, candidate: date) -> str:
        """看这一天的归档是否存在：published / missing / unknown。"""
        try:
            import httpx

            from .vision import vision_url

            response = await self.http.head(vision_url(self.symbols[0],
                                                       self.interval, candidate),
                                            timeout=15, follow_redirects=True)
        except Exception:  # noqa: BLE001 - 探测失败不等于没发布
            return "unknown"
        if response.status_code == 200:
            return "published"
        # 非 200 一律视为「这天还没有」：403/404 是未发布或未授权，
        # 5xx 是上游抖动 —— 两种情况都应该继续往前找已发布的那天，
        # 而不是停在原地让每日对账报 error。
        return "missing"

    def snapshot(self) -> dict:
        return dict(self.status)
