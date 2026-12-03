"""ZIP / REST / WS 三源合并规则的单元测试。"""
from __future__ import annotations

from app.kline_merge import MergeBuffer

MIN = 60_000
BASE = 1_767_571_200_000


def bar(ts: int, close: float = 10.0) -> list:
    return [ts, 10.0, 11.0, 9.0, close, 100.0, ts + 899_999, 123.0, 7, 3.0, 30.0, None]


def test_identical_data_is_idempotent():
    buf = MergeBuffer()
    buf.merge([bar(BASE)], source="archive", closed=True)
    changed = buf.merge([bar(BASE)], source="archive", closed=True)
    assert changed == 0
    assert buf.stats()["idempotent_hits"] == 1
    assert len(buf.snapshot()) == 1


def test_duplicate_timestamp_keeps_higher_rank_source():
    buf = MergeBuffer()
    buf.merge([bar(BASE, close=10.0)], source="ws", closed=True)
    buf.merge([bar(BASE, close=20.0)], source="archive", closed=True)
    rows = buf.snapshot()
    assert len(rows) == 1
    assert rows[0][4] == 20.0
    assert buf.sources[BASE] == "archive"


def test_lower_rank_source_cannot_overwrite():
    buf = MergeBuffer()
    buf.merge([bar(BASE, close=20.0)], source="archive", closed=True)
    buf.merge([bar(BASE, close=10.0)], source="ws", closed=True)
    assert buf.snapshot()[0][4] == 20.0
    assert buf.stats()["rejected_stale"] == 1


def test_closed_bar_rejects_ws_overwrite_even_at_same_rank():
    buf = MergeBuffer()
    buf.merge([bar(BASE, close=20.0)], source="rest", closed=True)
    buf.merge([bar(BASE, close=10.0)], source="ws", closed=True)
    assert buf.snapshot()[0][4] == 20.0


def test_open_bar_keeps_updating_from_ws():
    buf = MergeBuffer()
    buf.merge([bar(BASE, close=10.0)], source="ws", closed=False)
    buf.merge([bar(BASE, close=10.9)], source="ws", closed=False)
    assert buf.snapshot()[0][4] == 10.9
    assert buf.stats()["updates"] == 2


def test_close_marks_bar_and_cannot_reopen():
    buf = MergeBuffer()
    buf.merge([bar(BASE, close=10.0)], source="ws", closed=False)
    assert buf.close(BASE) is True
    assert buf.closed[BASE] is True
    assert buf.close(BASE) is False


def test_late_data_is_placed_by_timestamp_not_appended():
    buf = MergeBuffer()
    buf.merge([bar(BASE), bar(BASE + 2 * MIN)], source="archive", closed=True)
    # 迟到的中间根必须按 ts 归位，不能追加到末尾。
    buf.merge([bar(BASE + MIN)], source="archive", closed=True)
    rows = buf.snapshot()
    assert [r[0] for r in rows] == [BASE, BASE + MIN, BASE + 2 * MIN]


def test_snapshot_is_sorted_by_timestamp():
    buf = MergeBuffer()
    buf.merge([bar(BASE + 2 * MIN), bar(BASE), bar(BASE + MIN)], source="archive", closed=True)
    assert [r[0] for r in buf.snapshot()] == [BASE, BASE + MIN, BASE + 2 * MIN]


def test_missing_values_are_none_not_zero():
    row = [BASE, 10.0, 11.0, 9.0, 10.0, 100.0, None, None, None, None, None, None]
    buf = MergeBuffer()
    buf.merge([row], source="archive", closed=True)
    out = buf.snapshot()[0]
    assert out[7] is None
    assert out[8] is None
    assert out[9] is None
    assert out[10] is None


def test_invalid_rows_are_skipped():
    buf = MergeBuffer()
    changed = buf.merge([[], [None], ["bad", 1, 2], bar(BASE)], source="archive", closed=True)
    assert changed == 1
    assert len(buf.snapshot()) == 1
