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


def test_failure_backoff_is_stored_in_milliseconds(tmp_path):
    """失败退避必须写毫秒：写成秒会落在 1970，`next_ts <= now_ms` 恒成立，
    任务原地空转、退避完全没有效果（线上 spot 任务 next_ts 显示 1970-01-22）。"""
    import asyncio

    from app.binance_ratelimit import BinanceRateLimit
    from app.kline_repair import KlineRepairQueue

    db = _db(tmp_path)
    queue = KlineRepairQueue(db, BinanceRateLimit(), poll_interval=0.01)

    async def always_fail(symbol, interval, start_ts, end_ts):
        return False

    queue.set_fetcher(always_fail)
    db.enqueue_repair("BTCUSDT", "15m", BASE, BASE + 3 * STEP, "integrity")
    asyncio.run(_run_once(queue))
    row = db._conn.execute(  # noqa: SLF001
        "SELECT next_ts, attempts FROM repair_tasks WHERE id=1").fetchone()
    assert row[1] >= 1, "应当记录失败次数"
    assert row[0] > int(time.time() * 1000) - 1000, "next_ts 必须是毫秒级未来时间"
    assert row[0] > 10**12, "秒级时间戳会落在 1970，这里必须否决"
    db.close()


async def _run_once(queue):
    await queue.start()
    await __import__("asyncio").sleep(0.15)
    await queue.stop()
