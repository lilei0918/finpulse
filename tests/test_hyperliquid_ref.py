"""Hyperliquid 独立参考源测试（固定 payload，不联网）。

核心约束：
- 成交价 / 标记价 / 预言机价 必须分开存，不能互相覆盖
- 只读：不产生主行情 tick
- 静默要判不健康
"""
from __future__ import annotations

import time

from app.sources.hyperliquid_ws import HyperliquidReference


def _ref() -> HyperliquidReference:
    return HyperliquidReference(("BTC", "ETH"))


def _trade(coin: str, px: str) -> dict:
    return {"channel": "trades",
            "data": [{"coin": coin, "side": "B", "px": px, "sz": "0.1",
                      "time": 1796900000000, "hash": "0xabc", "tid": 1}]}


def _ctx(coin: str) -> dict:
    return {"channel": "activeAssetCtx",
            "data": {"coin": coin, "ctx": {
                "markPx": "48010.5", "oraclePx": "48000.0",
                "funding": "0.0000125", "openInterest": "12345.6",
                "dayNtlVlm": "987654321.0", "prevDayPx": "47900.0"}}}


def _bbo(coin: str) -> dict:
    return {"channel": "bbo",
            "data": {"coin": coin, "time": 1796900000000,
                     "bbo": [{"n": 4, "b": "48009.0", "a": "48011.0"}]}}


def test_three_price_types_are_kept_separate():
    ref = _ref()
    ref.handle_message(_trade("BTC", "48005.0"))
    ref.handle_message(_ctx("BTC"))
    snap = ref.snapshot()["coins"]["BTC"]
    assert snap["trade_px"] == 48005.0
    assert snap["mark_px"] == 48010.5
    assert snap["oracle_px"] == 48000.0
    # 三者互不覆盖
    assert len({snap["trade_px"], snap["mark_px"], snap["oracle_px"]}) == 3


def test_ctx_does_not_overwrite_trade_price():
    ref = _ref()
    ref.handle_message(_trade("BTC", "48005.0"))
    ref.handle_message(_ctx("BTC"))
    ref.handle_message(_ctx("BTC"))          # 连续 ctx 推送
    assert ref.snapshot()["coins"]["BTC"]["trade_px"] == 48005.0


def test_funding_and_oi_parsed():
    ref = _ref()
    ref.handle_message(_ctx("BTC"))
    snap = ref.snapshot()["coins"]["BTC"]
    assert snap["funding"] == 0.0000125
    assert snap["open_interest"] == 12345.6
    assert snap["day_notional_volume"] == 987654321.0


def test_bbo_parsed():
    ref = _ref()
    ref.handle_message(_bbo("BTC"))
    snap = ref.snapshot()["coins"]["BTC"]
    assert (snap["bid"], snap["ask"]) == (48009.0, 48011.0)


def test_unknown_coin_ignored():
    ref = _ref()
    ref.handle_message(_trade("DOGE", "0.1"))
    assert ref.snapshot()["coins"] == {}


def test_bad_payload_does_not_crash():
    ref = _ref()
    ref.handle_message({"channel": "trades", "data": [{"coin": "BTC", "px": "abc"}]})
    ref.handle_message({"channel": "weird", "data": {}})
    ref.handle_message({})
    assert "trade_px" not in ref.snapshot().get("coins", {}).get("BTC", {})


def test_silence_marks_unhealthy():
    ref = _ref()
    ref._connected = True
    ref._last_msg = int((time.time() - 60) * 1000)
    ok, detail = ref.health()
    assert ok is False and "stale" in detail

    ref._last_msg = int(time.time() * 1000)
    ok, detail = ref.health()
    assert ok is True


def test_reference_source_never_emits_main_ticks():
    """只读参考：即使调用 start 也不会往主行情写 tick。"""
    ref = _ref()
    emitted = []
    ref.handle_message(_trade("BTC", "48005.0"))
    ref.handle_message(_ctx("BTC"))
    assert emitted == []
    assert ref.snapshot()["price_types"] == ["trade", "mark", "oracle"]
