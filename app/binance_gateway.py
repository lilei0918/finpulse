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
import json
import logging
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx

from .binance_ratelimit import BinanceRateLimit, BinanceRateLimitError

log = logging.getLogger(__name__)

# 保守预算：币安实际权重按 limit 分档，归档 Vision 没有公开权重，
# 过高的 archive/spot 预算曾在高压回放中触发真实 418。这里留足安全余量。
SCOPE_LIMITS = {
    # 币安 USD-M 实际 2400/min；1800 留 25% 给共享 IP 与其他客户端。
    # 行情 ticker 轮询本身会消耗数百权重，过低会让 K 线修复被饿死。
    "futures": 1800,
    "spot": 3000,
    "futures_data": 600,
    "archive": 120,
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
                 concurrency: int = 3,
                 ban_state_path: Path | str | None = None,
                 registry: Any = None,
                 gate: Any = None) -> None:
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
        self.ban_state_path = Path(ban_state_path) if ban_state_path else None
        # 分域登记表（429/418/403/451 分类 + 首次/最近时间 + 原子持久化）。
        # 老的 ban_state_path 只存一个全局时间戳，无法回答"哪个域被封、为什么"。
        self.registry = registry
        # 闸门：封禁期间不排队、不发送；解禁后按渐进放量恢复。
        self.gate = gate
        self.requests = 0
        self.deduped = 0
        self._restore_ban()

    def limiter(self, scope: str) -> BinanceRateLimit:
        return self.limiters.setdefault(scope, BinanceRateLimit(weight_limit=1200))

    # ------------------------------------------------------- 封禁状态
    def _apply_ban(self, until_ms: int) -> None:
        """币安封禁是出口 IP 级，必须同步到所有 scope，避免 spot 继续打。"""
        if until_ms <= int(time.time() * 1000):
            return
        for limiter in self.limiters.values():
            limiter.state.ban_until_ms = max(limiter.state.ban_until_ms, until_ms)

    def _restore_ban(self) -> None:
        if self.ban_state_path is None:
            return
        try:
            data = json.loads(self.ban_state_path.read_text(encoding="utf-8"))
            until = int(data.get("ban_until_ms") or 0)
        except Exception:  # noqa: BLE001 - 状态文件损坏不应阻止启动
            return
        if until > int(time.time() * 1000):
            self._apply_ban(until)
            log.warning("恢复币安封禁状态：剩余 %d 秒", max(0, until // 1000 - int(time.time())))

    def _persist_ban(self, until_ms: int) -> None:
        if self.ban_state_path is None:
            return
        try:
            self.ban_state_path.parent.mkdir(parents=True, exist_ok=True)
            self.ban_state_path.write_text(
                json.dumps({"ban_until_ms": int(until_ms)}), encoding="utf-8")
        except OSError as exc:
            log.debug("写入币安封禁状态失败: %s", exc)

    def clear_ban_all(self) -> int:
        """清除所有 scope 的封禁并落盘。

        币安封禁是出口 IP 级，解封也必须全 scope 一致。只清当前 scope 的后果：
        futures 恢复、spot 仍然报 418 —— 现货 K 线整条链路不可用（线上实测
        `/api/klines?...&spot=true` 直接返回 BinanceRateLimitError）。
        """
        cleared = 0
        for limiter in self.limiters.values():
            if limiter.is_banned():
                limiter.clear_ban()
                cleared += 1
        if cleared:
            self._persist_ban(0)
        return cleared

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
                    limited = limiter.observe_response(
                        response.status_code,
                        getattr(response, "headers", None),
                        getattr(response, "text", ""),
                    )
                    if self.registry is not None:
                        # 只做记录：分类/范围/时间线。是否阻断仍由 limiter 决定，
                        # 避免两套判定互相打架。
                        self.registry.record(
                            response.status_code, scope,
                            headers=getattr(response, "headers", None),
                            text=getattr(response, "text", ""),
                        )
                    if self.gate is not None:
                        # 把真实请求结果回报给闸门：RECOVERING 阶段的探测/放量
                        # 全靠这里推进。没有这一句，闸门进 RECOVERING 后就永远
                        # 出不来（状态卡死，health 一直显示 RECOVERING）。
                        try:
                            self.gate.report_result(
                                response.status_code not in (418, 429, 403, 451))
                        except Exception:  # noqa: BLE001
                            pass
                    if limited and limiter.state.ban_until_ms:
                        # 418/429 是 IP 级封禁：同步所有 scope 并持久化，
                        # 防止 spot/futures 另一条队列继续请求延长封禁。
                        self._apply_ban(limiter.state.ban_until_ms)
                        self._persist_ban(limiter.state.ban_until_ms)
                    if response.status_code in (403, 418, 429, 451):
                        # 403 一起算：它是"安全/访问策略拒绝"，重试没有意义，
                        # 一旦落到 raise_for_status 就变成普通异常，上层会当成
                        # 网络抖动继续重试，等于拿封禁当抖动处理。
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

        # 硬封禁期间直接快速失败：此刻发出去也一定被拒，排队只会把
        # 队列堆满、把封禁拖长。注意**只在 BANNED/RATE_LIMITED 拦**：
        # RECOVERING 阶段的概率放量只用于积压修复任务，不能用来随机
        # 掐掉用户的图表/账户请求（那会表现为"时好时坏"）。
        if self.gate is not None:
            try:
                gate_state = self.gate.update()
            except Exception:  # noqa: BLE001 - 闸门异常不能拖垮请求
                gate_state = None
            if gate_state in ("BANNED", "RATE_LIMITED"):
                raise BinanceRateLimitError(
                    f"Binance 请求已暂停（{gate_state}，scope={scope}）",
                )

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
