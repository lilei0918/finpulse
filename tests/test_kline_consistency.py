"""聚合 vs 原生 的交叉校验口径。

要点：基础周期缺根时不能算"一致"，也不能算"不一致"——必须标成不可验证，
否则一致率会变成一个骗人的数字。
"""
from __future__ import annotations

from app.kline_consistency import compare

MIN = 60_000


def _bar(ts: int, o: float, h: float, l: float, c: float, v: float) -> list:
    return [ts, o, h, l, c, v, None, v * 100, 1, 0, 0, None]


def _five_min(ts: int) -> list[list]:
    """5 根 1m 组成一个 5m 桶。"""
    return [_bar(ts + i * MIN, 100 + i, 101 + i, 99 + i, 100.5 + i, 10) for i in range(5)]


def test_identical_buckets_are_consistent():
    ts = 1_700_000_000_000 // (5 * MIN) * (5 * MIN)
    base = _five_min(ts)
    native = [[ts, 100, 105, 99, 104.5, 50, None, 5000, 5, 0, 0, None]]
    out = compare(native, base, "5m", now_ms=ts + 10 * MIN)
    assert out["checked"] == 1 and out["consistent"] == 1
    assert out["consistency"] == 1.0
    assert not out["source_incomplete"]


def test_missing_base_bars_makes_bucket_unverifiable():
    ts = 1_700_000_000_000 // (5 * MIN) * (5 * MIN)
    base = _five_min(ts)[:3]          # 只有 3 根 1m
    native = [[ts, 100, 105, 99, 104.5, 50, None, 5000, 5, 0, 0, None]]
    out = compare(native, base, "5m", now_ms=ts + 10 * MIN)
    assert out["checked"] == 0
    assert out["base_incomplete"] == 1
    assert out["source_incomplete"] is True
    assert out["consistency"] is None


def test_unfinished_bucket_is_skipped():
    ts = 1_700_000_000_000 // (5 * MIN) * (5 * MIN)
    out = compare([[ts, 100, 105, 99, 104.5, 50, None, 1, 1, 0, 0, None]],
                  _five_min(ts), "5m", now_ms=ts + 2 * MIN)
    assert out["unfinished"] == 1
    assert out["checked"] == 0


def test_volume_mismatch_is_flagged():
    ts = 1_700_000_000_000 // (5 * MIN) * (5 * MIN)
    base = _five_min(ts)
    native = [[ts, 100, 105, 99, 104.5, 999, None, 5000, 5, 0, 0, None]]
    out = compare(native, base, "5m", now_ms=ts + 10 * MIN)
    assert out["mismatch"] == 1
    assert out["worst_volume_dev"] > 0.9
    assert out["source_incomplete"] is True
