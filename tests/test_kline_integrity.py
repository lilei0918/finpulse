"""K 线完整性检测的单元测试（纯函数，无 IO）。"""
from __future__ import annotations

import pytest

from app.kline_integrity import analyze, expected_next, period_start

MIN = 60_000
HOUR = 3_600_000


def row(ts: int, o: float = 10.0, h: float = 11.0, l: float = 9.0, c: float = 10.5,
        v: float = 100.0) -> list:
    return [ts, o, h, l, c, v]


def base_ts() -> int:
    # 2026-01-05 00:00 UTC
    return 1_767_571_200_000


def test_continuous_series_is_complete():
    start = base_ts()
    bars = [row(start + i * 15 * MIN) for i in range(50)]
    report = analyze("BTCUSDT", "15m", bars, now_ts=start + 60 * MIN)
    assert report.complete
    assert report.missing_count == 0
    assert report.completeness == 1.0
    assert report.duplicates == []
    assert report.out_of_order == []


def test_gap_is_detected_and_counted():
    start = base_ts()
    step = 15 * MIN
    bars = [row(start + i * step) for i in range(10)]
    bars += [row(start + (10 + 5) * step)]  # 中间缺 5 根
    report = analyze("BTCUSDT", "15m", bars, now_ts=start + 30 * MIN)
    assert report.has_gap
    assert report.missing_count == 5
    assert report.gaps and report.gaps[0][0] == start + 10 * step
    assert not report.complete
    assert 0 < report.completeness < 1


def test_duplicate_timestamps_are_reported():
    start = base_ts()
    bars = [row(start + i * 15 * MIN) for i in range(5)]
    bars.append(row(start + 2 * 15 * MIN))  # 重复
    report = analyze("BTCUSDT", "15m", bars, now_ts=start + 30 * MIN)
    assert report.duplicates == [start + 2 * 15 * MIN]
    assert not report.complete


def test_out_of_order_input_is_reported():
    start = base_ts()
    step = 15 * MIN
    bars = [row(start + i * step) for i in range(5)]
    bars[3], bars[4] = bars[4], bars[3]
    report = analyze("BTCUSDT", "15m", bars, now_ts=start + 30 * MIN)
    assert not report.sorted_ok
    assert report.out_of_order


def test_misaligned_timestamp_is_reported():
    start = base_ts()
    bars = [row(start + i * 15 * MIN) for i in range(4)]
    bars[2] = row(start + 2 * 15 * MIN + 1)  # 不对齐周期边界
    report = analyze("BTCUSDT", "15m", bars, now_ts=start + 30 * MIN)
    assert start + 2 * 15 * MIN + 1 in report.bad_timestamps


def test_ohlc_contradiction_is_reported():
    start = base_ts()
    bars = [row(start + i * 15 * MIN) for i in range(4)]
    bars[1] = row(start + 15 * MIN, o=10, h=9.5, l=12, c=10)  # high < open
    report = analyze("BTCUSDT", "15m", bars, now_ts=start + 30 * MIN)
    assert start + 15 * MIN in report.bad_ohlc


def test_open_bar_is_not_counted_as_missing():
    start = base_ts()
    step = 15 * MIN
    # 最后一根尚未走完：now 落在它的时间区间内。
    bars = [row(start + i * step) for i in range(5)]
    now = start + 4 * step + 60_000  # 第 5 根刚开 1 分钟
    report = analyze("BTCUSDT", "15m", bars, now_ts=now)
    assert report.open_bars == [start + 4 * step]
    assert report.last_closed_ts == start + 3 * step
    assert report.missing_count == 0
    assert report.complete


def test_pre_listing_time_is_not_a_gap():
    start = base_ts()
    step = 15 * MIN
    bars = [row(start + i * step) for i in range(5)]
    # 上市时间晚于第一根：缺口只从上市时间之后算。
    report = analyze("NEWUSDT", "15m", bars, now_ts=start + 30 * MIN,
                     listing_ts=start + 3 * step)
    assert report.missing_count == 0


def test_trailing_gap_to_current_period_is_counted():
    start = base_ts()
    step = 15 * MIN
    bars = [row(start + i * step) for i in range(5)]
    report = analyze("BTCUSDT", "15m", bars, now_ts=start + 10 * step, check_trailing=True)
    assert report.missing_count == 5
    assert not report.complete
    assert report.completeness < 0.6


