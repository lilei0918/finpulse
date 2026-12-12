"""补数任务的终态语义。

历史缺陷：重试到上限、上游无数据、被其他任务覆盖，这三种情况都调用
`finish_repair(ok=True)` → 状态写成 `done`。后果：
- `done` 计数虚高（看起来修了 6800 次，其中一部分根本没修）
- 真实缺口被静默关闭，健康面板看不到

现在改成三种明确终态：done（真成功）/ skipped（本来就没数据）/ failed（放弃了但还缺）。
"""
from __future__ import annotations

import pytest

from app.kline_db import KlineStore


@pytest.fixture()
def store(tmp_path):
    db = KlineStore(tmp_path / "kline.db")
    yield db
    db.close()


def _enqueue(db: KlineStore) -> dict:
    ok = db.enqueue_repair("BTCUSDT", "15m", 0, 900_000, "test", priority=1)
    assert ok
    task = db.next_repair()
    assert task is not None
    return task


def test_close_as_failed_is_counted_separately(store):
    task = _enqueue(store)
    store.close_repair(task["id"], status="failed", detail="重试 7 次未完成：仍缺 8 根")

    stats = store.repair_stats()
    assert stats["failed"] == 1
    assert stats["failed_recent"] == 1
    assert stats["pending"] == 0
    assert "仍缺 8 根" in stats["failed_detail"]


def test_close_as_skipped_is_not_a_failure(store):
    task = _enqueue(store)
    store.close_repair(task["id"], status="skipped", detail="上游无数据（上市前区间）")

    stats = store.repair_stats()
    assert stats["skipped"] == 1
    assert stats["failed"] == 0
    assert stats["failed_recent"] == 0


def test_close_as_done_counts_as_done(store):
    task = _enqueue(store)
    store.close_repair(task["id"], status="done", detail="复核无缺口")
    assert store.repair_stats()["done"] == 1


def test_unknown_status_is_rejected(store):
    task = _enqueue(store)
    with pytest.raises(ValueError):
        store.close_repair(task["id"], status="whatever")


def test_closed_task_leaves_queue(store):
    task = _enqueue(store)
    store.close_repair(task["id"], status="failed", detail="x")
    assert store.next_repair() is None, "终态任务不应再被取出执行"
    assert store.repair_stats()["pending"] == 0


def test_finish_repair_ok_false_keeps_retrying(store):
    """ok=False 仍然是"继续重试"，语义不变。"""
    task = _enqueue(store)
    store.finish_repair(task["id"], ok=False, next_ts=0, detail="临时失败")
    assert store.repair_stats()["pending"] == 1
