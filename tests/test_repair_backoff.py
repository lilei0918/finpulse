"""合并重叠缺口任务时，不得清除退避状态。

线上表现：任务因"归档未发布"退避到次日零点后，用户随便打开一次图表
（缺口重扫 → 入队 → 与既有任务合并）就把它重新点火，于是 404 空转，
attempts 在 0/1 之间反复跳，日志被刷满，真正的修复反而排不上。
"""
from __future__ import annotations

import time

from app.kline_db import KlineStore

BASE = 1_700_000_000_000
STEP = 900_000  # 15m


def _db(tmp_path) -> KlineStore:
    return KlineStore(tmp_path / "k.db")


def test_overlapping_enqueue_keeps_backoff(tmp_path):
    db = _db(tmp_path)
    assert db.enqueue_repair("BTCUSDT", "15m", BASE, BASE + 3 * STEP, "tail", priority=0)
    future = int((time.time() + 3600) * 1000)
    db.finish_repair(1, ok=False, next_ts=future, detail="等待归档发布")
    # 打开图表触发的重扫：区间扩大，但退避必须原样保留
    assert not db.enqueue_repair("BTCUSDT", "15m", BASE, BASE + 5 * STEP, "integrity")
    row = db._conn.execute(  # noqa: SLF001 - 断言落库状态
        "SELECT start_ts, end_ts, attempts, next_ts FROM repair_tasks WHERE id=1").fetchone()
    assert row[1] == BASE + 5 * STEP, "区间应被扩大"
    assert row[2] == 1, "attempts 不能被清零"
    assert row[3] == future, "next_ts 不能被清零（否则退避失效）"
    db.close()


def test_force_resets_backoff_for_manual_repair(tmp_path):
    db = _db(tmp_path)
    db.enqueue_repair("BTCUSDT", "15m", BASE, BASE + 3 * STEP, "tail")
    future = int((time.time() + 3600) * 1000)
    db.finish_repair(1, ok=False, next_ts=future, detail="等待归档发布")
    db.enqueue_repair("BTCUSDT", "15m", BASE, BASE + 3 * STEP, "manual",
                      priority=5, force=True)
    row = db._conn.execute(  # noqa: SLF001
        "SELECT attempts, next_ts, priority FROM repair_tasks WHERE id=1").fetchone()
    assert row[0] == 0 and row[1] == 0, "手动修复应立即执行"
    assert row[2] == 5, "手动修复要抬到高优先级"
    db.close()


def test_unpark_deferred_releases_waiting_tasks(tmp_path):
    """归档一发布就要把"等待归档"的任务立刻解锁，而不是等 15 分钟。"""
    db = _db(tmp_path)
    db.enqueue_repair("BTCUSDT", "1m", BASE, BASE + 5 * STEP, "tail")
    future = int((time.time() + 3600) * 1000)
    db.finish_repair(1, ok=False, next_ts=future, detail="等待归档发布：2026-12-09")
    db.enqueue_repair("ETHUSDT", "1m", BASE, BASE + 5 * STEP, "integrity")
    db.finish_repair(2, ok=False, next_ts=future, detail="别的失败原因")

    freed = db.unpark_deferred()
    assert freed == 1, "只解锁'等待归档发布'的任务"
    row = db._conn.execute(  # noqa: SLF001
        "SELECT next_ts FROM repair_tasks WHERE id=1").fetchone()
    assert row[0] == 0
    keep = db._conn.execute(  # noqa: SLF001
        "SELECT next_ts FROM repair_tasks WHERE id=2").fetchone()
    assert keep[0] == future, "其它原因的退避不能被打断"
    db.close()