def test_gap_after_listing_is_counted():
    start = base_ts()
    step = 15 * MIN
    bars = [row(start + i * step) for i in range(10)]
    bars += [row(start + (10 + 3) * step)]
    report = analyze("NEWUSDT", "15m", bars, now_ts=start + 40 * MIN,
                     listing_ts=start + 2 * step)
    assert report.missing_count == 3


def test_monthly_gap_uses_calendar_count_not_fixed_30_days():
    """2 月只有 28 天，不能用 30 天 step 除法把整月缺口算成 0。"""
    import datetime as dt
    jan1 = int(dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
    feb1 = int(dt.datetime(2026, 2, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
    mar1 = int(dt.datetime(2026, 3, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
    report = analyze("BTCUSDT", "1M", [row(feb1), row(mar1)], now_ts=mar1 + 60_000)
    # 只缺 1 月；2 月已存在，不能把 2 月算成缺失。
    assert report.missing_count == 0
    report = analyze("BTCUSDT", "1M", [row(jan1), row(mar1)], now_ts=mar1 + 60_000)
    assert report.missing_count == 1


def test_monthly_and_yearly_boundaries():
    import datetime as dt
    start = base_ts()
    jan1 = int(dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
    assert period_start(start + 12345, "1M") == jan1
    feb1 = int(dt.datetime(2026, 2, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
    assert expected_next(start, "1M") == feb1
    assert period_start(start + 12345, "1y") == jan1
    y2027 = int(dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
    assert expected_next(start, "1y") == y2027


def test_weekly_boundary_is_monday_aligned():
    """1w 必须按周一（ISO 周）对齐，且与归档模块口径一致。"""
    import datetime as dt
    from app.sources.futures_klines import period_start as archive_period_start
    start = base_ts()  # 2026-01-05 是周一
    assert dt.datetime.fromtimestamp(start / 1000, dt.timezone.utc).weekday() == 0
    assert period_start(start, "1w") == start
    assert period_start(start + 3 * 86_400_000, "1w") == start
    assert expected_next(start, "1w") == start + 7 * 86_400_000
    # 与归档模块的周期对齐必须完全一致，否则完整性检测会误报时间戳异常。
    for offset in range(0, 10, 3):
        ts = start + offset * 86_400_000
        for interval in ("1m", "15m", "1h", "1d", "1w", "1M", "1y", "3d"):
            assert period_start(ts, interval) == archive_period_start(ts, interval), (
                interval, offset)


def test_empty_input_is_reported_not_crashed():
    report = analyze("BTCUSDT", "15m", [])
    assert report.count == 0
    assert report.detail == "无 K 线"
    assert not report.complete


def test_unknown_interval_is_reported():
    report = analyze("BTCUSDT", "7m", [row(base_ts())])
    assert "未知周期" in report.detail


@pytest.mark.parametrize("interval", ["1m", "5m", "15m", "1h", "4h", "1d", "1w"])
def test_all_common_intervals_detect_gap(interval):
    from app.kline_integrity import INTERVAL_MS
    step = INTERVAL_MS[interval]
    start = base_ts()
    bars = [row(start + i * step) for i in range(6)]
    bars += [row(start + (6 + 2) * step)]
    report = analyze("BTCUSDT", interval, bars, now_ts=start + 9 * step)
    assert report.missing_count == 2


def test_history_guard_scans_1m_by_default():
    """1m 必须被历史守卫扫描。

    历史实现只扫 5m/15m/1h，1m 的空洞永远不会入队修复（实测 BTCUSDT 1m 缺 894 根）。
    """
    from app.market_data.history_guard import DEFAULT_GUARD_INTERVALS, parse_intervals

    assert "1m" in DEFAULT_GUARD_INTERVALS
    assert parse_intervals("") == DEFAULT_GUARD_INTERVALS
    assert parse_intervals(None) == DEFAULT_GUARD_INTERVALS
    assert parse_intervals("5m, 15m") == ("5m", "15m")
    assert parse_intervals(" , ") == DEFAULT_GUARD_INTERVALS
