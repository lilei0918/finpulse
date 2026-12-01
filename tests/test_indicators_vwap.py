"""VWAP 标准差带与交易时段测试。"""

from __future__ import annotations

import math

import pytest

from app.indicators.types import Candle
from app.indicators.vwap import VWAP, session_start_ms

DAY_MS = 86_400_000


def _candle(ts: int, close: float, volume: float = 1.0, high: float | None = None, low: float | None = None) -> Candle:
    return Candle(
        ts=ts,
        open=close,
        high=high if high is not None else close,
        low=low if low is not None else close,
        close=close,
        volume=volume,
    )


def test_session_start_ms_day_utc():
    ts = 1_704_067_200_000  # 2024-01-01 00:00:00 UTC
    assert session_start_ms(ts, "day_utc") == 1_704_067_200_000
    assert session_start_ms(ts + DAY_MS // 2, "day_utc") == 1_704_067_200_000


def test_session_start_ms_us_market():
    # 2024-01-02 14:30 UTC = 2024-01-02 09:30 America/New_York (EST, UTC-5)
    ts = 1_704_205_800_000
    start = session_start_ms(ts, "session", market="us")
    assert start is not None
    assert start == ts
    # 同一交易时段内
    assert session_start_ms(ts + 3_600_000, "session", market="us") == start
    # 收盘后
    assert session_start_ms(ts + 7 * 3_600_000, "session", market="us") is None
    # 周末
    saturday = 1_704_470_400_000  # 2024-01-06 00:00 UTC (Sat)
    assert session_start_ms(saturday + 14 * 3_600_000 + 30 * 60_000, "session", market="us") is None


def test_session_start_ms_hk_market():
    # 2024-01-02 01:30 UTC = 09:30 Asia/Hong_Kong (UTC+8)
    ts = 1_704_159_000_000
    start = session_start_ms(ts, "session", market="hk")
    assert start is not None
    assert start == ts
    # 午休期间
    lunch = ts + 3 * 3_600_000
    assert session_start_ms(lunch, "session", market="hk") is None
    # 下午盘 13:00 HKT = 05:00 UTC
    afternoon = ts + 3.5 * 3_600_000
    assert session_start_ms(afternoon, "session", market="hk") == ts + 3.5 * 3_600_000


def test_session_fallback_without_market_or_sessions():
    vwap = VWAP(mode="session")
    assert vwap.session_fallback is True
    ts = 1_704_067_200_000
    assert session_start_ms(ts, "session") == ts  # 回退 day_utc


def test_vwap_bands_are_symmetric_and_widen():
    candles = [_candle(1_704_067_200_000 + i * 60_000, 100.0 + i, volume=1.0) for i in range(30)]
    vwap = VWAP(mode="day_utc", output="vwap").warmup(candles)
    upper1 = VWAP(mode="day_utc", output="upper_1").warmup(candles)
    lower1 = VWAP(mode="day_utc", output="lower_1").warmup(candles)
    upper2 = VWAP(mode="day_utc", output="upper_2").warmup(candles)
    lower2 = VWAP(mode="day_utc", output="lower_2").warmup(candles)

    for i in range(len(candles)):
        if vwap[i] is None:
            continue
        assert upper1[i] >= vwap[i] >= lower1[i]
        assert upper2[i] >= upper1[i]
        assert lower2[i] <= lower1[i]
        # 标准差带关于 VWAP 对称
        assert math.isclose(upper1[i] - vwap[i], vwap[i] - lower1[i], rel_tol=1e-12)
        assert math.isclose(upper2[i] - vwap[i], vwap[i] - lower2[i], rel_tol=1e-12)


def test_vwap_band_zero_volume_is_none():
    candles = [_candle(1_704_067_200_000 + i * 60_000, 100.0, volume=0.0) for i in range(10)]
    values = VWAP(mode="day_utc", output="upper_1").warmup(candles)
    assert all(v is None for v in values)


def test_vwap_band_resets_on_session_boundary():
    # 跨 UTC 日边界，session 重置，标准差带应从 0 开始重新累计
    ts = 1_704_067_200_000  # UTC 00:00
    candles = [
        _candle(ts - 60_000, 100.0, volume=1.0, high=102.0, low=99.0),
        _candle(ts, 101.0, volume=1.0, high=103.0, low=100.0),
        _candle(ts + 60_000, 102.0, volume=1.0, high=104.0, low=101.0),
    ]
    upper1 = VWAP(mode="day_utc", output="upper_1").warmup(candles)
    # 第一根属于前一天，第二根开始为新 session，新 session 内只有一根时 std=0
    assert upper1[0] is not None
    assert upper1[1] is not None
    assert upper1[2] is not None
    # session 内只有一根 K 线时 band 与 vwap 重合
    assert math.isclose(upper1[1], VWAP(mode="day_utc").warmup(candles)[1], rel_tol=1e-12)


def test_vwap_version_bump():
    assert VWAP.version == 2
