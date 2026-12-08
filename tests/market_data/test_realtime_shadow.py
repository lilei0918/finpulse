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


@pytest.mark.asyncio
async def test_shadow_quote_compare_against_v1_snapshot():
    snapshot = {"ticks": {"BTC.PERP": {"price": 100.0, "ts_exchange": 1000}}}
    shadow = RealtimeShadow(
        [binance_instrument("BTCUSDT")], feed_factory=FakeFeed,
        snapshot_provider=lambda: snapshot, tick_keys={"BTCUSDT": ["BTC.PERP"]},
    )
    shadow._on_event({"type": "trade", "symbol": "BTC/USDT:USDT",
                      "price": 100.01, "ts": 1000})
    compare = shadow.snapshot()["quote_compare"]
    assert compare["compared"] == 1
    assert compare["mismatched"] == 0
    assert compare["max_bps"] > 0


@pytest.mark.asyncio
async def test_shadow_quote_stats_persist(tmp_path):
    from app.market_data.store import MarketDataV2Store
    store = MarketDataV2Store(tmp_path / "v2.db")
    snapshot = {"ticks": {"BTC.PERP": {"price": 100.0, "ts_exchange": 1000}}}
    shadow = RealtimeShadow([binance_instrument("BTCUSDT")], feed_factory=FakeFeed,
                            store=store, snapshot_provider=lambda: snapshot,
                            tick_keys={"BTCUSDT": ["BTC.PERP"]})
    shadow._on_event({"type": "trade", "symbol": "BTC/USDT:USDT", "price": 100.01,
                      "ts": 1000, "exchange": "binanceusdm"})
    await shadow._flush_quotes()
    rows = store.shadow_quote_series(hours=24 * 30)
    assert rows and rows[0]["compared"] == 1
    store.close()


@pytest.mark.asyncio
async def test_shadow_skips_stale_v1_tick():
    snapshot = {"ticks": {"BTC.PERP": {"price": 100.0, "ts_exchange": 1000}}}
    shadow = RealtimeShadow([binance_instrument("BTCUSDT")], feed_factory=FakeFeed,
                            snapshot_provider=lambda: snapshot,
                            tick_keys={"BTCUSDT": ["BTC.PERP"]})
    shadow._on_event({"type": "trade", "symbol": "BTC/USDT:USDT", "price": 100.5,
                      "ts": 9000})
    compare = shadow.snapshot()["quote_compare"]
    assert compare["compared"] == 0
    assert compare["skipped_stale"] == 1


@pytest.mark.asyncio
async def test_shadow_mismatch_uses_ten_bps_threshold():
    snapshot = {"ticks": {"BTC.PERP": {"price": 100.0, "ts_exchange": 1000}}}
    shadow = RealtimeShadow([binance_instrument("BTCUSDT")], feed_factory=FakeFeed,
                            snapshot_provider=lambda: snapshot,
                            tick_keys={"BTCUSDT": ["BTC.PERP"]})
    shadow._on_event({"type": "trade", "symbol": "BTC/USDT:USDT", "price": 100.05,
                      "ts": 1000})
    assert shadow.snapshot()["quote_compare"]["mismatched"] == 0
    shadow._on_event({"type": "trade", "symbol": "BTC/USDT:USDT", "price": 100.2,
                      "ts": 1000})
    assert shadow.snapshot()["quote_compare"]["mismatched"] == 1
