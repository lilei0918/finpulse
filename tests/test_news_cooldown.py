"""资讯源限流冷却：429/403/503 后必须停手，而不是每轮重试。

实测：coindesk RSS 每轮都返回 429，采集器每轮都再请求一次，10 分钟 6 次告警。
继续打只会延长对方封禁，也把日志刷满。
"""
from __future__ import annotations

import time

import httpx
import pytest

from app.news.feeds import (DEFAULT_COOLDOWN_S, Feed, Fetcher,
                            _retry_after_seconds)


def _response(status: int, headers: dict | None = None) -> httpx.Response:
    request = httpx.Request("GET", "https://example.invalid/feed.xml")
    return httpx.Response(status, headers=headers or {}, request=request,
                          content=b"<rss/>")


def test_retry_after_seconds_and_date():
    assert _retry_after_seconds(_response(429, {"Retry-After": "120"})) == 120.0
    # HTTP 日期形式也要能解析；过期的日期应归零
    assert _retry_after_seconds(_response(429, {"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"})) == 0.0
    assert _retry_after_seconds(_response(429, {})) is None


@pytest.mark.asyncio
async def test_429_enters_cooldown_and_second_call_is_skipped(monkeypatch):
    feed = Feed(id="coindesk", name="CoinDesk", category="crypto", lang="en",
                url="https://example.invalid/rss", kind="rss")
    fetcher = Fetcher()
    calls = {"n": 0}

    async def boom(url, **_kwargs):
        calls["n"] += 1
        return _response(429, {"Retry-After": "60"})

    class Client:
        get = staticmethod(boom)

    fetcher._client = Client()  # type: ignore[assignment]

    first = await fetcher.fetch_one(feed)
    assert first == []
    remaining = fetcher.cooling_down(feed.id)
    # Retry-After: 60 + ±20% 抖动。上下留 1 秒余量：
    # 断言与写入之间会走掉几毫秒，卡死 48.0 会偶发失败（实测出现过 47.99）。
    assert 47.0 <= remaining <= 73.0, remaining
    assert calls["n"] == 1

    # 冷却期内再抓：不发请求
    second = await fetcher.fetch_one(feed)
    assert second == []
    assert calls["n"] == 1, "冷却期不允许再次请求"

    # 冷却到期后恢复
    fetcher._cooldown[feed.id] = time.monotonic() - 1
    assert fetcher.cooling_down(feed.id) == 0.0
    assert "coindesk" not in fetcher.cooldowns()


@pytest.mark.asyncio
async def test_429_without_retry_after_uses_default_cooldown():
    feed = Feed(id="nohdr", name="NoHeader", category="crypto", lang="en",
                url="https://example.invalid/rss", kind="rss")
    fetcher = Fetcher()

    async def limited(url, **_kwargs):
        return _response(429)

    class Client:
        get = staticmethod(limited)

    fetcher._client = Client()  # type: ignore[assignment]
    assert await fetcher.fetch_one(feed) == []
    remaining = fetcher.cooling_down(feed.id)
    assert (DEFAULT_COOLDOWN_S * 0.8 - 1.0 <= remaining
            <= DEFAULT_COOLDOWN_S * 1.2 + 1.0), remaining


@pytest.mark.asyncio
async def test_non_rate_limit_error_does_not_cool_down():
    feed = Feed(id="broken", name="Broken", category="crypto", lang="en",
                url="https://example.invalid/rss", kind="rss")
    fetcher = Fetcher()

    async def not_found(url, **_kwargs):
        return _response(404)

    class Client:
        get = staticmethod(not_found)

    fetcher._client = Client()  # type: ignore[assignment]
    assert await fetcher.fetch_one(feed) == []
    assert fetcher.cooling_down(feed.id) == 0.0
