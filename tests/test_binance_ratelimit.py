"""币安 REST 全局限频器的单元测试。"""
from __future__ import annotations

import asyncio
import time

import pytest

from app.binance_ratelimit import BinanceRateLimit


def test_normal_response_is_not_limited():
    limiter = BinanceRateLimit()
    assert limiter.observe_response(200, {"X-MBX-USED-WEIGHT": "12"}, "") is False
    assert limiter.is_banned() is False
    assert limiter.state.weight_used == 12
    assert limiter.state.last_status == 200


def test_418_sets_ban_from_body():
    limiter = BinanceRateLimit()
    ban_ms = 4_000_000_000_000
    limited = limiter.observe_response(418, {}, f"IP banned until {ban_ms}")
    assert limited is True
    assert limiter.is_banned() is True
    assert limiter.state.ban_until_ms == ban_ms
    assert limiter.state.limited == 1


def test_429_is_treated_as_limit():
    limiter = BinanceRateLimit()
    assert limiter.observe_response(429, {}, "") is True
    assert limiter.is_banned() is True


def test_retry_after_header_extends_ban():
    limiter = BinanceRateLimit()
    limited = limiter.observe_response(429, {"Retry-After": "120"}, "")
    assert limited is True
    assert limiter.ban_remaining_s() > 100


def test_ban_without_timestamp_cools_down_conservatively():
    limiter = BinanceRateLimit()
    limiter.observe_response(429, {}, "")
    remaining = limiter.ban_remaining_s()
    assert 50 <= remaining <= 61


def test_weight_header_is_consumed():
    limiter = BinanceRateLimit()
    limiter.observe_response(200, {"X-MBX-USED-WEIGHT-1M": "345"}, "")
    assert limiter.state.weight_used == 345


def test_clear_ban_wakes_waiters():
    limiter = BinanceRateLimit()
    limiter.observe_response(418, {}, "IP banned until 4000000000000")

    async def scenario():
        waiter = asyncio.create_task(limiter.wait_unavailable(max_wait_s=5))
        await asyncio.sleep(0)
        limiter.clear_ban()
        await asyncio.wait_for(waiter, timeout=2)
        return True

    assert asyncio.run(scenario()) is True
    assert limiter.is_banned() is False


def test_wait_unavailable_returns_false_when_ban_lingers():
    limiter = BinanceRateLimit()
    limiter.observe_response(418, {}, "IP banned until 4000000000000")

    async def scenario():
        return await limiter.wait_unavailable(max_wait_s=0.05)

    assert asyncio.run(scenario()) is False


def test_wait_unavailable_returns_true_when_not_banned():
    limiter = BinanceRateLimit()

    async def scenario():
        return await limiter.wait_unavailable(max_wait_s=0.1)

    assert asyncio.run(scenario()) is True


def test_snapshot_exposes_state():
    limiter = BinanceRateLimit()
    limiter.observe_response(200, {"X-MBX-USED-WEIGHT": "9"}, "")
    snap = limiter.snapshot()
    assert snap["banned"] is False
    assert snap["weight_used"] == 9
    assert snap["weight_limit"] == limiter.state.weight_limit
    assert snap["requests"] == 0


def test_acquire_counts_requests():
    limiter = BinanceRateLimit()

    async def scenario():
        for _ in range(3):
            await limiter.acquire()

    asyncio.run(scenario())
    assert limiter.state.requests == 3


def test_concurrency_is_bounded():
    limiter = BinanceRateLimit(concurrency=2)
    peak = 0
    active = 0

    async def worker():
        nonlocal peak, active
        async with limiter._sem:
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1

    async def scenario():
        await asyncio.gather(*(worker() for _ in range(6)))

    asyncio.run(scenario())
    assert peak <= 2


@pytest.mark.asyncio
async def test_unban_watch_clears_expired_ban():
    limiter = BinanceRateLimit()
    # 立刻到期的封禁：unban_watch 应在下一轮巡检时清掉。
    limiter.state.ban_until_ms = int(limiter._clock() * 1000) - 1
    task = asyncio.create_task(limiter.unban_watch(interval_s=0.05))
    await asyncio.sleep(0.2)
    task.cancel()
    assert limiter.is_banned() is False


@pytest.mark.asyncio
async def test_acquire_aborts_when_ban_exceeds_wait_budget():
    from app.binance_ratelimit import BinanceRateLimitError

    limiter = BinanceRateLimit()
    limiter.observe_response(418, {}, "IP banned until 4000000000000")
    with pytest.raises(BinanceRateLimitError):
        await limiter.acquire(max_wait_s=0.01)
    assert limiter.state.requests == 0


@pytest.mark.asyncio
async def test_weight_budget_is_reserved_before_requests():
    limiter = BinanceRateLimit(weight_limit=10)
    # 10 * 0.9 = 9；预留 9 后下一次必须等待/失败，不能超额。
    await limiter.reserve(9, max_wait_s=0.1)
    assert limiter.state.weight_reserved == 9
    with pytest.raises(Exception):
        await limiter.reserve(2, max_wait_s=0.01)
    limiter.release(9)
    await limiter.reserve(2, max_wait_s=0.01)
    assert limiter.state.weight_reserved == 2


def test_http_451_is_region_block_not_weight_ban():
    limiter = BinanceRateLimit()
    triggered = limiter.observe_response(451, {}, "restricted location")
    assert triggered is False
    assert limiter.state.ban_until_ms == 0
    assert limiter.is_banned() is False
    assert limiter.state.limited == 1


def test_response_weight_header_raises_used_weight():
    limiter = BinanceRateLimit(weight_limit=1200)
    limiter.observe_response(200, {"X-MBX-USED-WEIGHT-1M": "950"}, "")
    assert limiter.state.weight_used == 950
    # 响应头反馈后，剩余预算不足以再预留 200（90% 上限为 1080）。
    with pytest.raises(Exception):
        asyncio.run(limiter.reserve(200, max_wait_s=0.01))


def test_kline_request_weight_matches_binance_tiers():
    from app.binance_ratelimit import kline_request_weight
    assert kline_request_weight(1) == 1
    assert kline_request_weight(100) == 1
    assert kline_request_weight(101) == 2
    assert kline_request_weight(500) == 2
    assert kline_request_weight(501) == 5
    assert kline_request_weight(1000) == 5
    assert kline_request_weight(1001) == 10
    assert kline_request_weight(1500) == 10


@pytest.mark.asyncio
async def test_long_ban_fails_fast_instead_of_blocking_startup():
    limiter = BinanceRateLimit()
    limiter.state.ban_until_ms = int(time.time() * 1000) + 3_600_000
    started = time.monotonic()
    assert await limiter.wait_unavailable(max_wait_s=1.0) is False
    with pytest.raises(Exception):
        await limiter.reserve(1, max_wait_s=1.0)
    assert time.monotonic() - started < 0.5
