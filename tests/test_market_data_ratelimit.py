"""V2 行情必须与 V1 共享币安封禁状态。

否则 V1 已经知道「被 418 封到某个时刻」，V2 的 K 线/OI/资金费率同步仍会每
几分钟继续发请求 —— Binance 会因此延长封禁。
"""
from __future__ import annotations

import asyncio

import pytest

from app.market_data.ccxt_adapter import CcxtAdapter, RateLimited


class FakeLimiter:
    def __init__(self, banned: bool) -> None:
        self.banned = banned
        self.observed: list[tuple[int, str]] = []

    def is_banned(self) -> bool:
        return self.banned

    def ban_remaining_s(self) -> float:
        return 120.0

    def observe_response(self, status, headers=None, text="") -> bool:
        self.observed.append((status, text))
        return True


@pytest.mark.asyncio
async def test_banned_window_skips_request_without_touching_exchange():
    limiter = FakeLimiter(True)
    adapter = CcxtAdapter(limiter=limiter)
    with pytest.raises(RateLimited):
        await adapter._call("binance", "fapiPublicGetKlines", {"symbol": "BTCUSDT"})
    assert adapter._requests == 0, "封禁期不允许发出真实请求"
    assert adapter._errors == 1


@pytest.mark.asyncio
async def test_rate_limit_error_feeds_shared_limiter():
    limiter = FakeLimiter(False)
    adapter = CcxtAdapter(limiter=limiter)

    class FakeExchange:
        def banned_call(self, *_args, **_kwargs):
            raise RuntimeError("binance 418 banned until 1796790000000")

    adapter._exchanges["binance"] = FakeExchange()
    with pytest.raises(RuntimeError):
        await adapter._call("binance", "banned_call")
    assert limiter.observed, "撞上限频后必须回喂共享限频器"
    assert limiter.observed[0][0] == 418


@pytest.mark.asyncio
async def test_no_limiter_keeps_working():
    adapter = CcxtAdapter()
    adapter._exchanges["binance"] = object()
    with pytest.raises(AttributeError):
        await adapter._call("binance", "not_a_method")
    assert adapter._errors == 1
