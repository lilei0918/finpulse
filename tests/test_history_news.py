"""个股历史资讯：RSS 解析、严格倒序、去重与分片参数。"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from email.utils import format_datetime

import pytest

from app.news.history import (
    HistoryItem, HistoryNewsStore, history_symbol, parse_rss, query_terms,
)


def _rss(items: list[tuple[str, str, str, str]]) -> str:
    chunks = []
    for title, source, published, link in items:
        chunks.append(
            "<item>"
            f"<title>{title}</title><link>{link}</link>"
            f"<guid>{link}</guid><pubDate>{published}</pubDate>"
            f"<description>{title} summary</description><source>{source}</source>"
            "</item>"
        )
    return f'<?xml version="1.0"?><rss version="2.0"><channel>{"".join(chunks)}</channel></rss>'


def _date(year=2026, month=12, day=1, hour=10):
    return format_datetime(datetime(year, month, day, hour, tzinfo=timezone.utc))


def test_parse_rss_keeps_pubdate_strict_order_data():
    text = _rss([
        ("NVIDIA old", "Reuters", _date(day=1), "https://a/1"),
        ("NVIDIA new", "Bloomberg", _date(day=3), "https://a/2"),
    ])
    items = parse_rss(text, "NVDA", "en", "en", ("nvidia", "nvda"))
    assert [item.title for item in items] == ["NVIDIA old", "NVIDIA new"]
    assert items[0].published_at < items[1].published_at
    assert items[1].published_at == int(datetime(2026, 12, 3, 10, tzinfo=timezone.utc).timestamp())


def test_parse_rss_filters_unrelated_and_uses_aliases():
    text = _rss([
        ("Tesla rally", "Reuters", _date(day=2), "https://a/1"),
        ("NVIDIA jumps", "CNBC", _date(day=2), "https://a/2"),
    ])
    items = parse_rss(text, "NVDA", "en", "en", ("nvidia", "nvda"))
    assert [item.title for item in items] == ["NVIDIA jumps"]


def test_query_terms_language_and_aliases():
    en = query_terms("NVDA", "en", ("英伟达", "nvidia"))
    zh = query_terms("NVDA", "zh", ("英伟达", "nvidia"))
    assert en == ["NVDA", "nvidia"]
    assert zh == ["英伟达", "NVDA"]


def test_store_strict_desc_dedupe_and_similar_filter(tmp_path):
    store = HistoryNewsStore(tmp_path / "news.db")
    try:
        base = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())
        items = [
            HistoryItem("a", "NVDA", "A", "", "https://a", "S", "en", "en", base + 10, "direct", "d1", "e1"),
            HistoryItem("b", "NVDA", "B", "", "https://b", "S", "en", "en", base + 30, "direct", "d2", "e2"),
            HistoryItem("c", "NVDA", "C", "", "https://c", "S2", "zh", "zh", base + 20, "direct", "d3", "e3"),
            # 同一媒体 + 同一标题：去重。
            HistoryItem("d", "NVDA", "B", "", "https://d", "S", "en", "en", base + 40, "direct", "d2", "e2"),
            # 另一媒体的相似标题：保留，但 hide_similar 时折叠。
            HistoryItem("e", "NVDA", "B", "", "https://e", "S2", "en", "en", base + 50, "direct", "d4", "e2"),
        ]
        added = store.upsert(items)
        assert added == 4
        result = store.query("NVDA", days=30, limit=10)
        assert result["total"] == 4
        assert [item["id"] for item in result["items"]] == ["e", "b", "c", "a"]
        assert result["en_count"] == 3 and result["zh_count"] == 1
        hidden = store.query("NVDA", days=30, limit=10, hide_similar=True)
        assert [item["id"] for item in hidden["items"]] == ["e", "c", "a"]
    finally:
        store.close()


@pytest.mark.asyncio
async def test_window_shards_when_over_threshold(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.news.history import HistoryNewsService
    from types import SimpleNamespace

    store = HistoryNewsStore(tmp_path / "news.db")
    service = HistoryNewsService(store, None)  # type: ignore[arg-type]
    calls: list[tuple[str, str]] = []

    async def fake_fetch(ticker, lang, query, after, before, display_name="", market=""):
        calls.append((after, before))
        base = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())
        # 高于 90 条，触发二分。
        rows = [
            HistoryItem(f"{after}-{i}", ticker, f"NVIDIA {i}", "", f"https://x/{after}/{i}",
                        "S", lang, lang, base + i, "direct", f"d{after}{i}", f"e{i}")
            for i in range(95)
        ]
        return rows, 95

    monkeypatch.setattr(service, "_fetch", fake_fetch)
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    end = datetime(2026, 12, 8, tzinfo=timezone.utc)
    try:
        items = await service._sync_window("NVDA", "en", start, end, False)
        assert len(calls) > 1
        assert len(items) >= 95
        windows = store.conn.execute(
            "SELECT COUNT(*) FROM stock_news_windows WHERE symbol='NVDA' AND region='en'"
        ).fetchone()[0]
        assert windows >= 2
    finally:
        store.close()


def test_source_allowlist_rejects_other_media():
    text = _rss([
        ("NVIDIA Reuters", "Reuters", _date(day=1), "https://r/1"),
        ("NVIDIA unknown", "Some Blog", _date(day=1), "https://x/1"),
        ("NVIDIA Chinese", "财联社", _date(day=1), "https://c/1"),
    ])
    items = parse_rss(text, "NVDA", "en", "en", ("nvidia", "nvda"))
    assert [item.source for item in items] == ["Reuters", "财联社"]
    from app.news.history import canonical_source
    assert canonical_source("雪球") is None


def test_query_terms_support_a_share_display_name():
    cn = query_terms("600519", "zh", (), "贵州茅台", "cn")
    hk = query_terms("00700", "zh", (), "腾讯控股", "hk")
    assert cn[0] == "贵州茅台" and "600519" in cn
    assert hk[0] == "腾讯控股" and "00700" in hk


def test_history_symbol_handles_a_share_and_hk():
    assert history_symbol("600519") == "600519"
    assert history_symbol("00700") == "00700"
    assert history_symbol("NVDAUSDT.PERP") == "NVDA"
    assert history_symbol("NVDA.US") == "NVDA"
