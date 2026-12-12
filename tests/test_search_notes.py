"""`/api/search` 的降级说明。

背景：币安目录被 451 地区限制挡住时，`search_binance` 会降级返回 []，
接口却只回"没有结果"——用户以为"币安没有这个标的"，实际是目录不可用。

这里锁住三件事：
1. 币安不可用 + 腾讯有结果 → `notes` 说明原因，`items` 照常返回
2. 币安正常 → `notes` 为空（不制造噪音）
3. 两个源都抛异常 → 仍走 `errors`（致命），不被 notes 顶替
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app import main as main_module


def _store_stub():
    return SimpleNamespace(
        config=SimpleNamespace(items={}),
        is_watchlisted=lambda _key: False,
    )


def _tencent_hit():
    return [{
        "provider": "tencent", "symbol": "NVDA.US", "label": "NVDA",
        "name": "NVIDIA", "tag": "美股", "key": "NVDA.US",
    }]


@pytest.fixture(autouse=True)
def _patch_store(monkeypatch):
    monkeypatch.setattr(main_module.app.state, "store", _store_stub(), raising=False)
    # 接口会读 app.state.http 传给搜索函数；这里给个空壳，避免真建 httpx 客户端。
    monkeypatch.setattr(main_module.app.state, "http", SimpleNamespace(), raising=False)


@pytest.mark.asyncio
async def test_blocked_binance_is_explained_in_notes(monkeypatch):
    async def fake_binance(*_a, **_kw):
        return []          # 降级：不抛异常，返回空

    async def fake_tencent(*_a, **_kww):
        return _tencent_hit()

    monkeypatch.setattr(main_module, "search_binance", fake_binance)
    monkeypatch.setattr(main_module, "search_tencent", fake_tencent)
    monkeypatch.setattr(main_module, "binance_universe_state", lambda: {
        "blocked": True, "blocked_reason": "HTTP 451 区域限制",
        "cooling": False,
    })

    data = json.loads((await main_module.api_search("NVDA")).body)
    assert len(data["items"]) == 1, "腾讯结果必须照常返回"
    assert data["notes"] and "币安目录暂不可用" in data["notes"][0]
    assert "451" in data["notes"][0]
    assert data["errors"] == [], "降级不是致命错误"


@pytest.mark.asyncio
async def test_cooling_binance_is_explained(monkeypatch):
    async def fake_binance(*_a, **_kw):
        return []

    async def fake_tencent(*_a, **_kw):
        return []

    monkeypatch.setattr(main_module, "search_binance", fake_binance)
    monkeypatch.setattr(main_module, "search_tencent", fake_tencent)
    monkeypatch.setattr(main_module, "binance_universe_state", lambda: {
        "blocked": False, "cooling": True, "blocked_reason": "",
    })

    data = json.loads((await main_module.api_search("ZZZ")).body)
    assert data["items"] == []
    assert data["notes"] and "限频" in data["notes"][0]


@pytest.mark.asyncio
async def test_healthy_sources_produce_no_notes(monkeypatch):
    async def fake_binance(*_a, **_kw):
        return [{
            "provider": "binance_futures", "symbol": "BTCUSDT",
            "label": "BTC", "name": "比特币", "tag": "加密",
        }]

    async def fake_tencent(*_a, **_kw):
        return []

    monkeypatch.setattr(main_module, "search_binance", fake_binance)
    monkeypatch.setattr(main_module, "search_tencent", fake_tencent)
    monkeypatch.setattr(main_module, "binance_universe_state", lambda: {
        "blocked": False, "cooling": False, "blocked_reason": "",
    })

    data = json.loads((await main_module.api_search("BTC")).body)
    assert data["notes"] == []
    assert data["errors"] == []


@pytest.mark.asyncio
async def test_hard_failure_still_uses_errors(monkeypatch):
    async def boom(*_a, **_kw):
        raise RuntimeError("down")

    monkeypatch.setattr(main_module, "search_binance", boom)
    monkeypatch.setattr(main_module, "search_tencent", boom)
    monkeypatch.setattr(main_module, "binance_universe_state", lambda: {
        "blocked": False, "cooling": False, "blocked_reason": "",
    })

    data = json.loads((await main_module.api_search("BTC")).body)
    assert len(data["errors"]) == 2
    assert data["items"] == []


@pytest.mark.asyncio
async def test_empty_query_shape_is_stable(monkeypatch):
    data = json.loads((await main_module.api_search("   ")).body)
    assert data == {"q": "", "items": [], "errors": [], "notes": []}
