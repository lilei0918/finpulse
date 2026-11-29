"""实时资讯首拉完成后补发快照，避免早连窗口只看到空历史。"""
from __future__ import annotations

import asyncio
import time

import pytest

from app.live_news import EqnNews, OneMsNews


class FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class OneMsHttp:
    item = {
        "id": "101",
        "ts": 1_800_000_000_000,
        "title": "Nvidia shares rise",
        "summary": "NVDA",
        "source": {"id": "test", "name": "Test", "type": "rss"},
    }

    async def get(self, *args, **kwargs):
        return FakeResponse({"data": [self.item]})


class EqnHttp:
    async def get(self, *args, **kwargs):
        return FakeResponse({"items": [{
            "no": 7,
            "time": "2026-11-29T00:00:00Z",
            "zh": "英伟达发布新品",
            "summary": "NVDA",
            "url": "https://example.test/7",
            "source": "EquationNews",
            "coins": ["NVDA"],
        }]})


async def _idle(self):
    await asyncio.sleep(3600)


@pytest.mark.asyncio
async def test_one_ms_start_resends_snapshot_after_preload(monkeypatch):
    monkeypatch.setattr(OneMsNews, "_run", _idle)
    messages: list[dict] = []

    async def broadcast(payload):
        messages.append(payload)

    news = OneMsNews(OneMsHttp(), broadcast)
    news.key = "test-key"
    await news.start()
    try:
        assert [m["type"] for m in messages] == ["news_1ms_snapshot"]
        assert len(messages[0]["data"]) == 1
        assert messages[0]["data"][0]["id"] == "101"

        # 首拉历史不会随快照重复逐条广播；后续同 id 也被去重。
        news._add(dict(OneMsHttp.item))
        await asyncio.sleep(0.02)
        assert len(messages) == 1

        # 新消息只广播一次，不再重发历史。
        fresh = dict(OneMsHttp.item, id="102", ts=int(time.time() * 1000),
                     title="Nvidia extends gains")
        news._add(fresh)
        await asyncio.sleep(0.02)
        assert [m["type"] for m in messages] == ["news_1ms_snapshot", "news_1ms"]
        assert messages[1]["data"]["id"] == "102"
    finally:
        await news.stop()


@pytest.mark.asyncio
async def test_eqn_start_resends_snapshot_after_preload(monkeypatch):
    monkeypatch.setattr(EqnNews, "_run", _idle)
    monkeypatch.setattr(EqnNews, "_poll", _idle)
    messages: list[dict] = []

    async def broadcast(payload):
        messages.append(payload)

    news = EqnNews(EqnHttp(), broadcast)
    await news.start()
    try:
        assert [m["type"] for m in messages] == ["news_eqn_snapshot"]
        assert len(messages[0]["data"]) == 1
        assert messages[0]["data"][0]["id"] == "eqn:7"
    finally:
        await news.stop()
