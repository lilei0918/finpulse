from __future__ import annotations

import asyncio

import pytest

from app.market_data.instruments import binance_instrument
from app.market_data.realtime_shadow import RealtimeShadow


class FakeStats:
    def to_dict(self):
        return {"connected": True, "messages": 1}


class FakeFeed:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.stats = FakeStats()

    async def start(self):
        self.kwargs["on_event"]({"type": "trade", "symbol": "BTCUSDT",
                                 "price": 1.0})

    async def stop(self):
        pass


@pytest.mark.asyncio
async def test_shadow_records_events_without_authoritative_claim():
    shadow = RealtimeShadow([binance_instrument("BTCUSDT")],
                            feed_factory=FakeFeed)
    await shadow.start()
    await asyncio.sleep(0.01)
    snapshot = shadow.snapshot()
    assert snapshot["authoritative"] is False
    assert snapshot["events"] == 1
    assert snapshot["events_by_type"]["trade"] == 1
    assert snapshot["last_event"]["price"] == 1.0
    await shadow.stop()


def test_shadow_groups_ccxt_symbols_by_exchange():
    shadow = RealtimeShadow([binance_instrument("BTCUSDT"),
                             binance_instrument("ETHUSDT")])
    groups = dict(shadow._group())
    assert groups["binanceusdm"] == ["BTC/USDT:USDT", "ETH/USDT:USDT"]
