"""Binance WebSocket 连接基础设施（可复用）。

2026-03 起 USDⓈ-M 期货 WS 拆分为 /public 与 /market 两个路由端点，
未带路由路径的旧连接只收 /public 流。见 docs/FINDINGS.md §1.1。

本模块提供：
- BinanceWSConnection：单条连接，自动重连、重订阅、状态统计、定期重建连接。
- StatusAggregator：把多条连接 + 轮询器的状态汇总成一个 SourceStatus。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional

import websockets

from .base import make_ssl_context, now_ms

log = logging.getLogger(__name__)

Handler = Callable[[dict], Awaitable[None]]  # 收到一条 data 后的处理

# 单条连接最长存活时间，定期重建避免 24h 上限
MAX_CONN_LIFETIME_S = 20 * 3600


@dataclass
class ConnState:
    connected: bool = False
    last_msg_ts: Optional[int] = None
    error_count: int = 0
    reconnects: int = 0
    detail: str = ""
    msg_count: int = 0
    bytes_received: int = 0


class BinanceWSConnection:
    """一条 Binance 组合流连接。"""

    def __init__(
        self,
        label: str,
        url: str,
        streams: list[str],
        on_data: Handler,
        state: ConnState,
        on_state_change: Optional[Callable[[], None]] = None,
        silence_timeout_s: float | None = None,
    ):
        self.label = label
        self.url = url
        self.streams = list(streams)
        self.on_data = on_data
        self.state = state
        self.on_state_change = on_state_change
        self._task: Optional[asyncio.Task] = None
        self._stop = False
        # 90 秒无任何消息即认定连接已死：markPrice@1s / ticker 都是秒级推送，
        # 正常情况不可能这么久没数据。
        if silence_timeout_s is None:
            try:
                silence_timeout_s = float(os.environ.get("FINPULSE_WS_SILENCE_S", "90"))
            except ValueError:
                silence_timeout_s = 90.0
        # <=0 表示**关闭**看门狗。K 线流（@kline）在冷门标的上可能几十分钟没有
        # 一条消息，套 90 秒超时会导致每 90 秒无意义地重连一次。
        self.silence_timeout_s = float(silence_timeout_s)
        if 0 < self.silence_timeout_s < 15:
            self.silence_timeout_s = 15.0

    def _notify(self) -> None:
        if self.on_state_change:
            try:
                self.on_state_change()
            except Exception:  # noqa: BLE001
                pass

    async def start(self) -> None:
        self._stop = False
        self._task = asyncio.create_task(self._run(), name=f"binance-ws-{self.label}")

    async def stop(self) -> None:
        self._stop = True
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self.state.connected = False
        self._notify()

    async def update_streams(self, streams: list[str]) -> None:
        """动态更换订阅：取消当前连接并用新 stream 列表重连。"""
        self.streams = list(streams)
        if self._task and not self._task.done():
            self._stop = True
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self.state.connected = False
        self._notify()
        self._stop = False
        await self.start()

    async def _run(self) -> None:
        backoff = 1.0
        while not self._stop:
            connected_at = 0.0
            try:
                kwargs = dict(
                    open_timeout=15,
                    ping_interval=20,
                    ping_timeout=20,
                    max_queue=4096,
                )
                if self.url.startswith("wss"):
                    kwargs["ssl"] = make_ssl_context()
                async with websockets.connect(self.url, **kwargs) as ws:
                    # 单个 SUBSCRIBE 消息过大会被服务端以 1008 "Payload too long" 断开，
                    # 这里按 100 条/批分多次订阅（Binance 限制 10 条消息/秒）。
                    for i in range(0, len(self.streams), 100):
                        batch = self.streams[i:i + 100]
                        await ws.send(json.dumps(
                            {"method": "SUBSCRIBE", "params": batch, "id": 1 + i // 100}
                        ))
                        if i:
                            await asyncio.sleep(0.2)
                    connected_at = asyncio.get_running_loop().time()
                    # 订阅可能被拒（流名不合法/权限不足/分批失败），发完 SUBSCRIBE
                    # 就宣布 "已订阅" 是在撒谎。这里等 ACK：全部 id 回齐，或收到
                    # 第一条行情，才算 ready；10 秒内既没 ACK 也没数据，也先置 ready
                    # 但要打警告（少数场景交易所不回 ACK，不能因此永远不就绪）。
                    pending_ids = {1 + i // 100 for i in range(0, len(self.streams), 100)}
                    ready = False

                    def _mark_ready(reason: str, detail: str | None = None) -> None:
                        nonlocal ready
                        if ready:
                            return
                        ready = True
                        self.state.connected = True
                        self.state.detail = detail or f"已订阅 {len(self.streams)} 条流"
                        self._notify()
                        log.info("[%s] 就绪(%s) %s", self.label, reason, self.url)

                    deadline = connected_at + 10.0

                    # 用带超时的 recv 代替 `async for`：
                    # 连接可能"看着是开着的"却再也不来数据（实测报价源静默冻结，
                    # 20 秒 0 条消息、无关闭、无异常，状态还是 connected=True）。
                    # 没有超时的话这个循环会永远挂在那里，行情就这么"安静地断了"。
                    silence_timeout = self.silence_timeout_s
                    while not self._stop:
                        try:
                            if silence_timeout > 0:
                                raw = await asyncio.wait_for(ws.recv(),
                                                             timeout=silence_timeout)
                            else:
                                raw = await ws.recv()
                        except asyncio.TimeoutError:
                            self.state.detail = f"静默 {silence_timeout:.0f}s 无消息，主动重连"
                            log.warning("[%s] 静默 %.0fs 未收到任何消息，主动重连",
                                        self.label, silence_timeout)
                            break
                        except websockets.ConnectionClosed as exc:
                            self.state.detail = f"连接关闭 {exc.code}"
                            log.info("[%s] 服务端关闭连接 %s %s",
                                     self.label, exc.code, (exc.reason or "")[:80])
                            break
                        if not ready and asyncio.get_running_loop().time() > deadline:
                            _mark_ready("ack-timeout",
                                        f"已连接但 10s 未收到订阅确认（ACK 缺失）")
                            log.warning("[%s] 10s 内未收到订阅 ACK，按已连接处理（可能有流未生效）",
                                        self.label)
                        if self._stop:
                            break
                        # 定期重建连接
                        if asyncio.get_running_loop().time() - connected_at > MAX_CONN_LIFETIME_S:
                            self.state.detail = "定期重建连接"
                            break
                        self.state.msg_count += 1
                        self.state.bytes_received += len(raw)
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(msg, dict):
                            continue
                        # 订阅应答：{"result": null, "id": N} 或 {"error": {...}, "id": N}
                        if "id" in msg and "data" not in msg:
                            req_id = msg.get("id")
                            if isinstance(req_id, int):
                                pending_ids.discard(req_id)
                            if msg.get("error"):
                                log.warning("[%s] 订阅被拒 id=%s: %s",
                                            self.label, req_id, msg.get("error"))
                            if not pending_ids:
                                _mark_ready("subscribe-ack")
                            continue
                        if "data" not in msg:
                            continue
                        if not ready:
                            _mark_ready("first-data")
                            if pending_ids:
                                log.warning("[%s] 已有行情但订阅 ACK 未齐：%s",
                                            self.label, sorted(pending_ids))
                        self.state.last_msg_ts = now_ms()
                        try:
                            await self.on_data(msg["data"])
                        except Exception as e:  # noqa: BLE001
                            self.state.error_count += 1
                            log.debug("[%s] 处理消息失败: %s", self.label, e)
                # 正常退出循环（定期重建 或 服务端关闭）
                self.state.connected = False
                self.state.reconnects += 1
                self._notify()
                log.info("[%s] 连接关闭，准备重连", self.label)
                await asyncio.sleep(1.0)
            except asyncio.CancelledError:
                break
            except Exception as e:  # noqa: BLE001
                self.state.connected = False
                self.state.error_count += 1
                self.state.detail = f"{type(e).__name__}: {e}"
                self.state.reconnects += 1
                self._notify()
                log.warning("[%s] 连接异常，%.0fs 后重连: %s", self.label, backoff, e)
                try:
                    await asyncio.sleep(backoff)
                except asyncio.CancelledError:
                    break
                backoff = min(backoff * 2, 30.0)
        self.state.connected = False
        self._notify()


class StatusAggregator:
    """汇总多个连接与轮询任务的状态为一个 SourceStatus。"""

    def __init__(self, name: str, push: Callable[[object], None]):
        self.name = name
        self.push = push
        self.conns: dict[str, ConnState] = {}
        self.poll_ok = True
        self.poll_detail = ""
        self._last_push = 0

    def add_conn(self, label: str) -> ConnState:
        state = ConnState()
        self.conns[label] = state
        return state

    def set_poll(self, ok: bool, detail: str = "") -> None:
        self.poll_ok = ok
        self.poll_detail = detail
        self.push_status()

    def push_status(self, force: bool = False) -> None:
        ts = now_ms()
        if not force and ts - self._last_push < 200:
            return
        self._last_push = ts
        from ..models import SourceStatus

        connected = bool(self.conns) and all(c.connected for c in self.conns.values())
        last_msgs = [c.last_msg_ts for c in self.conns.values() if c.last_msg_ts]
        detail_parts = []
        for label, c in self.conns.items():
            detail_parts.append(f"{label}:{'up' if c.connected else 'down'}")
        if not self.poll_ok and self.poll_detail:
            detail_parts.append(self.poll_detail)
        # WS 的 latency 用「距最后一条消息的时间」近似；正常推流时 <1s。
        latency = None
        if last_msgs:
            latency = max(0, now_ms() - max(last_msgs))
        status = SourceStatus(
            name=self.name,
            connected=connected,
            last_msg_ts=max(last_msgs) if last_msgs else None,
            error_count=sum(c.error_count for c in self.conns.values()),
            reconnects=sum(c.reconnects for c in self.conns.values()),
            detail=" ".join(detail_parts),
            latency_ms=latency,
            msg_count=sum(c.msg_count for c in self.conns.values()),
            bytes_received=sum(c.bytes_received for c in self.conns.values()),
        )
        self.push(status)
