"""WS 连接重连 / 重订阅 集成测试（本地 ws 服务模拟服务器端断开）。"""
from __future__ import annotations

import asyncio
import json

import pytest
import websockets

from app.sources.binance_ws import BinanceWSConnection, ConnState


@pytest.mark.asyncio
async def test_reconnects_and_resubscribes():
    subscribe_msgs: list[dict] = []

    async def handler(ws):
        try:
            raw = await asyncio.wait_for(ws.recv(), 2)
            subscribe_msgs.append(json.loads(raw))
            await ws.send(json.dumps({"data": {"e": "test", "E": 1}}))
            await asyncio.sleep(0.1)
        finally:
            await ws.close()

    server = await websockets.serve(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    state = ConnState()
    seen: list[dict] = []

    async def on_data(d):
        seen.append(d)

    conn = BinanceWSConnection(
        "test", f"ws://127.0.0.1:{port}", ["stream1"], on_data, state,
    )
    await conn.start()
    await asyncio.sleep(2.5)
    await conn.stop()
    server.close()
    await server.wait_closed()

    # 至少重连一次，并重新发送订阅请求
    assert len(subscribe_msgs) >= 2
    assert all(m.get("params") == ["stream1"] for m in subscribe_msgs)
    assert len(seen) >= 2
    assert state.reconnects >= 1
    assert state.connected is False
