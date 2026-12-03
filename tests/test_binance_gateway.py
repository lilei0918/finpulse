"""统一 Binance REST 网关：去重、scope 隔离与封禁守卫。"""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from app.binance_gateway import BinanceRequestGateway, scope_for_url
from app.binance_ratelimit import BinanceRateLimitError


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def get(self, url, *, params=None, timeout=None):
        self.calls.append(url)
        await asyncio.sleep(0.01)
        return httpx.Response(200, json={"ok": True}, request=httpx.Request("GET", url))


def test_scope_routing_separates_spot_futures_and_data():
    assert scope_for_url("https://fapi.binance.com/fapi/v1/klines") == "futures"
    assert scope_for_url("https://data-api.binance.vision/api/v3/klines") == "spot"
    assert scope_for_url("https://fapi.binance.com/futures/data/openInterestHist") == "futures_data"
    assert scope_for_url("https://data.binance.vision/data/futures/um/x.zip") == "archive"


@pytest.mark.asyncio
async def test_identical_concurrent_gets_are_deduped():
    client = FakeClient()
    gateway = BinanceRequestGateway(client)
    results = await asyncio.gather(
        gateway.get("https://fapi.binance.com/fapi/v1/exchangeInfo"),
        gateway.get("https://fapi.binance.com/fapi/v1/exchangeInfo"),
        gateway.get("https://fapi.binance.com/fapi/v1/exchangeInfo"),
    )
    assert len(client.calls) == 1
    assert gateway.deduped == 2
    assert all(r.json() == {"ok": True} for r in results)


@pytest.mark.asyncio
async def test_gateway_refuses_requests_while_banned():
    client = FakeClient()
    gateway = BinanceRequestGateway(client)
    limiter = gateway.limiter("futures")
    limiter.state.ban_until_ms = int(time.time() * 1000) + 60_000
    with pytest.raises(BinanceRateLimitError):
        await gateway.get("https://fapi.binance.com/fapi/v1/klines", max_wait_s=0.01)
    assert client.calls == []


@pytest.mark.asyncio
async def test_priority_queue_runs_high_priority_first():
    started: list[str] = []
    release = asyncio.Event()

    class SlowClient:
        async def get(self, url, *, params=None, timeout=None):
            started.append(url.rsplit("/", 1)[-1])
            if url.endswith("/block"):
                await release.wait()
            return httpx.Response(200, json={}, request=httpx.Request("GET", url))

    gateway = BinanceRequestGateway(SlowClient(), concurrency=1)
    block = asyncio.create_task(gateway.get("https://fapi.binance.com/block"))
    await asyncio.sleep(0.02)
    low = asyncio.create_task(
        gateway.get("https://fapi.binance.com/low", priority=5))
    high = asyncio.create_task(
        gateway.get("https://fapi.binance.com/high", priority=0))
    await asyncio.sleep(0.02)
    release.set()
    await asyncio.gather(block, low, high)
    assert started == ["block", "high", "low"]


@pytest.mark.asyncio
async def test_queue_capacity_rejects_instead_of_growing_unbounded():
    gateway = BinanceRequestGateway(FakeClient(), concurrency=1)
    gateway.max_queue = 1
    # 不启动 worker，手工占满待处理队列，模拟下游持续拥塞。
    gateway._queues["futures"] = asyncio.PriorityQueue()
    gateway._workers["futures"] = []
    dummy = asyncio.get_running_loop().create_future()
    dummy.cancel()
    gateway._queues["futures"].put_nowait(
        (0, 0, dummy, "x", None, None, 1, 30.0))
    with pytest.raises(BinanceRateLimitError):
        await gateway.get("https://fapi.binance.com/second")


@pytest.mark.asyncio
async def test_ban_propagates_across_scopes_and_persists(tmp_path):
    ban_ms = int(time.time() * 1000) + 60_000

    class BannedClient:
        async def get(self, url, *, params=None, timeout=None):
            return httpx.Response(
                418, text=f"banned until {ban_ms}",
                request=httpx.Request("GET", url))

    state = tmp_path / "binance_ban.json"
    gateway = BinanceRequestGateway(BannedClient(), ban_state_path=state)
    with pytest.raises(BinanceRateLimitError):
        await gateway.get("https://fapi.binance.com/fapi/v1/klines")
    # IP 级封禁必须同步到 spot/archive，不能只封 futures。
    assert gateway.limiter("futures").is_banned()
    assert gateway.limiter("spot").is_banned()
    assert gateway.limiter("archive").is_banned()
    assert state.exists()

    # 重启后从磁盘恢复封禁，避免立刻再次请求币安。
    restored = BinanceRequestGateway(FakeClient(), ban_state_path=state)
    assert restored.limiter("futures").is_banned()
    assert restored.limiter("spot").is_banned()
    await gateway.close()
    await restored.close()
