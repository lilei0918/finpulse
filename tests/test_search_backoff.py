"""Binance 目录（exchangeInfo）不可用时的行为。

背景：这台机器访问 `fapi.binance.com` 返回 **HTTP 451**（地区限制）。修前代码
只在响应正文含 `banned until` 时才设冷却，而 451 没有这句 → 每次调用都重打，
24 小时产生 15243 条 451、4081 次请求/2h（≈1.8s 一次），把真实错误全淹掉。

这里锁住三件事：
1. 451/403 → 长冷却，期间**不再发请求**
2. 429/418 → 短冷却
3. 同一原因只记一条日志（不刷屏）
"""
from __future__ import annotations

import asyncio

import pytest

from app import search


class _Resp:
    def __init__(self, status: int, text: str = "", payload: dict | None = None):
        self.status_code = status
        self.text = text
        self._payload = payload or {}

    def json(self) -> dict:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _Client:
    """记录调用次数的假 httpx 客户端。"""

    def __init__(self, resp: _Resp):
        self.resp = resp
        self.calls = 0

    async def get(self, *_a, **_kw) -> _Resp:
        self.calls += 1
        return self.resp


@pytest.fixture(autouse=True)
def _reset_state(monkeypatch):
    monkeypatch.setattr(search, "_binance_cache", (0.0, []))
    monkeypatch.setattr(search, "_binance_ban_until", 0.0)
    monkeypatch.setattr(search, "_binance_blocked_until", 0.0)
    monkeypatch.setattr(search, "_binance_blocked_reason", "")
    monkeypatch.setattr(search, "_binance_fail_until", 0.0)
    monkeypatch.setattr(search, "_binance_noted_at", {})
    yield


def test_451_sets_long_cooldown_and_stops_calling(monkeypatch):
    client = _Client(_Resp(451, "restricted location"))
    monkeypatch.setattr(search, "time", type("T", (), {"time": staticmethod(lambda: 1_000.0)}))

    with pytest.raises(search.BinanceUnavailable):
        asyncio.run(search.binance_universe(client))
    assert client.calls == 1

    # 冷却期内再调用：必须快速失败，且不再打接口
    with pytest.raises(search.BinanceUnavailable):
        asyncio.run(search.binance_universe(client))
    assert client.calls == 1, "451 冷却期内不得再次请求"

    state = search.binance_universe_state()
    assert state["blocked"] is True
    assert "451" in state["blocked_reason"]


def test_403_is_treated_as_block(monkeypatch):
    client = _Client(_Resp(403, "forbidden"))
    monkeypatch.setattr(search, "time", type("T", (), {"time": staticmethod(lambda: 2_000.0)}))
    with pytest.raises(search.BinanceUnavailable):
        asyncio.run(search.binance_universe(client))
    assert search.binance_universe_state()["blocked"] is True


def test_429_without_body_cools_down_short(monkeypatch):
    client = _Client(_Resp(429, ""))
    monkeypatch.setattr(search, "time", type("T", (), {"time": staticmethod(lambda: 3_000.0)}))
    with pytest.raises(search.BinanceUnavailable):
        asyncio.run(search.binance_universe(client))
    state = search.binance_universe_state()
    assert state["blocked"] is False, "429 不是区域限制，不应长冷却"
    assert state["cooling"] is True
    assert state["cooling_until"] == pytest.approx(3_000.0 + search.FAIL_COOLDOWN_S)


def test_429_respects_banned_until_body(monkeypatch):
    client = _Client(_Resp(429, '{"msg":"banned until 4000000000000"}'))
    monkeypatch.setattr(search, "time", type("T", (), {"time": staticmethod(lambda: 4_000.0)}))
    with pytest.raises(search.BinanceUnavailable):
        asyncio.run(search.binance_universe(client))
    assert search._binance_ban_until == pytest.approx(4_000_000_000.0)


def test_network_error_cools_down(monkeypatch):
    class _Boom:
        async def get(self, *_a, **_kw):
            raise OSError("connection reset")

    monkeypatch.setattr(search, "time", type("T", (), {"time": staticmethod(lambda: 5_000.0)}))
    with pytest.raises(search.BinanceUnavailable):
        asyncio.run(search.binance_universe(_Boom()))
    assert search.binance_universe_state()["cooling"] is True


def test_search_degrades_to_empty_instead_of_raising(monkeypatch):
    """/api/search 不能因为目录不可用就 500：腾讯通道仍要能返回结果。"""
    client = _Client(_Resp(451, "restricted"))
    monkeypatch.setattr(search, "time", type("T", (), {"time": staticmethod(lambda: 6_000.0)}))
    out = asyncio.run(search.search_binance(client, "BTC"))
    assert out == []


def test_note_is_deduplicated(monkeypatch, caplog):
    """同一原因在一个窗口内只记一条，避免日志刷屏。"""
    monkeypatch.setattr(search, "time", type("T", (), {"time": staticmethod(lambda: 7_000.0)}))
    with caplog.at_level("WARNING"):
        for _ in range(5):
            search._note("blocked-451", "同一原因")
    assert len([r for r in caplog.records if "同一原因" in r.message]) == 1


def test_state_is_pure_and_reports_cache(monkeypatch):
    state = search.binance_universe_state()
    assert state["blocked"] is False and state["cached"] is False
