"""币安 REST 全局限频管理（统一权重、并发、封禁与响应头）。

设计要点：
- 单例对象由 app.lifespan 创建并注入所有需要访问币安 REST 的模块，取代各自为政的
  `binance_ban_until` / `_ban_until_ms` / `_binance_ban_until` 三套状态。
- 统一解析 418/429/451 正文 `banned until <ms>`（币安返回毫秒）与 `Retry-After` 头。
- 统一消费 `X-MBX-USED-WEIGHT` / `X-MBX-USED-WEIGHT-1M`，供健康面板展示。
- 所有请求经 `acquire()` 获取令牌；封禁期统一 sleep 或直接抛错，禁止各模块独立重试。
- 解禁时 `notify_unban()` 唤醒所有等待者（修复队列 worker 会监听）。
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

log = logging.getLogger(__name__)


class BinanceRateLimitError(RuntimeError):
    """封禁窗口超过调用方允许的等待时间，本次请求必须放弃。"""


# 币安 USDⓈ-M 合约 weight limit 为 2400/min，保守留出余量。
DEFAULT_WEIGHT_LIMIT = 1200
DEFAULT_CONCURRENCY = 3
RATE_LIMIT_CODES = (418, 429, 451)
_BAN_PATTERN = re.compile(r"banned until\s+(\d{10,})", re.IGNORECASE)


def kline_request_weight(limit: int) -> int:
    """币安 K 线 REST 权重（按 limit 分档）。

    历史上网关按每请求 1 计算，5000 根历史会被拆成多个 1500 根请求，
    每个实际权重 10，严重低估后仍可能触发 418。这里显式按分档预留。
    """
    limit = max(1, int(limit))
    if limit <= 100:
        return 1
    if limit <= 500:
        return 2
    if limit <= 1000:
        return 5
    return 10


@dataclass
class RateLimitState:
    ban_until_ms: int = 0
    weight_used: int = 0
    weight_reserved: int = 0
    weight_limit: int = DEFAULT_WEIGHT_LIMIT
    window_start: float = field(default_factory=time.time)
    last_status: int = 0
    retry_after_ms: int = 0
    requests: int = 0
    limited: int = 0
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "banned": self.ban_until_ms > int(time.time() * 1000),
            "ban_until": self.ban_until_ms or None,
            "weight_used": self.weight_used,
            "weight_reserved": self.weight_reserved,
            "weight_limit": self.weight_limit,
            "window_start": self.window_start,
            "retry_after_ms": self.retry_after_ms or None,
            "last_status": self.last_status,
            "requests": self.requests,
            "limited": self.limited,
        }


class BinanceRateLimit:
    """全局限频器。纯异步接口，不依赖 httpx 具体实现以便测试。"""

    def __init__(self, *, weight_limit: int = DEFAULT_WEIGHT_LIMIT,
                 concurrency: int = DEFAULT_CONCURRENCY,
                 sleep: Callable[[float], Awaitable[None]] | None = None) -> None:
        self.state = RateLimitState(weight_limit=weight_limit)
        self._sem = asyncio.Semaphore(concurrency)
        self._unban = asyncio.Event()
        self._sleep = sleep or asyncio.sleep
        self._clock = time.time

    # ------------------------------------------------------------ 状态判定
    def is_banned(self) -> bool:
        return self.state.ban_until_ms > int(self._clock() * 1000)

    def ban_remaining_s(self) -> float:
        return max(0.0, self.state.ban_until_ms / 1000 - self._clock())

    async def wait_unavailable(self, *, max_wait_s: float = 30.0) -> bool:
        """等待封禁解除。超过 max_wait_s 返回 False，调用方应改走归档/本地数据。"""
        if not self.is_banned():
            return True
        remaining = self.ban_remaining_s()
        # 长封禁不要占住启动/调用方 max_wait_s 秒：直接判定不可用，
        # 让调用方立刻走本地/归档路径。
        if remaining > max_wait_s:
            return False
        wait = remaining
        if wait <= 0:
            return not self.is_banned()
        try:
            await asyncio.wait_for(self._unban.wait(), timeout=wait)
        except asyncio.TimeoutError:
            pass
        return not self.is_banned()

    def notify_unban(self) -> None:
        self._unban.set()
        self._unban.clear()

    # ------------------------------------------------------------ 请求入口
    async def reserve(self, weight: int = 1, *, max_wait_s: float = 30.0) -> None:
        """请求前原子预留预算；窗口按 60 秒滚动，不依赖响应头。"""
        weight = max(1, int(weight))
        waited = 0.0
        while True:
            now = self._clock()
            if now - self.state.window_start >= 60.0:
                self.state.window_start = now
                self.state.weight_used = 0
                # 已发出的请求仍可能返回；预留只清掉已经超窗的旧值。
                self.state.weight_reserved = 0
            if self.is_banned():
                remaining = self.ban_remaining_s()
                if remaining > max_wait_s - waited:
                    raise BinanceRateLimitError(
                        f"币安封禁剩余 {remaining:.0f}s，超过等待上限 {max_wait_s:.0f}s")
                step = max(0.2, remaining)
                await self._sleep(step)
                waited += step
                continue
            # 90% 安全余量，给共享出口 IP 上其他客户端留空间。
            if self.state.weight_used + self.state.weight_reserved + weight <= int(self.state.weight_limit * 0.9):
                self.state.weight_reserved += weight
                return
            wait = max(0.2, 60.0 - (now - self.state.window_start))
            if waited + wait > max_wait_s:
                raise BinanceRateLimitError(
                    f"Binance 权重预算不足，等待 {wait:.0f}s 超过上限 {max_wait_s:.0f}s")
            await self._sleep(wait)
            waited += wait

    def release(self, weight: int = 1) -> None:
        self.state.weight_reserved = max(0, self.state.weight_reserved - max(1, int(weight)))

    async def acquire(self, weight: int = 1, *, max_wait_s: float = 30.0) -> None:
        """令牌入口：并发控制 + 封禁等待。

        封禁超过 ``max_wait_s`` 时抛错，调用方必须走归档/本地数据或退避，
        不能在没有解禁的情况下继续发请求。
        """
        async with self._sem:
            if self.is_banned():
                if not await self.wait_unavailable(max_wait_s=max_wait_s):
                    raise BinanceRateLimitError(
                        f"币安封禁剩余 {self.ban_remaining_s():.0f}s，超过等待上限 {max_wait_s:.0f}s")
            self.state.requests += 1
            self.state.updated_at = self._clock()

    def observe_response(self, status: int, headers=None, text: str = "") -> bool:
        """观察一次响应，返回是否触发了限频。"""
        self.state.last_status = status
        self.state.updated_at = self._clock()
        if headers is not None:
            for name in ("X-MBX-USED-WEIGHT", "X-MBX-USED-WEIGHT-1M"):
                raw = headers.get(name)
                if raw is None:
                    continue
                try:
                    self.state.weight_used = max(self.state.weight_used, int(raw))
                except (TypeError, ValueError):
                    pass
            retry_after = headers.get("Retry-After")
            if retry_after:
                try:
                    self.state.retry_after_ms = int(float(retry_after) * 1000)
                except (TypeError, ValueError):
                    self.state.retry_after_ms = 0

        if status not in RATE_LIMIT_CODES:
            return False
        self.state.limited += 1
        self.state.updated_at = self._clock()
        if status == 451:
            # 451 是区域/合规限制，不是权重封禁：不设置 ban_until，
            # 调用方应改走归档/本地/其他可用通道，避免误冷却整个进程 60 秒。
            log.warning("[binance-limit] HTTP 451 区域限制，不进入权重封禁")
            return False
        match = _BAN_PATTERN.search(text or "")
        ban_until = int(match.group(1)) if match else 0
        # Retry-After 优先；币安正文的 banned until 为毫秒，Retry-After 为秒。
        if self.state.retry_after_ms:
            ban_until = max(ban_until,
                            int(self._clock() * 1000) + self.state.retry_after_ms)
        if ban_until <= int(self._clock() * 1000):
            # 无明确解禁时间：保守冷却 60 秒，避免高频硬重试。
            ban_until = int(self._clock() * 1000) + 60_000
        self.state.ban_until_ms = max(self.state.ban_until_ms, ban_until)
        log.warning("[binance-limit] HTTP %d，全局冷却至 %d", status, self.state.ban_until_ms)
        return True

    def clear_ban(self) -> None:
        """测试/解禁巡检用。"""
        self.state.ban_until_ms = 0
        self.state.retry_after_ms = 0
        self.notify_unban()

    async def unban_watch(self, *, interval_s: float = 5.0,
                          probe=None, probe_interval_s: float = 60.0):
        """后台巡检协程：封禁解除后主动唤醒等待者。

        两层判断：
        1. 计时到期（原始逻辑）；
        2. **主动探测**——418 的封禁常常提前解除，只等计时会把可用时间白白浪费掉
           （线上：11.5 小时的冷却，实际 6 小时就通了，进程却一直当成被封）。
           探测用 weight=1 的 /ping，频率限制在每分钟一次，不会再次触发限频。
        """
        last_probe = 0.0
        while True:
            try:
                if self.is_banned():
                    remaining = max(0.0, self.ban_remaining_s())
                    if probe is not None and (
                            self._clock() - last_probe >= probe_interval_s):
                        last_probe = self._clock()
                        try:
                            alive = await probe()
                        except Exception:  # noqa: BLE001 - 探测失败就当还封着
                            alive = False
                        if alive:
                            log.info("[binance-limit] 探测确认已解封（提前于计时），恢复请求")
                            self.clear_ban()
                            continue
                    await self._sleep(min(interval_s, max(0.2, remaining)))
                    if not self.is_banned():
                        log.info("[binance-limit] 封禁解除，唤醒修复队列")
                        self.clear_ban()
                else:
                    await self._sleep(interval_s)
            except asyncio.CancelledError:
                raise

    def snapshot(self) -> dict:
        return self.state.to_dict()
