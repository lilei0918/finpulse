"""币安 REST 统一请求网关。

业务模块不再各自调用 httpx + 各自重试；所有 Binance REST 请求通过这里：
- 按 Spot / Futures / Futures-data 分 scope 的权重与并发预算；
- 同一 GET 的并发去重（共享一次响应）；
- 统一观察 418/429/Retry-After，并拒绝在封禁期继续发请求；
- 权重反馈、请求统计与健康快照。

说明：签名账户请求仍在 `binance_client.py`，因为签名与 API Key 生命周期不同；
只读行情/归档补齐/搜索/衍生品的公共 REST 都走本网关。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx

from .binance_ratelimit import BinanceRateLimit, BinanceRateLimitError

log = logging.getLogger(__name__)

SCOPE_LIMITS = {
    "futures": 1200,
    "spot": 3000,
    "futures_data": 600,
    "archive": 600,
}


def scope_for_url(url: str, default: str = "futures") -> str:
    host = (urlsplit(url).hostname or "").lower()
    path = urlsplit(url).path
    if "data-api.binance.vision" in host or "data-stream.binance.vision" in host:
        return "spot"
    if "/futures/data/" in path:
        return "futures_data"
    if "data.binance.vision" in host:
        return "archive"
    return default


class BinanceRequestGateway:
    """统一公共 REST 网关。线程/任务安全依赖 asyncio 单事件循环。"""

    def __init__(self, client: httpx.AsyncClient, *,
                 limits: Optional[dict[str, int]] = None,
                 concurrency: int = 3) -> None:
        self.client = client
        self.limiters = {
            scope: BinanceRateLimit(weight_limit=limit, concurrency=concurrency)
            for scope, limit in (limits or SCOPE_LIMITS).items()
        }
        self._inflight: dict[tuple, asyncio.Future] = {}
        self._queues: dict[str, asyncio.PriorityQueue] = {}
        self._workers: dict[str, list[asyncio.Task]] = {}
        self._seq = 0
        self.worker_count = concurrency
        self.max_queue = 1000
        self.requests = 0
        self.deduped = 0

    def limiter(self, scope: str) -> BinanceRateLimit:
        return self.limiters.setdefault(scope, BinanceRateLimit(weight_limit=1200))

    def _ensure_workers(self, scope: str) -> None:
        if scope in self._workers:
            return
        queue: asyncio.PriorityQueue = asyncio.PriorityQueue()
        self._queues[scope] = queue
        self._workers[scope] = [
            asyncio.create_task(self._worker(scope, queue), name=f"binance-gateway-{scope}-{i}")
            for i in range(self.worker_count)
        ]

    async def _worker(self, scope: str, queue: asyncio.PriorityQueue) -> None:
        limiter = self.limiter(scope)
        while True:
            item = await queue.get()
            try:
                (_priority, _seq, future, url, params, timeout, weight, max_wait,
                 raise_for_status) = item
                if future.cancelled():
                    continue
                try:
                    await limiter.reserve(weight=weight, max_wait_s=max_wait)
                    try:
                        response = await self.client.get(url, params=params, timeout=timeout)
                    finally:
                        limiter.release(weight)
                    limiter.observe_response(
                        response.status_code,
                        getattr(response, "headers", None),
                        getattr(response, "text", ""),
                    )
                    if response.status_code in (418, 429, 451):
                        raise BinanceRateLimitError(
                            f"Binance HTTP {response.status_code} in scope {scope}")
                    # 默认保持 httpx 语义；归档 404 需要看到原始 404 才能走
                    # REST 回填，因此允许调用方关闭自动 raise。
                    if raise_for_status:
                        response.raise_for_status()
                    self.requests += 1
                    if not future.done():
                        future.set_result(response)
                except Exception as exc:  # noqa: BLE001
                    if not future.done():
                        future.set_exception(exc)
            finally:
                queue.task_done()

    async def get(self, url: str, *, params: Optional[dict] = None,
                  scope: Optional[str] = None, weight: int = 1,
                  timeout: Optional[float] = None,
                  priority: int = 0, dedupe: bool = True,
                  max_wait_s: float = 30.0,
                  raise_for_status: bool = True) -> httpx.Response:
        scope = scope or scope_for_url(url)
        key = (scope, url, tuple(sorted((params or {}).items())))
        if dedupe:
            existing = self._inflight.get(key)
            if existing is not None:
                self.deduped += 1
                return await existing

        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        if dedupe:
            self._inflight[key] = future
        self._ensure_workers(scope)
        queue = self._queues[scope]
        if queue.qsize() >= self.max_queue:
            if dedupe:
                self._inflight.pop(key, None)
            raise BinanceRateLimitError(f"Binance 请求队列已满（{scope}）")
        self._seq += 1
        # 小数字优先；同一优先级按入队顺序。
        await queue.put((int(priority), self._seq, future, url, params, timeout,
                         max(1, int(weight)), max_wait_s, bool(raise_for_status)))
        try:
            return await future
        finally:
            if dedupe:
                self._inflight.pop(key, None)

    async def json(self, url: str, **kwargs: Any) -> Any:
        response = await self.get(url, **kwargs)
        return response.json()

    def snapshot(self) -> dict:
        return {
            "requests": self.requests,
            "deduped": self.deduped,
            "queued": {name: queue.qsize() for name, queue in self._queues.items()},
            "scopes": {name: limiter.snapshot() for name, limiter in self.limiters.items()},
        }

    async def close(self) -> None:
        for workers in self._workers.values():
            for worker in workers:
                worker.cancel()
        await asyncio.gather(*(w for ws in self._workers.values() for w in ws),
                             return_exceptions=True)
        self._workers.clear()
