from __future__ import annotations

import time

import pytest

from app.market_data.engine import MarketDataEngine
from app.market_data.instruments import binance_instrument
from app.market_data.model import OpenInterestPoint
from app.market_data.store import MarketDataV2Store


class FakeAdapter:
    base = int(time.time() * 1000) // 300_000 * 300_000

    async def fetch_oi_history(self, instrument, interval, limit):
        return [OpenInterestPoint(ts=self.base, amount=100, value=1000, interval=interval, source="fake"),
                OpenInterestPoint(ts=self.base + 300_000, amount=110, value=1100, interval=interval, source="fake")]

    async def fetch_oi_current(self, instrument):
        return OpenInterestPoint(ts=self.base + 600_000, amount=115, interval="snapshot", source="fake")

    async def close(self):
        pass


@pytest.mark.asyncio
async def test_sync_oi_does_not_append_snapshot_to_native_series(tmp_path):
    store = MarketDataV2Store(tmp_path / "v2.db")
    engine = MarketDataEngine(adapter=FakeAdapter(), store=store)
    inst = binance_instrument("BTCUSDT")
    result = await engine.sync_oi(inst, "5m", limit=10)
    assert result["quality"] == "ok"
    assert result["points"] == 2
    assert result["current"]["amount"] == 115
    rows = store.oi_series("binance", "usdm_perp", "BTCUSDT", "5m")
    assert [r["ts"] for r in rows] == [FakeAdapter.base, FakeAdapter.base + 300_000]
    payload = engine.oi(inst, "5m", hours=1)
    assert payload["latest"]["amount"] == 110
    assert payload["latest_change"]["change"] == 10
    store.close()
