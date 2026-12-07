from __future__ import annotations

import pytest

from app.market_data.instruments import binance_instrument
from app.market_data.scheduler import MarketDataV2Scheduler


class FakeEngine:
    def __init__(self):
        self.calls = []

    async def sync_oi(self, inst, interval, limit):
        self.calls.append(("oi", inst.native_symbol, limit))
        return {"written": limit}

    async def sync_ratios(self, inst, interval, limit):
        self.calls.append(("ratios", inst.native_symbol, limit))
        return {"written": limit}

    async def sync_funding(self, inst, limit):
        self.calls.append(("funding", inst.native_symbol, limit))
        return {"written": limit}


@pytest.mark.asyncio
async def test_scheduler_uses_only_perps_and_runs_family():
    engine = FakeEngine()
    inst = [binance_instrument("BTCUSDT"), binance_instrument("BTCUSDT", market_type="spot")]
    scheduler = MarketDataV2Scheduler(engine, lambda: inst, initial_limit=7, recent_limit=2)
    await scheduler._run_family("oi", scheduler._sync_oi, 300, initial=True)
    assert engine.calls == [("oi", "BTCUSDT", 7)]
    assert scheduler.status["oi"].last_ok is True
    assert scheduler.status["oi"].runs == 1
    assert scheduler.status["oi"].points == 7


@pytest.mark.asyncio
async def test_scheduler_records_one_symbol_failure_but_continues():
    class Failing(FakeEngine):
        async def sync_oi(self, inst, interval, limit):
            raise RuntimeError("boom")

    scheduler = MarketDataV2Scheduler(Failing(), lambda: [binance_instrument("BTCUSDT")])
    await scheduler._run_family("oi", scheduler._sync_oi, 300, initial=True)
    assert scheduler.status["oi"].last_ok is False
    assert "boom" in scheduler.status["oi"].last_error


def test_snapshot_has_all_families():
    scheduler = MarketDataV2Scheduler(FakeEngine(), lambda: [])
    snap = scheduler.snapshot()
    assert set(snap["families"]) == {"oi", "ratios", "funding"}
