import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.trading.streams import PrivateOrderStream


@pytest.mark.asyncio
async def test_watcher_failure_joins_sibling_before_backoff(monkeypatch):
    entered = asyncio.Event()
    canceled = asyncio.Event()

    async def positions():
        entered.set()
        try:
            await asyncio.Future()
        finally:
            canceled.set()

    async def orders():
        await entered.wait()
        raise ConnectionError("disconnected")

    client = SimpleNamespace(load_markets=AsyncMock(), watch_orders=orders,
                             watch_positions=positions, close=AsyncMock())
    monkeypatch.setattr("app.trading.streams.make_pro_client", lambda _: client)
    stream = PrivateOrderStream(SimpleNamespace(account_id="mock"), AsyncMock(), AsyncMock())
    await stream.start()
    try:
        await asyncio.wait_for(canceled.wait(), timeout=1)
        assert not stream.status["connected"]
    finally:
        await stream.stop()
    client.close.assert_awaited_once()
