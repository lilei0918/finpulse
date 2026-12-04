from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.search import search_tencent
from app.sources.stock_global import _interval, fetch_klines_with_source


class _Resp:
    def __init__(self, payload=None, content: bytes = b"", status: int = 200):
        self._payload = payload or {}
        self.content = content
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http error")


class _TencentSearchClient:
    def __init__(self, hint: str):
        self.hint = hint

    async def get(self, *_args, **_kwargs):
        text = f'v_hint="{self.hint}"'
        return _Resp(content=text.encode("utf-8"))


@pytest.mark.asyncio
async def test_search_tencent_parses_us_hk_cn():
    client = _TencentSearchClient(
        r"us~nvda.oq~\u82f1\u4f1f\u8fbe~ywd~GP^"
        r"hk~00700~\u817e\u8baf\u63a7\u80a1~txkg~GP^"
        r"sh~600519~\u8d35\u5dde\u8305\u53f0~gzmt~GP-A^"
        r"hk~13005~\u817e\u8baf\u6cd5\u5174~txfx~QZ"
    )
    rows = await search_tencent(client, "腾讯", 8)
    keys = [row["key"] for row in rows]
    assert "NVDA.US" in keys
    assert "00700.HK" in keys
    assert "600519.SH" in keys
    # 权证不能当正股加入自选。
    assert all(row["key"] != "13005.HK" for row in rows)
    cn = next(row for row in rows if row["key"] == "600519.SH")
    assert cn["provider"] == "cn_stock"
    assert cn["market"] == "cn"


class _KlineClient:
    def __init__(self, yahoo_chart: dict):
        self.yahoo_chart = yahoo_chart

    async def get(self, *_args, **_kwargs):
        return _Resp({"chart": {"result": [self.yahoo_chart]}})


@pytest.mark.asyncio
async def test_global_kline_unified_yahoo_for_all_periods():
    chart = {"timestamp": [1_700_000_000], "indicators": {"quote": [{
        "open": [10.0], "high": [11.0], "low": [9.5], "close": [10.5], "volume": [1],
    }]}}
    item = SimpleNamespace(symbol="AAPL", market="us")
    for interval in ("1d", "4h"):
        rows, source = await fetch_klines_with_source(_KlineClient(chart), item, interval, 40)
        assert source == "global-yahoo"
        assert len(rows) == 1


class _ExtClient:
    def __init__(self, line: str):
        self.line = line

    async def get(self, *_args, **_kwargs):
        return _Resp(content=self.line.encode("gbk"))


def _sina_line(ext_price: str, ext_pct: str = "1.00") -> str:
    fields = ["0"] * 40
    fields[0] = "Apple"
    fields[1] = "100.00"
    fields[2] = "1.00"
    fields[21] = ext_price
    fields[22] = "0.50"
    fields[23] = ext_pct
    from datetime import datetime
    from zoneinfo import ZoneInfo
    fields[24] = datetime.now(ZoneInfo("America/New_York")).strftime("%b %d %I:%M%p EST")
    return 'var hq_str_gb_aapl="' + ",".join(fields) + '";'


@pytest.mark.asyncio
async def test_extended_quotes_use_sina_when_us_pre_or_post(monkeypatch):
    from app.sources import stock_global
    monkeypatch.setattr(stock_global, "session_for", lambda *_: {"session": "post"})
    monkeypatch.setattr(stock_global, "_EXTENDED_CACHE", (0.0, {}))
    items = [SimpleNamespace(symbol="AAPL", market="us")]
    rows = await stock_global.fetch_extended_quotes(_ExtClient(_sina_line("101.00")), items)
    assert rows["AAPL"]["session"] == "post"
    assert rows["AAPL"]["price"] == 101.0
    assert abs(rows["AAPL"]["change_pct"] - 1.0) < 1e-9


@pytest.mark.asyncio
async def test_extended_quotes_skip_regular_session(monkeypatch):
    from app.sources import stock_global
    monkeypatch.setattr(stock_global, "session_for", lambda *_: {"session": "regular"})
    items = [SimpleNamespace(symbol="AAPL", market="us")]
    rows = await stock_global.fetch_extended_quotes(_ExtClient(_sina_line("101.00")), items)
    assert rows == {}


def test_yahoo_intraday_ranges_respect_limits():
    # 15m/30m 用 3mo 会被 Yahoo 422，默认 15m 图会整张失败。
    for interval in ("5m", "15m", "30m"):
        _, range_, _ = _interval(interval)
        assert range_ == "60d"
    assert _interval("1m")[1] == "5d"
    assert _interval("1h")[1] == "2y"
    # range=max 会返回 170 个季度点，1d/1w/1M 相同；必须用 period1/period2。
    for interval in ("1d", "1w", "1M", "3d", "1y"):
        assert _interval(interval)[1] == "period"


class _FallbackClient:
    async def get(self, url, *_args, **_kwargs):
        if "sinajs" in url:
            return _Resp(content=b"")
        return _Resp({
            "FormattedQuoteResult": {"FormattedQuote": [{
                "symbol": "AAPL", "last": "100.00",
                "ExtendedMktQuote": {
                    "type": "POST_MKT", "last": "101.00",
                },
            }]},
        })


@pytest.mark.asyncio
async def test_extended_quotes_fall_back_to_cnbc(monkeypatch):
    from app.sources import stock_global
    monkeypatch.setattr(stock_global, "session_for", lambda *_: {"session": "post"})
    monkeypatch.setattr(stock_global, "_EXTENDED_CACHE", (0.0, {}))
    items = [SimpleNamespace(symbol="AAPL", market="us")]
    rows = await stock_global.fetch_extended_quotes(_FallbackClient(), items)
    assert rows["AAPL"]["session"] == "post"
    assert rows["AAPL"]["price"] == 101.0
    assert abs(rows["AAPL"]["change_pct"] - 1.0) < 1e-9
