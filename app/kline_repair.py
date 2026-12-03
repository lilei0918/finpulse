"""持久化缺口修复队列。

职责：
- 检测到的 K 线缺口统一入队，支持去重与相邻合并。
- 优先级：当前用户正在看的图表 > 后台巡检。
- 失败指数退避；币安 REST 封禁期间暂停，解禁后自动唤醒执行。
- 任务持久化在 SQLite，进程重启后自动恢复。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable, Optional

from .binance_ratelimit import BinanceRateLimit
from .kline_db import KlineStore

log = logging.getLogger(__name__)

# 初始退避 30s，指数增长，封顶 30 分钟。
BACKOFF_BASE_S = 30.0
BACKOFF_MAX_S = 1800.0
# 巡检间隔：5s 足够快，且不会造成高频请求（无缺口时只读 SQLite）。
POLL_INTERVAL_S = 5.0

# 缺口修复执行器签名：async (symbol, interval, start_ts, end_ts) -> bool
Fetcher = Callable[[str, str, int, int], Awaitable[bool]]


class KlineRepairQueue:
    """缺口任务队列 + 后台 worker。"""

    def __init__(self, db: KlineStore, limiter: BinanceRateLimit,
                 *, poll_interval: float = POLL_INTERVAL_S,
                 sleep: Callable[[float], Awaitable[None]] | None = None) -> None:
        self.db = db
        self.limiter = limiter
        self.poll_interval = poll_interval
        self._sleep = sleep or asyncio.sleep
        self._fetcher: Fetcher | None = None
        self._verifier: Callable[[str, str, int, int], Awaitable[int]] | None = None
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self.stats = {"completed": 0, "failed": 0, "skipped_banned": 0}

    def set_fetcher(self, fetcher: Fetcher) -> None:
        self._fetcher = fetcher

    def set_verifier(self, verifier: Callable[[str, str, int, int], Awaitable[int]]) -> None:
        self._verifier = verifier

    def wake(self) -> None:
        """新缺口入队/限频解除时唤醒 worker，避免等下一轮轮询。"""
        self._wake.set()

    def enqueue(self, symbol: str, interval: str, start_ts: int, end_ts: int,
                *, reason: str = "gap", priority: int = 0,
                detail: str = "") -> bool:
        added = self.db.enqueue_repair(symbol, interval, start_ts, end_ts, reason,
                                       priority=priority, detail=detail)
        if added:
            self.wake()
        return added

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="kline-repair")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run(self) -> None:
        while True:
            try:
                if self.limiter.is_banned():
                    self.stats["skipped_banned"] += 1
                    self._wake.clear()
                    try:
                        await asyncio.wait_for(
                            self._wake.wait(),
                            timeout=min(self.poll_interval, max(1.0, self.limiter.ban_remaining_s())),
                        )
                    except asyncio.TimeoutError:
                        pass
                    continue

                task = self.db.next_repair()
                if task is None:
                    self._wake.clear()
                    try:
                        await asyncio.wait_for(self._wake.wait(), timeout=self.poll_interval)
                    except asyncio.TimeoutError:
                        pass
                    continue

                ok = False
                detail = ""
                if self._fetcher is None:
                    detail = "未注册修复执行器"
                else:
                    try:
                        ok = await self._fetcher(
                            task["symbol"], task["interval"],
                            task["start_ts"], task["end_ts"])
                    except Exception as exc:  # noqa: BLE001
                        detail = f"{type(exc).__name__}: {exc}"

                remaining = 0
                if ok and self._verifier is not None:
                    try:
                        remaining = await self._verifier(
                            task["symbol"], task["interval"],
                            task["start_ts"], task["end_ts"])
                    except Exception as exc:  # noqa: BLE001
                        remaining = 1
                        detail = f"复核失败: {type(exc).__name__}: {exc}"
                if ok and remaining > 0:
                    ok = False
                    detail = detail or f"复核仍缺 {remaining} 根"
                if ok:
                    self.stats["completed"] += 1
                    self.db.finish_repair(task["id"], ok=True)
                    log.info("缺口修复完成并复核 %s %s [%s,%s]", task["symbol"], task["interval"],
                             task["start_ts"], task["end_ts"])
                elif task["attempts"] >= 7 and remaining > 0:
                    # 无数据/长期不可得区间：不永久重试；后续巡检可重新入队。
                    self.stats["failed"] += 1
                    self.db.finish_repair(
                        task["id"], ok=True,
                        detail=f"复核仍缺 {remaining} 根，达到重试上限，等待后续巡检")
                    log.warning("缺口修复达到重试上限 %s %s [%s,%s]：仍缺 %d 根",
                                task["symbol"], task["interval"], task["start_ts"],
                                task["end_ts"], remaining)
                else:
                    self.stats["failed"] += 1
                    attempts = task["attempts"] + 1
                    delay = min(BACKOFF_BASE_S * (2 ** min(attempts - 1, 10)), BACKOFF_MAX_S)
                    self.db.finish_repair(
                        task["id"], ok=False,
                        next_ts=time.time() + delay,
                        detail=detail or "取数失败")
                    log.warning("缺口修复失败 %s %s [%s,%s]：%s，%.0fs 后重试",
                                task["symbol"], task["interval"], task["start_ts"],
                                task["end_ts"], detail, delay)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("修复队列异常: %s", exc)
                await self._sleep(self.poll_interval)

    def health(self) -> dict:
        return {
            **self.db.repair_stats(),
            **self.stats,
        }
