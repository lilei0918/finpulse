"""K 线本地持久化（SQLite）的单元测试。"""
from __future__ import annotations

import time

from app.kline_db import KlineStore

MIN = 60_000
BASE = 1_767_571_200_000  # 2026-01-05 00:00 UTC


def bar(ts: int, close: float = 10.5, quote_volume: float | None = 123.0,
        trades: int | None = 7, taker_base: float | None = 3.0) -> list:
    # 币安 12 列：ts,o,h,l,c,v,closeTime,quoteVolume,trades,takerBuyBase,takerBuyQuote,ignore
    return [ts, 10.0, 11.0, 9.0, close, 100.0, ts + 899_999,
            quote_volume, trades, taker_base, 30.0, None]


def make_store(tmp_path) -> KlineStore:
    return KlineStore(path=tmp_path / "kline.db")


def test_stage_and_flush_persists_rows(tmp_path):
    store = make_store(tmp_path)
    store.stage_bars("BTCUSDT", "15m", [bar(BASE + i * MIN) for i in range(5)], source="archive")
    assert store.flush() == 5
    loaded = store.load_bars("BTCUSDT", "15m")
    assert len(loaded) == 5
    assert sorted(loaded) == [BASE + i * MIN for i in range(5)]


def test_flush_is_idempotent(tmp_path):
    store = make_store(tmp_path)
    rows = [bar(BASE + i * MIN) for i in range(3)]
    store.stage_bars("BTCUSDT", "15m", rows, source="archive")
    store.flush()
    store.stage_bars("BTCUSDT", "15m", rows, source="archive")
    store.flush()
    assert len(store.load_bars("BTCUSDT", "15m")) == 3


def test_closed_bar_is_not_overwritten_by_lower_rank_source(tmp_path):
    store = make_store(tmp_path)
    store.stage_bars("BTCUSDT", "15m", [bar(BASE, close=10.5)], source="archive")
    store.flush()
    # 实时流（rank 更低）不得覆盖已收盘的归档根。
    store.stage_bars("BTCUSDT", "15m", [bar(BASE, close=99.0)], source="ws")
    store.flush()
    loaded = store.load_bars("BTCUSDT", "15m")
    assert loaded[BASE][4] == 10.5


def test_closed_bar_is_overwritten_by_higher_rank_source(tmp_path):
    store = make_store(tmp_path)
    store.stage_bars("BTCUSDT", "15m", [bar(BASE, close=10.5)], source="ws")
    store.flush()
    store.stage_bars("BTCUSDT", "15m", [bar(BASE, close=11.5)], source="archive")
    store.flush()
    assert store.load_bars("BTCUSDT", "15m")[BASE][4] == 11.5


def test_open_bar_keeps_updating_from_ws(tmp_path):
    store = make_store(tmp_path)
    store.stage_bars("BTCUSDT", "15m", [bar(BASE, close=10.0)], source="ws", closed=False)
    store.flush()
    store.stage_bars("BTCUSDT", "15m", [bar(BASE, close=10.9)], source="ws", closed=False)
    store.flush()
    assert store.load_bars("BTCUSDT", "15m")[BASE][4] == 10.9


def test_closed_none_marks_current_period_as_open(tmp_path):
    store = make_store(tmp_path)
    now = int(time.time() * 1000)
    step = 15 * MIN
    current = now // step * step
    old = current - step
    store.stage_bars("BTCUSDT", "15m", [bar(old), bar(current)], source="rest", closed=None)
    store.flush()
    assert store.bar_stats("BTCUSDT", "15m")["open_bars"] == 1


def test_missing_columns_are_null_not_zero(tmp_path):
    store = make_store(tmp_path)
    store.stage_bars("BTCUSDT", "15m", [bar(BASE, quote_volume=None, trades=None, taker_base=None)],
                     source="archive")
    store.flush()
    row = store.load_bars("BTCUSDT", "15m")[BASE]
    assert row[7] is None   # quote_volume
    assert row[8] is None   # trades
    assert row[9] is None   # taker_buy_base
    assert row[4] == 10.5   # close 正常


