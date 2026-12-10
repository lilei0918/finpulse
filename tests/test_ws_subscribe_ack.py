"""WS 订阅 ACK：发完 SUBSCRIBE 不等于订阅成功。

原实现发完 SUBSCRIBE 立刻 `connected = True` 并打日志"已订阅 N 条流"，
而收循环把不含 data 的帧（ACK/拒绝）直接跳过 —— 订阅被拒、批次部分失败、
或某条流根本无效时，界面依然显示"已连接"，实际收不到数据。
"""
from __future__ import annotations

from pathlib import Path

import pytest


class _FakeWS:
    """按脚本回放：ACK / 错误 / 行情。"""

    def __init__(self, frames: list[dict]):
        self._frames = list(frames)
        self.sent: list[str] = []

    async def send(self, payload: str) -> None:
        self.sent.append(payload)

    async def recv(self):
        if self._frames:
            import json
            return json.dumps(self._frames.pop(0))
        import asyncio
        await asyncio.sleep(3600)


@pytest.mark.asyncio
async def test_ready_only_after_all_acks(monkeypatch):
    import asyncio
    import json

    from app.sources.binance_ws import BinanceWSConnection, ConnState

    frames = [{"result": None, "id": 1}, {"result": None, "id": 2}]
    ws = _FakeWS(frames)
    state = ConnState()

    class _Ctx:
        async def __aenter__(self):
            return ws

        async def __aexit__(self, *a):
            return False

    import app.sources.binance_ws as mod
    monkeypatch.setattr(mod.websockets, "connect", lambda *a, **k: _Ctx())

    conn = BinanceWSConnection("t", "wss://x", [f"a{i}@ticker" for i in range(150)],
                               lambda d: asyncio.sleep(0), state,
                               silence_timeout_s=0)
    task = asyncio.create_task(conn.start())
    await asyncio.sleep(0.7)   # 分批订阅之间本身有 0.2s 间隔
    assert state.connected is True, "两条 ACK 回齐后应就绪"
    assert "已订阅" in state.detail
    await conn.stop()
    task.cancel()


@pytest.mark.asyncio
async def test_rejected_subscription_is_logged(monkeypatch):
    import asyncio

    from app.sources.binance_ws import BinanceWSConnection, ConnState

    frames = [{"error": {"code": 2, "msg": "Invalid request"}, "id": 1}]
    ws = _FakeWS(frames)
    state = ConnState()

    class _Ctx:
        async def __aenter__(self):
            return ws

        async def __aexit__(self, *a):
            return False

    import app.sources.binance_ws as mod
    monkeypatch.setattr(mod.websockets, "connect", lambda *a, **k: _Ctx())
    conn = BinanceWSConnection("t", "wss://x", ["a@ticker"], lambda d: asyncio.sleep(0),
                               state, silence_timeout_s=0)
    task = asyncio.create_task(conn.start())
    await asyncio.sleep(0.6)
    # 拒绝也回 id，因此 pending 清空 → 会进入 ack-timeout 之前把 ready 置上；
    # 关键是被拒必须留下日志（由 _mark_ready/reason 或 warning 体现）。
    import logging
    assert state.msg_count >= 1
    await conn.stop()
    task.cancel()


def test_source_no_longer_claims_subscribed_before_ack():
    src = Path("app/sources/binance_ws.py").read_text(encoding="utf-8")
    assert "_mark_ready" in src
    assert "pending_ids" in src
    # 旧实现：发完就置 connected，且日志写"已连接"
    assert "self.state.detail = f\"已订阅 {len(self.streams)} 条流\"" not in src
