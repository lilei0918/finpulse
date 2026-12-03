from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.search import search_tencent
from app.sources.stock_global import _tencent_history_code, fetch_klines_with_source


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
    def __init__(self, tencent_rows: list, yahoo_chart: dict):
        self.tencent_rows = tencent_rows
        self.yahoo_chart = yahoo_chart

    async def get(self, url, *_args, **_kwargs):
        if "fqkline" in url:
            return _Resp({"data": {"hk00700": {"day": self.tencent_rows}}})
        return _Resp({"chart": {"result": [self.yahoo_chart]}})


def _tencent_rows(n: int) -> list[list]:
    from datetime import date, timedelta
    start = date(2026, 1, 1)
    return [
        [(start + timedelta(days=i)).isoformat(), "10.0", "10.5", "11.0", "9.5", "1000"]
        for i in range(n)
    ]


@pytest.mark.asyncio
async def test_global_kline_prefers_tencent_when_history_enough():
    chart = {"timestamp": [1_700_000_000], "indicators": {"quote": [{
        "open": [10.0], "high": [11.0], "low": [9.5], "close": [10.5], "volume": [1],
    }]}}
    item = SimpleNamespace(symbol="00700", market="hk")
    rows, source = await fetch_klines_with_source(_KlineClient(_tencent_rows(40), chart), item, "1d", 40)
    assert source == "global-tencent"
    assert len(rows) == 40


@pytest.mark.asyncio
async def test_global_kline_falls_back_to_yahoo_when_tencent_history_short():
    chart = {"timestamp": [1_700_000_000], "indicators": {"quote": [{
        "open": [10.0], "high": [11.0], "low": [9.5], "close": [10.5], "volume": [1],
    }]}}
    item = SimpleNamespace(symbol="AAPL", market="us")
    rows, source = await fetch_klines_with_source(_KlineClient(_tencent_rows(2), chart), item, "1d", 40)
    assert source == "global-yahoo"
    assert len(rows) == 1


class _QuoteClient:
    async def get(self, *_args, **_kwargs):
        return _Resp(content=b'v_usAAPL="200~Apple~AAPL.OQ~346.85";')


@pytest.mark.asyncio
async def test_tencent_us_history_code_uses_exchange_suffix():
    from app.sources import stock_global
    stock_global._TENCENT_HISTORY_CODE.clear()
    code = await _tencent_history_code(_QuoteClient(), SimpleNamespace(symbol="AAPL", market="us"))
    assert code == "usAAPL.OQ"
    stock_global._TENCENT_HISTORY_CODE.clear()
