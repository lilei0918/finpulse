from __future__ import annotations

import pytest

from app.market_data.history_guard import HistoryGuard

STEP = 300_000


class FakeDB:
    def load_bars(self, symbol, interval, market="futures"):
        return {
            0: [0, 1, 2, 0.5, 1.5, 10, STEP - 1, 20, 3, 4, 6, None],
            STEP: [STEP, 1, 2, 0.5, 1.5, 10, 2 * STEP - 1, 20, 3, 4, 6, None],
            4 * STEP: [4 * STEP, 1, 2, 0.5, 1.5, 10, 5 * STEP - 1, 20, 3, 4, 6, None],
        }


class FakeRepair:
    def __init__(self):
        self.tasks = []

    def enqueue(self, symbol, interval, start, end, **kwargs):
        self.tasks.append((symbol, interval, start, end, kwargs))
        return True


@pytest.mark.asyncio
async def test_guard_enqueues_internal_gap():
    repair = FakeRepair()
    guard = HistoryGuard(FakeDB(), repair, ["BTCUSDT"], ["5m"])
    result = await guard.scan_once()
    assert result["gaps"] == 1
    assert result["queued"] == 1
    assert repair.tasks[0][:4] == ("BTCUSDT", "5m", 2 * STEP, 4 * STEP)
    assert guard.snapshot()["runs"] == 1


@pytest.mark.asyncio
async def test_guard_ignores_trailing_only():
    class DB:
        def load_bars(self, *args, **kwargs):
            return {0: [0, 1, 2, 0.5, 1.5, 10, STEP - 1, 20, 3, 4, 6, None]}

    guard = HistoryGuard(DB(), FakeRepair(), ["BTCUSDT"], ["5m"])
    result = await guard.scan_once()
    assert result["gaps"] == 0