def test_load_bars_respects_time_range(tmp_path):
    store = make_store(tmp_path)
    store.stage_bars("BTCUSDT", "15m", [bar(BASE + i * MIN) for i in range(10)], source="archive")
    store.flush()
    got = store.load_bars("BTCUSDT", "15m", start_ts=BASE + 3 * MIN, end_ts=BASE + 6 * MIN)
    assert sorted(got) == [BASE + i * MIN for i in (3, 4, 5, 6)]


def test_symbols_are_isolated(tmp_path):
    store = make_store(tmp_path)
    store.stage_bars("BTCUSDT", "15m", [bar(BASE)], source="archive")
    store.stage_bars("ETHUSDT", "15m", [bar(BASE)], source="archive")
    store.flush()
    assert len(store.load_bars("BTCUSDT", "15m")) == 1
    assert len(store.load_bars("ETHUSDT", "15m")) == 1
    assert store.load_bars("SOLUSDT", "15m") == {}


def test_shard_state_survives_restart(tmp_path):
    path = tmp_path / "kline.db"
    store = KlineStore(path=path)
    store.save_shards("BTCUSDT", "15m",
                      loaded=[("15m", "daily", "2026-01-02")],
                      missing={("15m", "daily", "2026-01-01"): (2, 123.0)},
                      rest_filled={("15m", "daily", "2026-01-03"): 456.0})
    store.close()

    reopened = KlineStore(path=path)
    shards = reopened.load_shards("BTCUSDT", "15m")
    assert ("15m", "daily", "2026-01-02") in shards["loaded"]
    assert shards["missing"][("15m", "daily", "2026-01-01")] == (2, 123.0)
    assert shards["rest_filled"][("15m", "daily", "2026-01-03")] == 456.0
    reopened.close()


def test_repair_task_dedup_and_merge(tmp_path):
    store = make_store(tmp_path)
    assert store.enqueue_repair("BTCUSDT", "15m", BASE, BASE + 10 * MIN, "gap") is True
    # 完全重叠 → 合并，不新增任务。
    assert store.enqueue_repair("BTCUSDT", "15m", BASE + 5 * MIN, BASE + 20 * MIN, "gap") is False
    task = store.next_repair()
    assert task is not None
    assert task["start_ts"] == BASE
    assert task["end_ts"] == BASE + 20 * MIN


def test_repair_priority_wins(tmp_path):
    store = make_store(tmp_path)
    store.enqueue_repair("BTCUSDT", "15m", BASE, BASE + MIN, "integrity", priority=0)
    store.enqueue_repair("ETHUSDT", "15m", BASE, BASE + MIN, "ws_reconnect", priority=5)
    task = store.next_repair()
    assert task is not None
    assert task["symbol"] == "ETHUSDT"


def test_repair_backoff_and_retry(tmp_path):
    store = make_store(tmp_path)
    store.enqueue_repair("BTCUSDT", "15m", BASE, BASE + MIN, "gap")
    task = store.next_repair()
    assert task is not None
    # next_ts 契约是毫秒（曾误传秒，导致"退避永不生效"的 bug 被测试固定下来）
    store.finish_repair(task["id"], ok=False,
                        next_ts=int((time.time() + 600) * 1000), detail="限频")
    # 未到退避时间不取任务。
    assert store.next_repair() is None
    # 重置为立即可执行后可再取。
    store.finish_repair(task["id"], ok=False, next_ts=0)
    again = store.next_repair()
    assert again is not None
    # attempts 随每次失败累加（用于指数退避计算）。
    assert again["attempts"] >= 1


def test_repair_reset_stale_running_on_restart(tmp_path):
    path = tmp_path / "kline.db"
    store = KlineStore(path=path)
    store.enqueue_repair("BTCUSDT", "15m", BASE, BASE + MIN, "gap")
    task = store.next_repair()   # 状态变 running
    assert task is not None
    store.close()

    reopened = KlineStore(path=path)
    assert reopened.reset_stale_running() == 1
    stats = reopened.repair_stats()
    assert stats["pending"] == 1
    assert stats["running"] == 0
    reopened.close()


