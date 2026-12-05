"""美股扩展时段与当前日线补齐的纯函数回归。"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.sources import stock_global


ET = ZoneInfo("America/New_York")


class _FrozenDateTime(datetime):
    frozen = datetime(2026, 12, 4, 20, 5, tzinfo=ET)

    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return cls.frozen.replace(tzinfo=None)
        return cls.frozen.astimezone(tz)


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class _Client:
    def __init__(self, payload):
        self.payload = payload

    async def get(self, *args, **kwargs):
        return _Response(self.payload)


def _item(symbol="MSTR", market="us"):
    return SimpleNamespace(symbol=symbol, market=market)


def _payload(timestamps, closes, regular_start, regular_end, regular_price, previous_close=None):
    return {"chart": {"result": [{
        "meta": {
            "currentTradingPeriod": {
                "regular": {"start": regular_start, "end": regular_end},
            },
            "regularMarketPrice": regular_price,
            "previousClose": previous_close,
        },
        "timestamp": timestamps,
        "indicators": {"quote": [{"close": closes}]},
    }]}}


def test_current_daily_row_appends_real_today_bar(monkeypatch):
    monkeypatch.setattr(stock_global, "datetime", _FrozenDateTime)
    prev = int(datetime(2026, 12, 3, 9, 30, tzinfo=ET).timestamp() * 1000)
    bars = [stock_global._stock_row(prev, 73.22, 75.4, 69.31, 70.96, 95_829_500)]
    tick = {"price": 64.4, "extra": {"open": 70.32, "high": 70.86, "low": 63.53, "volume": 67_920_570}}
    out = stock_global.current_daily_row(bars, tick, "1d")
    assert len(out) == 2
    row = out[-1]
    assert row[0] == int(datetime(2026, 12, 4, 9, 30, tzinfo=ET).timestamp() * 1000)
    assert row[1:6] == [70.32, 70.86, 63.53, 64.4, 67_920_570]
    assert row[6:] == [None] * 6


def test_current_daily_row_skips_duplicate_and_missing_fields(monkeypatch):
    monkeypatch.setattr(stock_global, "datetime", _FrozenDateTime)
    today = int(datetime(2026, 12, 4, 9, 30, tzinfo=ET).timestamp() * 1000)
    bars = [stock_global._stock_row(today, 70.0, 71.0, 69.0, 70.0, 1)]
    tick = {"price": 64.4, "extra": {"open": 70.0, "high": 71.0, "low": 63.0, "volume": 2}}
    assert stock_global.current_daily_row(bars, tick, "1d") is bars
    assert stock_global.current_daily_row(bars, tick, "5m") is bars
    assert stock_global.current_daily_row(bars, {"price": 64.4, "extra": {}}, "1d") is bars


def test_current_daily_row_skips_before_regular_open(monkeypatch):
    class PreOpen(_FrozenDateTime):
        frozen = datetime(2026, 12, 4, 8, 30, tzinfo=ET)
    monkeypatch.setattr(stock_global, "datetime", PreOpen)
    bars = [stock_global._stock_row(1, 70.0, 71.0, 69.0, 70.0, 1)]
    tick = {"price": 64.4, "extra": {"open": 70.0, "high": 71.0, "low": 63.0, "volume": 2}}
    assert stock_global.current_daily_row(bars, tick, "1d") is bars


@pytest.mark.asyncio
async def test_fetch_yahoo_extended_post_market():
    stock_global._YAHOO_EXT_CACHE.clear()
    payload = _payload([900, 1000, 1900, 2000, 2100], [60.0, 63.0, 64.0, 64.4, 61.06],
                       regular_start=1000, regular_end=2000, regular_price=64.4)
    data = await stock_global.fetch_yahoo_extended(_Client(payload), _item())
    assert data is not None
    assert data["session"] == "post"
    assert data["price"] == pytest.approx(61.06)
    assert data["regular_price"] == pytest.approx(64.4)
    assert data["change_pct"] == pytest.approx((61.06 / 64.4 - 1) * 100)


@pytest.mark.asyncio
async def test_fetch_yahoo_extended_pre_market_and_regular_skip():
    stock_global._YAHOO_EXT_CACHE.clear()
    pre = _payload([100, 200, 300], [70.0, 70.2, 70.1],
                   regular_start=1000, regular_end=2000, regular_price=70.0,
                   previous_close=70.5)
    data = await stock_global.fetch_yahoo_extended(_Client(pre), _item())
    assert data is not None and data["session"] == "pre"
    assert data["regular_price"] == pytest.approx(70.5)

    stock_global._YAHOO_EXT_CACHE.clear()
    regular = _payload([1000, 1500, 1990], [64.0, 64.2, 64.4],
                       regular_start=1000, regular_end=2000, regular_price=64.4)
    assert await stock_global.fetch_yahoo_extended(_Client(regular), _item()) is None


class _ProfileClient:
    def __init__(self):
        self.urls = []

    async def get(self, url, params=None, headers=None, timeout=None):
        self.urls.append((url, params))
        if "PC_HKF10" in url:
            return _Response({"zqzl": {"zqjc": "腾讯控股", "ssrq": "2004/6/16 0:00:00"},
                              "gszl": {"gsmc": "腾讯控股有限公司", "gsjs": "互联网科技公司",
                                       "sshy": "软件服务", "ygrs": "87,412", "gswz": "www.tencent.com",
                                       "zcd": "开曼群岛"}})
        if "CoreConception" in url:
            return _Response({"ssbk": [{"BOARD_NAME": "食品饮料"}, {"BOARD_NAME": "白酒Ⅱ"},
                                       {"BOARD_NAME": "食品饮料"}]})
        return _Response({"jbzl": [{"ORG_NAME": "贵州茅台酒股份有限公司", "EM2016": "食品饮料-饮料-白酒",
                                    "ORG_PROFILE": "白酒龙头", "EMP_NUM": 34992, "ORG_WEB": "www.moutaichina.com",
                                    "PROVINCE": "贵州"}],
                          "fxxg": [{"LISTING_DATE": "2001-08-27 00:00:00"}]})


@pytest.mark.asyncio
async def test_fetch_stock_profile_cn_and_hk():
    stock_global._PROFILE_CACHE.clear()
    client = _ProfileClient()
    cn = await stock_global.fetch_stock_profile(client, _item("600519", "cn"))
    assert cn and cn["industry"] == "食品饮料-饮料-白酒"
    assert cn["brief"] == "白酒龙头"
    assert cn["concepts"] == ["食品饮料", "白酒Ⅱ"]
    assert cn["listing_date"] == "2001-08-27"
    assert any("SH600519" in str(params) for _, params in client.urls)

    stock_global._PROFILE_CACHE.clear()
    hk = await stock_global.fetch_stock_profile(client, _item("00700", "hk"))
    assert hk and hk["name"] == "腾讯控股有限公司"
    assert hk["industry"] == "软件服务"
    assert hk["brief"] == "互联网科技公司"
