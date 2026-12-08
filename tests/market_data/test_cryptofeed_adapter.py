from __future__ import annotations

from types import SimpleNamespace

from app.market_data.cryptofeed_feed import CryptofeedRealtime


def test_trade_normalisation_has_provenance():
    feed = CryptofeedRealtime(exchange="binanceusdm", symbols=["BTC/USDT:USDT"])
    payload = feed._normalise("trade", SimpleNamespace(
        symbol="BTC/USDT:USDT", timestamp=1.5, price=100.0, amount=0.1,
        side="buy", id="x",
    ))
    assert payload["type"] == "trade"
    assert payload["ts"] == 1500
    assert payload["source"] == "cryptofeed:binanceusdm"


def test_candle_normalisation_keeps_closed_flag():
    feed = CryptofeedRealtime(exchange="binance", symbols=["BTC/USDT"])
    payload = feed._normalise("candle", SimpleNamespace(
        symbol="BTC/USDT", start=2.0, open=1, high=2, low=0.5, close=1.5,
        volume=10, closed=False,
    ))
    assert payload["ts"] == 2000
    assert payload["closed"] is False


def test_cryptofeed_symbol_mapping():
    assert CryptofeedRealtime.cryptofeed_symbol("binanceusdm", "BTC/USDT:USDT") == "BTC-USDT-PERP"
    assert CryptofeedRealtime.cryptofeed_symbol("binanceusdm", "BTCUSDT") == "BTC-USDT-PERP"
    assert CryptofeedRealtime.cryptofeed_symbol("binance", "ETH/USDT") == "ETH-USDT"
    assert CryptofeedRealtime.cryptofeed_symbol("okx", "BTC/USDT:USDT") == "BTC-USDT-SWAP"
