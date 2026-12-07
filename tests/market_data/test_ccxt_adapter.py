from __future__ import annotations

import pytest

from app.market_data.ccxt_adapter import CcxtAdapter
from app.market_data.instruments import binance_instrument


class FakeExchange:
    def __init__(self):
        self.kline_calls = 0
        self.oi_calls = 0

    def fapiPublicGetKlines(self, params):
        self.kline_calls += 1
        limit = params["limit"]
        end = params.get("endTime")
        if end is None:
            end = 1_796_000_000_000
        rows = []
        for i in range(limit):
            ts = end - i * 300_000
            rows.append([ts, "1", "2", "0.5", "1.5", "10", ts + 299_999,
                         "15", 3, "4", "6", "0"])
        return list(reversed(rows))

    def fapiDataGetOpenInterestHist(self, params):
        self.oi_calls += 1
        limit = params["limit"]
        end = params.get("endTime") or 1_796_000_000_000
        return [{"timestamp": end - i * 300_000, "sumOpenInterest": str(100 + i),
                 "sumOpenInterestValue": str(1000 + i)} for i in range(limit)]

    def fetch_funding_rate_history(self, symbol, limit=200):
        return [{"timestamp": 1_000_000, "fundingRate": 0.0001,
                 "info": {"fundingTime": 1_000_000, "fundingRate": 0.0001}}][:limit]

    def fetch_open_interest(self, symbol):
        return {"timestamp": 2_000_000, "openInterestAmount": 50,
                "openInterestValue": 500, "info": {}}


@pytest.mark.asyncio
async def test_binance_bars_page_backward_without_duplicates():
    fake = FakeExchange()
    adapter = CcxtAdapter(exchanges={"binanceusdm": fake})
    inst = binance_instrument("BTCUSDT")
    bars = await adapter.fetch_bars(inst, "5m", limit=3200)
    assert len(bars) == 3200
    assert len({b.ts for b in bars}) == 3200
    assert fake.kline_calls == 3
    assert bars == sorted(bars, key=lambda b: b.ts)


@pytest.mark.asyncio
async def test_oi_pagination_keeps_native_unit():
    fake = FakeExchange()
    adapter = CcxtAdapter(exchanges={"binanceusdm": fake})
    inst = binance_instrument("BTCUSDT")
    points = await adapter.fetch_oi_history(inst, "5m", limit=1000)
    assert len(points) == 1000
    assert fake.oi_calls == 2
    assert all(p.amount_unit == "contracts" and p.native_sampling for p in points)


@pytest.mark.asyncio
async def test_funding_and_current_oi():
    adapter = CcxtAdapter(exchanges={"binanceusdm": FakeExchange()})
    inst = binance_instrument("BTCUSDT")
    funding = await adapter.fetch_funding_history(inst, limit=1)
    assert funding[0].rate == 0.0001
    current = await adapter.fetch_oi_current(inst)
    assert current.amount == 50
    assert current.base_quantity == 50