def test_repair_stats_and_pending_listing(tmp_path):
    store = make_store(tmp_path)
    store.enqueue_repair("BTCUSDT", "15m", BASE, BASE + MIN, "gap", priority=3)
    store.enqueue_repair("ETHUSDT", "15m", BASE, BASE + MIN, "ws_reconnect")
    stats = store.repair_stats()
    assert stats["pending"] == 2
    pending = store.pending_repairs(symbol="ETHUSDT")
    assert len(pending) == 1
    assert pending[0]["reason"] == "ws_reconnect"


def test_bar_stats_reports_coverage(tmp_path):
    store = make_store(tmp_path)
    store.stage_bars("BTCUSDT", "15m", [bar(BASE + i * MIN) for i in range(4)], source="archive")
    store.flush()
    stats = store.bar_stats("BTCUSDT", "15m")
    assert stats["bars"] == 4
    assert stats["coverage_start"] == BASE
    assert stats["coverage_end"] == BASE + 3 * MIN


def test_meta_roundtrip(tmp_path):
    store = make_store(tmp_path)
    store.set_meta("coverage_start", "12345")
    assert store.get_meta("coverage_start") == "12345"
    assert store.get_meta("missing", "fallback") == "fallback"


def test_running_task_is_immutable_and_new_gap_creates_pending(tmp_path):
    store = make_store(tmp_path)
    assert store.enqueue_repair("BTCUSDT", "15m", BASE, BASE + 10 * MIN, "integrity")
    running = store.next_repair()
    assert running is not None
    # 新缺口覆盖运行中窗口的一部分并向右延展：不得改写运行中的 start/end。
    assert store.enqueue_repair("BTCUSDT", "15m", BASE + 5 * MIN, BASE + 20 * MIN, "integrity") is True
    tasks = store.pending_repairs()
    assert len(tasks) == 2
    active = next(t for t in tasks if t["status"] == "running")
    pending = next(t for t in tasks if t["status"] == "pending")
    assert (active["start_ts"], active["end_ts"]) == (BASE, BASE + 10 * MIN)
    assert (pending["start_ts"], pending["end_ts"]) == (BASE + 5 * MIN, BASE + 20 * MIN)


def test_repair_backpressure_rejects_when_capacity_exhausted(tmp_path):
    store = KlineStore(path=tmp_path / "kline.db", max_repair_tasks=2)
    assert store.enqueue_repair("BTCUSDT", "15m", BASE, BASE + MIN, "a") is True
    assert store.enqueue_repair("ETHUSDT", "15m", BASE, BASE + MIN, "b") is True
    assert store.enqueue_repair("SOLUSDT", "15m", BASE, BASE + MIN, "c") is False


def test_done_repair_can_be_reenqueued_after_new_detection(tmp_path):
    store = make_store(tmp_path)
    assert store.enqueue_repair("BTCUSDT", "15m", BASE, BASE + MIN, "integrity") is True
    task = store.next_repair()
    assert task is not None
    store.finish_repair(task["id"], ok=True)
    assert store.repair_stats()["done"] == 1
    # 同一窗口再次发现缺口：不得被 done 历史记录和唯一索引永久阻止。
    assert store.enqueue_repair("BTCUSDT", "15m", BASE, BASE + MIN, "integrity") is True
    assert store.repair_stats()["pending"] == 1


