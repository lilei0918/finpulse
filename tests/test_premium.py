"""TradFi 永续溢价计算。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import premium


def _item(symbol: str):
    return SimpleNamespace(key=f"{symbol}.PERP", symbol=symbol, market="us_perp", source="binance_tradifi")


def test_yahoo_mapping_for_us_hk_kr_and_synthetic():
    assert premium.yahoo_for("NVDAUSDT") == ("NVDA", "USD")
    assert premium.yahoo_for("HK0700USDT") == ("0700.HK", "HKD")
    assert premium.yahoo_for("SKHYNIXUSDT") == ("000660.KS", "KRW")
    assert premium.yahoo_for("ANTUSDT") == ("ANT", "USD")
    assert premium.yahoo_for("ANTHROPICUSDT") == ("ANT", "USD")
    assert premium.yahoo_for("ZHONGJIUSDT") == ("300308.SZ", "CNY")
    assert premium.yahoo_for("OPENAIUSDT") is None
    assert premium.yahoo_for("XAUUSDT") is None


@pytest.mark.asyncio
async def test_premium_calculation_usd(monkeypatch):
    async def stock(*_args):
        return 100.0, "USD", 1_800_000_000.0, 0.01

    async def fx(*_args):
        return 1.0, ""

    monkeypatch.setattr(premium, "_stock_quote", stock)
    monkeypatch.setattr(premium, "_fx_quote", fx)
    tick = SimpleNamespace(price=110.0, extra={
        "mark_price": 109.0, "index_price": 105.0, "funding_rate": 0.0001,
    })
    result = await premium.premium_for(_item("NVDAUSDT"), tick)
    assert result["available"] is True
    assert result["stock_usdt"] == pytest.approx(100.0)
    assert result["premium_pct"] == pytest.approx(10.0)
    assert result["index_premium_pct"] == pytest.approx(5.0)
    assert result["basis_pct"] == pytest.approx((110.0 / 105.0 - 1) * 100)


@pytest.mark.asyncio
async def test_premium_calculation_krw(monkeypatch):
    async def stock(*_args):
        return 1_000_000.0, "KRW", 1_800_000_000.0, 0.01

    async def fx(*_args):
        return 1300.0, "KRW=X"

    monkeypatch.setattr(premium, "_stock_quote", stock)
    monkeypatch.setattr(premium, "_fx_quote", fx)
    tick = SimpleNamespace(price=800.0, extra={"index_price": 780.0})
    result = await premium.premium_for(_item("SKHYNIXUSDT"), tick)
    assert result["stock_usdt"] == pytest.approx(1_000_000.0 / 1300.0)
    assert result["premium_pct"] == pytest.approx((800.0 / (1_000_000.0 / 1300.0) - 1) * 100)


@pytest.mark.asyncio
async def test_premium_hides_when_contract_price_missing(monkeypatch):
    async def stock(*_args):
        return 100.0, "USD", 1_800_000_000.0, 0.01

    monkeypatch.setattr(premium, "_stock_quote", stock)
    result = await premium.premium_for(_item("NVDAUSDT"), None)
    assert result["available"] is False
    assert result["reason"] == "no_contract_price"


@pytest.mark.asyncio
async def test_hk_quanto_contract_compares_in_local_currency(monkeypatch):
    async def stock(*_args):
        return 352.0, "HKD", 1_800_000_000.0, 0.01

    async def fx(*_args):
        return 7.8, "HKD=X"

    monkeypatch.setattr(premium, "_stock_quote", stock)
    monkeypatch.setattr(premium, "_fx_quote", fx)
    tick = SimpleNamespace(price=356.0, extra={"index_price": 355.0})
    result = await premium.premium_for(_item("HK0700USDT"), tick)
    assert result["price_mode"] == "local"
    assert result["stock_usdt"] == pytest.approx(352.0)
    assert result["premium_pct"] == pytest.approx((356.0 / 352.0 - 1) * 100)


@pytest.mark.asyncio
async def test_batch_premium_uses_cached_stock_price(monkeypatch):
    async def fx(*_args):
        return 1.0, ""

    monkeypatch.setattr(premium, "_ensure_batch", lambda _tickers: None)
    monkeypatch.setattr(premium, "_fx_quote", fx)
    item = _item("NVDAUSDT")
    tick = SimpleNamespace(price=110.0, extra={"index_price": 105.0})
    premium._batch_cache["NVDA"] = (__import__("time").time(), 100.0, "USD")
    result = await premium.premium_batch([item], {item.key: tick})
    assert result[item.key]["available"] is True
    assert result[item.key]["premium_pct"] == pytest.approx(10.0)
