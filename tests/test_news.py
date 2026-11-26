from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import app.news.store as news_store_module
from app.news.feeds import NewsItem, _parse_date
from app.news.store import NewsStore
from app.news.symbols import match, normalize_symbol

import pytest


@pytest.fixture(autouse=True)
def _isolate_legacy_caches(monkeypatch):
    """测试不读取本机真实 newsboard 缓存。"""
    monkeypatch.setattr(news_store_module, "LEGACY_CACHES", ())


def _item(nid: str, title: str, summary: str = "", ts: int | None = None) -> NewsItem:
    return NewsItem(
        id=nid, title=title, summary=summary, url="https://example.com/" + nid,
        source="Test", source_id="test", category="markets", lang="en",
        published_at=ts or int(time.time()),
    )


def test_symbol_match_precision():
    assert match("Nvidia shares surge; NVDA hits record high") == ["NVDA"]
    assert match("英伟达盘后大涨，AI 芯片需求强劲") == ["NVDA"]
    assert match("Apple supplier Foxconn reports strong sales") == ["AAPL"]
    assert match("Goldman Sachs warns on inflation") == ["GS"]
    # 普通英文单词 visa 不应命中小写 v
    assert "V" not in match("Twenty students win a visa battle in Ireland")
    # 短代码需要大写完整单词
    assert match("The robot lost an arm during the test") == []


def test_normalize_symbol():
    assert normalize_symbol("US.NVDA") == "NVDA"
    assert normalize_symbol("NVDA.US") == "NVDA"
    assert normalize_symbol("NVDAUSDT.PERP") == "NVDA"
    assert normalize_symbol("NVDA") == "NVDA"
    assert normalize_symbol("BTCUSDT") is None


def test_parse_rss_date_with_numeric_offset():
    expected = int(datetime(2026, 11, 25, 23, 23, 7, tzinfo=timezone.utc).timestamp())
    assert _parse_date("Wed, 25 Nov 2026 18:23:07 -0500") == expected
    assert _parse_date("Wed, 25 Nov 2026 23:54:41 GMT") == int(
        datetime(2026, 11, 25, 23, 54, 41, tzinfo=timezone.utc).timestamp()
    )
    assert _parse_date("2026-11-25T23:54:41Z") == int(
        datetime(2026, 11, 25, 23, 54, 41, tzinfo=timezone.utc).timestamp()
    )


def test_store_dedup_and_query(tmp_path: Path):
    store = NewsStore(db_path=tmp_path / "news.db", archive_dir=tmp_path / "archive")
    now = int(time.time())
    items = [
        _item("a", "Nvidia earnings beat estimates", "NVDA shares rise", now),
        _item("a", "Nvidia earnings beat estimates", "NVDA shares rise", now),  # 重复 id
        _item("b", "Apple launches new product", "AAPL stock reacts", now - 30 * 86400),
        _item("c", "Nvidia downgraded by analyst", "NVDA falls", now - 405 * 86400),
    ]
    added = store.add_items(items)
    assert added == 2  # 同一批内重复 id 只算一次（c 超过保留期被丢弃）

    result = store.query("NVDA", days=200, limit=10)
    assert result["total"] == 1
    assert result["items"][0]["id"] == "a"
    assert result["first_published_at"] > 0

    result_old = store.query("NVDA", days=400, limit=10)
    assert result_old["total"] == 1  # c 已超过 400 天保留期

    cov = store.coverage()
    assert cov["total"] == 2
    assert cov["symbols"] == 2
    store.close()


def test_query_prefers_title_matches(tmp_path: Path):
    store = NewsStore(db_path=tmp_path / "news.db", archive_dir=tmp_path / "archive")
    now = int(time.time())
    store.add_items([
        _item("old-title", "Nvidia beats earnings estimates", "", now - 3600),
        _item("new-summary", "AI stocks rally broadly", "Nvidia leads the gains", now),
    ])
    result = store.query("NVDA", days=200, limit=10)
    assert result["total"] == 2
    assert result["items"][0]["id"] == "old-title"
    assert result["items"][0]["in_title"] == 1
    assert result["items"][1]["in_title"] == 0
    store.close()


def test_import_archive(tmp_path: Path):
    archive = tmp_path / "archive"
    archive.mkdir()
    day = archive / "2026-11-25.jsonl"
    rec = {
        "v": 1, "kind": "board", "origin": "board", "seen_at": "2026-11-25T00:00:00Z",
        "os": "linux",
        "data": {
            "id": "cls:1", "title": "英伟达股价创新高", "summary": "英伟达财报超预期",
            "url": "https://example.com/1", "source": "财联社电报", "source_id": "cls",
            "category": "cn", "lang": "zh", "ts": int(time.time()),
            "tier": "important", "tickers": [], "stocks": [], "raw": {},
        },
    }
    day.write_text(json.dumps(rec, ensure_ascii=False) + "\n", encoding="utf-8")
    store = NewsStore(db_path=tmp_path / "news.db", archive_dir=archive)
    stats = store.import_archive()
    assert stats["files"] == 1
    assert store.query("NVDA", days=200)["total"] == 1
    # 再次导入应跳过未变化的文件
    stats2 = store.import_archive()
    assert stats2["files"] == 0
    store.close()


def test_import_newsboard_cache(tmp_path: Path, monkeypatch):
    cache = tmp_path / "news_cache.json"
    cache.write_text(json.dumps({
        "saved_at": int(time.time()),
        "items": [{
            "id": "nb:1", "title": "Nvidia shares hit record high",
            "summary": "NVDA rallies", "url": "https://example.com/nb1",
            "source": "NewsBoard", "sourceId": "nb", "category": "markets",
            "lang": "en", "ts": int(time.time()) - 86400, "tier": "normal",
            "tickers": [],
        }],
    }), encoding="utf-8")
    monkeypatch.setattr(news_store_module, "LEGACY_CACHES", (cache,))
    store = NewsStore(db_path=tmp_path / "news.db", archive_dir=tmp_path / "archive")
    stats = store.import_archive()
    assert stats["cache_files"] == 1
    assert stats["cache_items"] == 1
    assert store.query("NVDA", days=30)["total"] == 1
    store.close()