def test_old_schema_migrates_to_market_without_data_loss(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
    CREATE TABLE bars (
        symbol TEXT NOT NULL, interval TEXT NOT NULL, ts INTEGER NOT NULL,
        o REAL, h REAL, l REAL, c REAL, v REAL, quote_volume REAL,
        taker_buy_base REAL, taker_buy_quote REAL, trades INTEGER,
        source TEXT NOT NULL, rank INTEGER NOT NULL DEFAULT 0,
        closed INTEGER NOT NULL DEFAULT 1, updated_at INTEGER NOT NULL,
        PRIMARY KEY (symbol, interval, ts)
    );
    CREATE TABLE repair_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT NOT NULL,
        interval TEXT NOT NULL, start_ts INTEGER NOT NULL, end_ts INTEGER NOT NULL,
        reason TEXT NOT NULL, priority INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
        next_ts REAL NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL, detail TEXT NOT NULL DEFAULT ''
    );
    """)
    conn.execute(
        "INSERT INTO bars VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        ("BTCUSDT", "15m", BASE, 10.0, 11.0, 9.0, 10.5, 100.0,
         1000.0, 4.0, 800.0, 5, "archive", 30, 1, 1),
    )
    conn.commit()
    conn.close()

    store = KlineStore(path=path)
    rows = store.load_bars("BTCUSDT", "15m", market="futures")
    assert BASE in rows
    assert rows[BASE][4] == 10.5
    assert store.bar_stats("BTCUSDT", "15m", market="spot")["bars"] == 0
    store.close()


def test_spot_and_futures_are_isolated_for_same_symbol_interval(tmp_path):
    store = KlineStore(path=tmp_path / "kline.db")
    store.stage_bars("BTCUSDT", "15m", [bar(BASE, close=100.0)],
                     source="archive", market="futures")
    store.stage_bars("BTCUSDT", "15m", [bar(BASE, close=200.0)],
                     source="rest", market="spot")
    store.flush()
    futures = store.load_bars("BTCUSDT", "15m", market="futures")
    spot = store.load_bars("BTCUSDT", "15m", market="spot")
    assert futures[BASE][4] == 100.0
    assert spot[BASE][4] == 200.0
    assert store.bar_stats("BTCUSDT", "15m", market="futures")["bars"] == 1
    assert store.bar_stats("BTCUSDT", "15m", market="spot")["bars"] == 1
    stats = store.db_stats()
    assert stats["bars_by_market"]["futures"] == 1
    assert stats["bars_by_market"]["spot"] == 1
    store.close()


def test_repair_tasks_are_isolated_by_market(tmp_path):
    store = KlineStore(path=tmp_path / "kline.db")
    assert store.enqueue_repair("BTCUSDT", "15m", BASE, BASE + 5 * MIN,
                                "gap", market="futures")
    assert store.enqueue_repair("BTCUSDT", "15m", BASE, BASE + 5 * MIN,
                                "gap", market="spot")
    assert len(store.pending_repairs(market="futures")) == 1
    assert len(store.pending_repairs(market="spot")) == 1
    task = store.next_repair()
    assert task["market"] in {"futures", "spot"}
    other = store.next_repair()
    assert {task["market"], other["market"]} == {"futures", "spot"}
    store.close()


def test_retention_plan_never_deletes_without_confirmation(tmp_path):
    store = KlineStore(path=tmp_path / "kline.db")
    now = BASE + 400 * 86_400_000
    old = now - 400 * 86_400_000
    fresh = now - 86_400_000
    store.stage_bars("BTCUSDT", "1m", [bar(old), bar(fresh)],
                     source="archive", market="futures")
    store.flush()
    plan = store.retention_plan(keep_days={"1m": 30}, now_ms=now)
    assert plan["applied"] is False
    assert plan["would_delete"] == 1
    assert len(store.load_bars("BTCUSDT", "1m")) == 2
    # 未确认：即使调用 apply 也不删除。
    again = store.apply_retention(keep_days={"1m": 30}, now_ms=now)
    assert again["applied"] is False
    assert len(store.load_bars("BTCUSDT", "1m")) == 2
    applied = store.apply_retention(keep_days={"1m": 30}, now_ms=now, confirm=True)
    assert applied["applied"] is True
    assert applied["deleted"] == 1
    assert sorted(store.load_bars("BTCUSDT", "1m")) == [fresh]
    store.close()
