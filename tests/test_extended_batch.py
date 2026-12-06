"""批量扩展行情端点：只验证 key/ticker 映射与批量转发，不联网。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app import main as main_module
from app.sources import stock_global


def _item(key: str, symbol: str, source: str, market: str):
    return SimpleNamespace(key=key, symbol=symbol, source=source, market=market)


@pytest.fixture(autouse=True)
def _isolate_last_cache(tmp_path, monkeypatch):
    """接口会落盘「最近一次扩展时段」：测试必须隔离，且不得打真实 Yahoo。"""
    monkeypatch.setenv("FINPULSE_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("TBOARD_CACHE_DIR", raising=False)

    async def _no_yahoo(_client, _item):
        return None

    monkeypatch.setattr(main_module, "fetch_yahoo_extended", _no_yahoo)


def _store(items: dict):
    return SimpleNamespace(config=SimpleNamespace(items=items))


@pytest.mark.asyncio
async def test_extended_batch_maps_tradifi_and_us_stock(monkeypatch):
    items = {
        "NVDAUSDT.PERP": _item("NVDAUSDT.PERP", "NVDAUSDT", "binance_tradifi", "us_perp"),
        "AAPL.US": _item("AAPL.US", "AAPL", "global_stock", "us"),
        "0700.HK": _item("0700.HK", "00700", "global_stock", "hk"),
    }
    calls: list[list] = []

    async def fake_extended(_client, stubs, **_kwargs):
        calls.append(list(stubs))
        return {"NVDA": {"session": "post", "change_pct": 1.5,
                         "price": 101.0, "regular_price": 100.0}}

    monkeypatch.setattr(main_module, "fetch_extended_quotes", fake_extended)
    monkeypatch.setattr(main_module.app.state, "store", _store(items), raising=False)
    monkeypatch.setattr(main_module.app.state, "http", object(), raising=False)

    response = await main_module.api_extended_batch(
        {"keys": ["NVDAUSDT.PERP", "AAPL.US", "0700.HK"]},
    )
    data = json.loads(response.body)

    # 港股不进入美股扩展行情；结果按原始 key 返回。
    assert data["quality"] == "ok"
    assert set(data["items"]) == {"NVDAUSDT.PERP"}
    assert data["items"]["NVDAUSDT.PERP"]["change_pct"] == pytest.approx(1.5)
    assert data["items"]["NVDAUSDT.PERP"]["session"] == "post"

    # 一次批量调用，替身条目都是 market="us"；合约与正股都映射到了 ticker。
    assert len(calls) == 1
    assert [stub.market for stub in calls[0]] == ["us", "us"]
    assert sorted(stub.symbol for stub in calls[0]) == ["AAPL", "NVDA"]


@pytest.mark.asyncio
async def test_extended_batch_degrades_on_error(monkeypatch):
    items = {"NVDAUSDT.PERP": _item("NVDAUSDT.PERP", "NVDAUSDT", "binance_tradifi", "us_perp")}

    async def boom(_client, _stubs, **_kwargs):
        raise RuntimeError("upstream down")

    monkeypatch.setattr(main_module, "fetch_extended_quotes", boom)
    monkeypatch.setattr(main_module.app.state, "store", _store(items), raising=False)
    monkeypatch.setattr(main_module.app.state, "http", object(), raising=False)

    data = json.loads((await main_module.api_extended_batch(
        {"keys": ["NVDAUSDT.PERP"]},
    )).body)

    assert data["items"] == {}
    assert data["quality"] == "insufficient"
    assert "upstream down" in data["detail"]


@pytest.mark.asyncio
async def test_extended_batch_chunks_large_ticker_lists(monkeypatch):
    # 120 个不同 tradifi 合约：走 yahoo_for 映射，每个映射出不同的美股 ticker。
    items = {
        f"T{i:03d}USDT.PERP": _item(
            f"T{i:03d}USDT.PERP", f"T{i:03d}USDT", "binance_tradifi", "us_perp",
        )
        for i in range(120)
    }
    batches: list[list] = []
    options: list[dict] = []
    sentinel = (123456.0, {"SENTINEL": {"session": "post", "change_pct": 0.0,
                                       "price": 1.0, "regular_price": 1.0}})

    async def fake_extended(_client, stubs, **kwargs):
        batches.append(list(stubs))
        options.append(kwargs)
        return {}

    monkeypatch.setattr(stock_global, "_EXTENDED_CACHE", sentinel)
    monkeypatch.setattr(main_module, "fetch_extended_quotes", fake_extended)
    monkeypatch.setattr(main_module.app.state, "store", _store(items), raising=False)
    monkeypatch.setattr(main_module.app.state, "http", object(), raising=False)

    data = json.loads((await main_module.api_extended_batch(
        {"keys": list(items)},
    )).body)

    # 120 个 ticker 按 50/50/20 分三批，单批都不超过 50，全部 ticker 都送到。
    assert len(batches) == 3
    assert sorted(len(batch) for batch in batches) == [20, 50, 50]
    assert all(len(batch) <= 50 for batch in batches)
    assert len({stub.symbol for batch in batches for stub in batch}) == 120
    # 分批调用必须显式绕过全局缓存，且不得改写行情主循环共享的缓存。
    assert all(kwargs.get("use_cache") is False for kwargs in options)
    assert stock_global._EXTENDED_CACHE is sentinel
    assert data["items"] == {}
    assert data["quality"] == "insufficient"
