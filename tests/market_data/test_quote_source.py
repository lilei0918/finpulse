from __future__ import annotations

from types import SimpleNamespace

from app.market_data.quote_source import CryptofeedQuoteSource


def make_source():
    item = SimpleNamespace(key="BTC.PERP", symbol="BTCUSDT", market="crypto",
                           source="binance_futures", quality="realtime")
    ticks = []
    source = CryptofeedQuoteSource([item], lambda status: None, adapter=None)
    source._emit = ticks.append
    return source, ticks


def test_trade_emits_authoritative_price():
    source, ticks = make_source()
    source._on_event({"type": "trade", "symbol": "BTCUSDT", "price": 100.0,
                      "ts": 1000, "received_at": 1000})
    assert ticks and ticks[-1].price == 100.0
    assert ticks[-1].source == "binance_futures"
    assert source.health()[0] is True


def test_funding_and_oi_merge_into_extra():
    source, ticks = make_source()
    source._on_event({"type": "funding", "symbol": "BTCUSDT", "mark_price": 101,
                      "rate": 0.0001, "index_price": 100.5, "next_funding_ts": 9000,
                      "ts": 2000, "received_at": 2000})
    extra = ticks[-1].extra
    assert extra["mark_price"] == 101
    assert extra["funding_rate"] == 0.0001
    source._on_event({"type": "open_interest", "symbol": "BTCUSDT",
                      "amount": 123, "ts": 3000, "received_at": 3000})
    assert ticks[-1].extra["open_interest"] == 123


def test_unknown_symbol_is_ignored():
    source, ticks = make_source()
    source._on_event({"type": "trade", "symbol": "ETHUSDT", "price": 1,
                      "received_at": 1})
    assert ticks == []


def test_add_remove_item_rebuilds_symbol_map():
    source, _ = make_source()
    item = SimpleNamespace(key="ETH.PERP", symbol="ETHUSDT", market="crypto",
                           source="binance_futures", quality="realtime")
    assert source.add_item(item) is True
    assert "ETHUSDT" in source.by_symbol
    assert source.remove_item("ETH.PERP") is True
    assert "ETHUSDT" not in source.by_symbol
    assert source.remove_item("ETH.PERP") is False


def test_spot_source_identity_and_symbols():
    item = SimpleNamespace(key="BTC.SPOT", symbol="BTCUSDT", market="crypto",
                           source="binance_spot", quality="realtime")
    source = CryptofeedQuoteSource([item], lambda status: None, adapter=None,
                                   exchange="binance", name="binance_spot",
                                   source_kinds=("binance_spot",))
    assert source.name == "binance_spot"
    assert source.items and source.items[0].key == "BTC.SPOT"
    from app.market_data.cryptofeed_feed import CryptofeedRealtime
    assert CryptofeedRealtime.cryptofeed_symbol("binance", "BTCUSDT") == "BTC-USDT"


def test_legal_restriction_uses_long_probe_not_fast_restart():
    from app.market_data.quote_source import (
        _is_legal_restriction, _transient_restart_delay,
    )
    assert _is_legal_restriction("ClientResponseError: 451 restricted location")
    assert _is_legal_restriction("451")
    assert not _is_legal_restriction("ConnectionResetError")
    assert not _is_legal_restriction("")
    assert [_transient_restart_delay(n) for n in (1, 2, 3, 4, 5, 10)] == [
        5.0, 10.0, 20.0, 40.0, 60.0, 60.0,
    ]


def test_light_probe_detects_recovered_ip():
    import asyncio
    from types import SimpleNamespace
    from app.market_data.quote_source import CryptofeedQuoteSource

    class Adapter:
        def __init__(self, ok):
            self.ok = ok
        async def fetch_ticker(self, inst):
            if not self.ok:
                raise OSError("451 restricted")
            return {"price": 1}

    item = SimpleNamespace(key="BTC.PERP", symbol="BTCUSDT", market="crypto",
                           source="binance_futures", quality="realtime")
    source = CryptofeedQuoteSource([item], lambda status: None, Adapter(False))
    source.instruments["BTCUSDT"] = object()
    assert asyncio.run(source._probe_recovery()) is False
    source.adapter = Adapter(True)
    assert asyncio.run(source._probe_recovery()) is True


def test_first_live_message_clears_stale_legal_state():
    source, ticks = make_source()
    recovered = []
    source._on_recovered = lambda: recovered.append(True)
    source._legal_logged = True
    source._on_event({"type": "trade", "symbol": "BTCUSDT", "price": 100.0,
                      "ts": 1000, "received_at": 1000})
    assert recovered == [True]
    assert source._legal_logged is False
    assert ticks and ticks[-1].price == 100.0
