"""资讯启动：SQLite 打开不阻塞事件循环；启动中新增自选会补跑索引。"""
from __future__ import annotations

import asyncio
import sqlite3
import time
from types import SimpleNamespace

import pytest

from app.main import (
    _drain_pending_news_reindex,
    _note_news_watchlist_change,
    _open_news_store,
)
from app.news.store import NewsStore


@pytest.mark.asyncio
async def test_open_news_store_does_not_block_event_loop(tmp_path, monkeypatch):
    db = tmp_path / "news.db"
    monkeypatch.setenv("TBOARD_NEWS_DIR", str(tmp_path))
    monkeypatch.setenv("TBOARD_NEWS_DB", str(db))

    lock = sqlite3.connect(db)
    lock.execute("PRAGMA journal_mode=DELETE")
    lock.execute("BEGIN EXCLUSIVE")

    task = asyncio.create_task(_open_news_store())
    try:
        await asyncio.sleep(0.1)
        # 持锁期间构造器卡在工作线程，事件循环仍能按时调度。
        await asyncio.wait_for(asyncio.sleep(0.05), timeout=0.5)
        assert not task.done()
    finally:
        lock.commit()
        lock.close()

    store = await asyncio.wait_for(task, timeout=2)
    try:
        assert store.db_path == db
    finally:
        await asyncio.to_thread(store.close)


@pytest.mark.asyncio
async def test_open_news_store_cancels_after_releasing_lock(tmp_path, monkeypatch):
    db = tmp_path / "news.db"
    monkeypatch.setenv("TBOARD_NEWS_DIR", str(tmp_path))
    monkeypatch.setenv("TBOARD_NEWS_DB", str(db))

    lock = sqlite3.connect(db)
    lock.execute("PRAGMA journal_mode=DELETE")
    lock.execute("BEGIN EXCLUSIVE")

    task = asyncio.create_task(_open_news_store())
    try:
        await asyncio.sleep(0.1)
        task.cancel()
        await asyncio.sleep(0.1)
        assert not task.done()  # 等 SQLite 工作线程真正退出
    finally:
        lock.commit()
        lock.close()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2)

    # 取消路径关闭了已建连接，随后可以重新打开同一个库。
    reopened = NewsStore(db_path=db, archive_dir=tmp_path / "archive")
    reopened.close()


@pytest.mark.asyncio
async def test_watchlist_added_before_ready_runs_reindex_once():
    state = SimpleNamespace(news_ready=False, news_reindex_pending=False)

    class Store:
        calls = 0

        def reindex_symbols(self):
            self.calls += 1
            if self.calls == 1:
                # 模拟重建期间又加入一个自选。
                state.news_reindex_pending = True

    store = Store()
    _note_news_watchlist_change(state, store)
    assert state.news_reindex_pending is True

    await _drain_pending_news_reindex(state, store)
    assert store.calls == 2
    assert state.news_reindex_pending is False


@pytest.mark.asyncio
async def test_startup_alias_reindex_makes_history_queryable(tmp_path):
    """归档导入后新增带别名的标的，补跑索引后历史文章立即可查。"""
    import app.news.symbols as symbols
    from app.news.feeds import NewsItem

    saved = dict(symbols._EXTRA_ALIASES)
    store = NewsStore(db_path=tmp_path / "news.db", archive_dir=tmp_path / "archive")
    try:
        store.add_items([NewsItem(
            id="qzx-1", title="Quux Dynamics announces results", summary="",
            url="https://example.test/qzx", source="Test", source_id="test",
            category="markets", lang="en", published_at=int(time.time()),
        )])
        assert store.query("NVDA", days=30)["total"] == 0

        symbols.register_alias("NVDA", "Quux Dynamics")
        state = SimpleNamespace(news_ready=False, news_reindex_pending=False)
        _note_news_watchlist_change(state, store)
        await _drain_pending_news_reindex(state, store)

        assert store.query("NVDA", days=30)["total"] == 1
    finally:
        symbols._EXTRA_ALIASES.clear()
        symbols._EXTRA_ALIASES.update(saved)
        symbols.symbol_aliases.cache_clear()
        symbols._matchers.cache_clear()
        store.close()
