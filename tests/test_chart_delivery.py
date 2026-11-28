import asyncio
import json
from datetime import datetime, timezone

import pytest

from app.main import ClientSender, ConnectionManager, _aggregate_yearly


@pytest.mark.asyncio
async def test_slow_window_keeps_alerts_and_latest_snapshot():
    messages = []

    class Window:
        async def send_text(self, message):
            messages.append(message)

    manager = ConnectionManager()
    fast = ClientSender(Window())
    slow = ClientSender(Window())
    manager.active.update([fast, slow])
    task = asyncio.create_task(fast.run())
    try:
        for index, kind in enumerate(["snapshot", "alert", "alert", "snapshot"]):
            await manager.broadcast({"type": kind, "index": index})
        async with asyncio.timeout(1):
            while len(messages) < 3:
                await asyncio.sleep(0)
        assert [message for _, message in slow.pending] == messages
        assert [kind for kind, _ in slow.pending] == ["alert", "alert", "snapshot"]
        assert [json.loads(message)["index"] for message in messages] == [1, 2, 3]
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def test_yearly_volume_and_close_at_utc_year_boundary():
    def bar(month, year, volume):
        ts = int(datetime(year, month, 1, tzinfo=timezone.utc).timestamp() * 1000)
        return [ts, 2, 4, 1, 3, volume, ts, 0, 0, 0, 0]

    bars = [bar(11, 2025, 11), bar(12, 2025, 12), bar(1, 2026, 1)]
    result = _aggregate_yearly(bars)
    assert [(r[0], r[5]) for r in result] == [(bars[0][0], 23), (bars[2][0], 1)]
