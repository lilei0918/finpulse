"""指标 API 的纯逻辑部分（不触网）。"""

from __future__ import annotations

import asyncio

import pytest

from app.main import _series_identity, api_indicator_meta, app, parse_indicator_names


def test_parse_names_basic():
    specs = parse_indicator_names("ema:9,21|rsi:14")
    assert [s.name for s in specs] == ["ema", "ema", "rsi"]
    assert [s.params for s in specs] == [{"period": 9}, {"period": 21}, {"period": 14}]
    assert [s.label for s in specs] == ["ema:9", "ema:21", "rsi:14"]


def test_parse_names_modes_and_keyvalue():
    specs = parse_indicator_names("vwap:day_utc|ema:period=50")
    assert specs[0].params == {"mode": "day_utc"}
    assert specs[1].params == {"period": 50}


def test_parse_names_empty():
    assert parse_indicator_names("") == []
    assert parse_indicator_names("  |  ") == []


class _Item:
    def __init__(self, source: str, symbol: str, market: str = "crypto"):
        self.source = source
        self.symbol = symbol
        self.market = market


class _Cfg:
    def __init__(self, items):
        self.items = {f"{i.symbol}": i for i in items}


class _Store:
    def __init__(self, items):
        self.config = _Cfg(items)


@pytest.fixture()
def fake_store():
    original = getattr(app.state, "store", None)
    app.state.store = _Store([
        _Item("binance_futures", "BTCUSDT"),
        _Item("binance_tradifi", "NVDAUSDT", "macro"),
        _Item("cn_stock", "600519", "cn"),
        _Item("global_stock", "AAPL", "us"),
        _Item("global_stock", "HK0700", "hk"),
        _Item("binance_spot", "BTCUSDT.SPOT"),
    ])
    yield
    app.state.store = original


def test_identity_mapping(fake_store):
    assert _series_identity("BTCUSDT", "15m", "binance-contract", False).market_type == "crypto_perp"
    assert _series_identity("NVDAUSDT", "15m", "binance-contract", False).market_type == "tradfi_perp"
    cn = _series_identity("600519", "1d", "cn-tencent", False)
    assert (cn.market_type, cn.exchange) == ("cn_stock", "tencent")
    us = _series_identity("AAPL", "1d", "global-yahoo", False)
    assert (us.market_type, us.exchange) == ("us_stock", "yahoo")
    hk = _series_identity("HK0700", "1d", "global-yahoo", False)
    assert hk.market_type == "hk_stock"
    spot = _series_identity("BTCUSDT.SPOT", "1m", "binance-spot", True)
    assert spot.market_type == "crypto_spot"


def test_meta_endpoint_lists_implemented_and_planned():
    response = asyncio.run(api_indicator_meta())
    import json

    payload = json.loads(response.body)
    names = {item["name"]: item for item in payload["indicators"]}
    assert {"sma", "ema", "rsi", "atr", "volume_ma", "vwap", "rvol"} <= set(names)
    assert names["sma"]["implemented"] is True
    assert names["oi"]["implemented"] is False
