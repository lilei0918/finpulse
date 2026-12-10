"""DQ-08：同槽位仲裁必须看事件时间，晚到的旧快照不能覆盖新快照。

旧守卫的未收盘分支是"无条件放行"：WS 新快照先到、REST 旧快照后到，
价格就被回退到几秒前。已收盘→未收盘的回退原本已被拦住，这里一并锁死。
"""
from __future__ import annotations

import sqlite3

from app.kline_db import KlineStore

TS = 1_700_000_000_000
STEP = 900_000  # 15m


def _store(tmp_path) -> KlineStore:
    return KlineStore(tmp_path / "k.db")


def _row(ts: int, close: float, step: int = STEP) -> list:
    # 第 6 列 = close_time（event_ts）
    return [ts, 1.0, 2.0, 0.5, close, 10.0, ts + step - 1, 100.0, 3, 0, 0, None]


def _get(store: KlineStore, ts: int):
    return store._conn.execute(  # noqa: SLF001
        "SELECT c, closed, source, event_ts FROM bars "
        "WHERE symbol='BTCUSDT' AND market='futures' AND interval='15m' AND ts=?",
        (ts,)).fetchone()


def test_migration_adds_event_ts_to_legacy_db(tmp_path):
    """老库（无 event_ts 列）打开时现场加列；已存在时不重复加。"""
    path = tmp_path / "k.db"
    legacy = sqlite3.connect(path)
    legacy.execute(
        "CREATE TABLE bars (symbol TEXT NOT NULL, market TEXT NOT NULL DEFAULT 'futures', "
        "interval TEXT NOT NULL, ts INTEGER NOT NULL, o REAL, h REAL, l REAL, c REAL, "
        "v REAL, quote_volume REAL, taker_buy_base REAL, taker_buy_quote REAL, "
        "trades INTEGER, source TEXT NOT NULL, rank INTEGER NOT NULL DEFAULT 0, "
        "closed INTEGER NOT NULL DEFAULT 1, updated_at INTEGER NOT NULL, "
        "PRIMARY KEY (symbol, market, interval, ts))")
    legacy.execute("INSERT INTO bars VALUES ('BTCUSDT','futures','15m',1,1,1,1,1,1,NULL,NULL,NULL,NULL,'ws',10,0,1)")
    legacy.commit()
    legacy.close()

    store = KlineStore(path)
    assert store.event_ts_added is True, "老库必须补列"
    row = _get(store, 1)
    assert row is not None and row[3] is None, "历史行保持 NULL，不伪造事件时间"
    store.close()

    again = KlineStore(path)
    assert again.event_ts_added is False, "二次打开不得重复加列"
    again.close()


def test_late_open_snapshot_does_not_regress(tmp_path):
    store = _store(tmp_path)
    # 新快照先到（event_ts 更晚）
    store.stage_bars("BTCUSDT", "15m", [_row(TS, 2.0)], source="ws", closed=False)
    store.flush()
    # 旧快照后到（event_ts 早 5 秒）
    old = _row(TS, 1.0)
    old[6] = TS + STEP - 1 - 5_000
    store.stage_bars("BTCUSDT", "15m", [old], source="rest", closed=False)
    store.flush()
    assert _get(store, TS)[0] == 2.0, "晚到的旧快照不得把价格回退"
    store.close()


def test_newer_open_snapshot_wins(tmp_path):
    store = _store(tmp_path)
    old = _row(TS, 1.0)
    old[6] = TS + STEP - 1 - 5_000
    store.stage_bars("BTCUSDT", "15m", [old], source="rest", closed=False)
    store.flush()
    store.stage_bars("BTCUSDT", "15m", [_row(TS, 2.0)], source="ws", closed=False)
    store.flush()
    assert _get(store, TS)[0] == 2.0, "更新的快照必须生效"
    store.close()


def test_closed_row_cannot_fall_back_to_open(tmp_path):
    store = _store(tmp_path)
    store.stage_bars("BTCUSDT", "15m", [_row(TS, 5.0)], source="archive", closed=True)
    store.flush()
    store.stage_bars("BTCUSDT", "15m", [_row(TS, 9.0)], source="ws", closed=False)
    store.flush()
    row = _get(store, TS)
    assert row[0] == 5.0 and row[1] == 1, "已收盘不得退回未收盘"
    store.close()


def test_open_row_can_be_upgraded_to_closed(tmp_path):
    store = _store(tmp_path)
    store.stage_bars("BTCUSDT", "15m", [_row(TS, 5.0)], source="ws", closed=False)
    store.flush()
    store.stage_bars("BTCUSDT", "15m", [_row(TS, 5.5)], source="archive", closed=True)
    store.flush()
    row = _get(store, TS)
    assert row[0] == 5.5 and row[1] == 1, "收盘定稿必须能覆盖未收盘"
    store.close()


def test_event_ts_survives_null_incoming(tmp_path):
    """后到的行没带 event_ts 时，保留原有值（COALESCE），不把证据抹掉。"""
    store = _store(tmp_path)
    store.stage_bars("BTCUSDT", "15m", [_row(TS, 1.0)], source="ws", closed=False)
    store.flush()
    no_ts = [TS, 1.0, 2.0, 0.5, 1.5, 10.0, None, 100.0, 3, 0, 0, None]
    store.stage_bars("BTCUSDT", "15m", [no_ts], source="ws", closed=False)
    store.flush()
    assert _get(store, TS)[3] == TS + STEP - 1, "event_ts 不得被 NULL 覆盖"
    store.close()
