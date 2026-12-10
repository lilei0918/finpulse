"""DQ-06：聚合必须校验子周期覆盖，缺根时标"未知"而不是给出残缺总和。

旧行为：只在"子根存在但字段为 None"时给 None；整个子周期缺失是发现不了的
——15m 成交量会凭空少一截，而且完全看不出来。
"""
from __future__ import annotations

from app.sources.futures_klines import aggregate_rows

STEP_1M = 60_000
BASE = 1_700_000_000_000 // (15 * STEP_1M) * (15 * STEP_1M)


def _bar(ts: int, close: float, vol: float) -> list:
    return [ts, close, close + 1, close - 1, close, vol, None, vol * 10, 3, 0, 0, None]


def _full_bucket(ts: int, count: int = 15) -> list[list]:
    return [_bar(ts + i * STEP_1M, 100 + i, 2.0) for i in range(count)]


def test_complete_bucket_sums_all_sub_bars():
    rows = _full_bucket(BASE)
    out = aggregate_rows(rows, "15m", source_interval="1m")
    assert len(out) == 1
    assert out[0][5] == 30.0          # 15 × 2.0
    assert out[0][2] == 115.0         # high = 最后一根 close(114)+1


def test_short_bucket_marks_volume_unknown():
    """桶内只有 10 根 1m（缺 5 根）：成交量必须置 None，不能报 20.0。"""
    rows = _full_bucket(BASE, count=10)
    out = aggregate_rows(rows, "15m", source_interval="1m")
    assert out[0][5] is None
    assert out[0][7] is None and out[0][9] is None


def test_without_source_interval_keeps_legacy_behaviour():
    """不传 source_interval 时保持旧行为（调用方没能力校验时不要静默改语义）。"""
    rows = _full_bucket(BASE, count=10)
    out = aggregate_rows(rows, "15m")
    assert out[0][5] == 20.0


def test_real_zero_volume_is_not_treated_as_missing():
    """真零成交是有效数据，不能被当成缺根。"""
    rows = [_bar(BASE + i * STEP_1M, 100, 0.0) for i in range(15)]
    out = aggregate_rows(rows, "15m", source_interval="1m")
    assert out[0][5] == 0.0


def test_calendar_intervals_skip_grid_check():
    """1M 的桶长不固定，不做子根数校验（否则每根都判不完整）。"""
    rows = [_bar(BASE + i * 86_400_000, 100, 1.0) for i in range(3)]
    out = aggregate_rows(rows, "1M", source_interval="1d")
    assert out[0][5] == 3.0


def test_forming_bucket_keeps_partial_sum():
    """正在形成的桶（如 3d 的第 1 天）本来就不全，不能把成交量抹成 None。"""
    import time as _t
    now_bucket = int(_t.time() * 1000) // (3 * 86_400_000) * (3 * 86_400_000)
    rows = [_bar(now_bucket, 100, 5.0), _bar(now_bucket + 86_400_000, 101, 6.0)]
    out = aggregate_rows(rows, "3d", source_interval="1d")
    assert out[0][5] == 11.0, "形成中的桶保留部分和"


def test_closed_bucket_with_short_days_is_unknown():
    """已收盘的 3d 桶只有 2 天 → 成交量未知。"""
    closed_bucket = 1_700_000_000_000 // (3 * 86_400_000) * (3 * 86_400_000)
    rows = [_bar(closed_bucket, 100, 5.0), _bar(closed_bucket + 86_400_000, 101, 6.0)]
    out = aggregate_rows(rows, "3d", source_interval="1d")
    assert out[0][5] is None
