"""VWAP 标准差带与交易时段测试。"""

from __future__ import annotations

import math

import pytest

from app.indicators.engine import IndicatorEngine, IndicatorSpec
from app.indicators.registry import REGISTRY
from app.indicators.types import Candle, SeriesIdentity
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


# ---------------------------------------------------------------- registry 参数接线

def test_registry_vwap_exposes_anchor_and_sessions_params():
    entry = REGISTRY["vwap"]
    params = {p.name: p for p in entry.params}
    assert params["anchor_ts"].type == "int"
    assert params["anchor_ts"].default is None
    assert params["anchor_ts"].minimum == 0
    assert params["sessions"].type == "sessions"
    assert params["sessions"].default is None
    payload = {p["name"]: p for p in entry.to_dict()["params"]}
    assert {"anchor_ts", "sessions"} <= set(payload)
    assert payload["sessions"]["type"] == "sessions"


def test_registry_build_passes_anchor_ts_to_anchored_vwap():
    candles = [_candle(1_704_067_200_000 + i * 60_000, 100.0 + i) for i in range(60)]
    anchor = candles[30].ts
    indicator = REGISTRY["vwap"].build({"mode": "anchored", "anchor_ts": float(anchor)})
    assert indicator.anchor_ts == anchor, "anchor_ts 必须透传到 VWAP 实例"
    values = indicator.warmup(candles)
    assert all(v is None for v in values[:30])
    assert values[30] is not None and values[-1] is not None


def test_engine_anchored_vwap_with_anchor_is_non_empty():
    engine = IndicatorEngine()
    identity = SeriesIdentity(
        exchange="binance",
        market_type="crypto_perp",
        instrument_id="BTCUSDT",
        timeframe="15m",
        data_source="binance-contract",
    )
    candles = [
        _candle(1_704_067_200_000 + i * 900_000, 100.0 + i, volume=1.0 + (i % 5))
        for i in range(240)
    ]
    result = engine.series(
        identity,
        [IndicatorSpec("vwap", {"mode": "anchored", "anchor_ts": candles[120].ts})],
        candles,
    )
    vwap = list(result.values())[0]
    assert vwap.values[0] is None
    assert vwap.values[120] is not None, "带合法 anchor_ts 必须返回非空值"
    assert vwap.values[-1] is not None
    # 锚点前无数据属于部分覆盖，不得报 ok。
    assert vwap.quality == "partial"


def test_engine_anchored_vwap_without_anchor_is_insufficient():
    engine = IndicatorEngine()
    identity = SeriesIdentity(
        exchange="binance",
        market_type="crypto_perp",
        instrument_id="BTCUSDT",
        timeframe="15m",
        data_source="binance-contract",
    )
    candles = [_candle(1_704_067_200_000 + i * 900_000, 100.0 + i) for i in range(60)]
    result = engine.series(identity, [IndicatorSpec("vwap", {"mode": "anchored"})], candles)
    vwap = list(result.values())[0]
    assert vwap.quality == "insufficient", "缺 anchor_ts 不得报 ok"
    assert "anchor_ts" in vwap.detail
    assert all(v is None for v in vwap.values)


def test_registry_build_session_with_explicit_sessions():
    ts = 1_704_067_200_000  # UTC 00:00
    candles = [_candle(ts + i * 60_000, 100.0, volume=1.0) for i in range(120)]
    indicator = REGISTRY["vwap"].build({"mode": "session", "sessions": ((0, 60),)})
    assert indicator.session_fallback is False
    values = indicator.warmup(candles)
    assert values[0] is not None and values[59] is not None
    assert all(v is None for v in values[60:]), "时段外不得输出值"


def test_registry_build_session_without_market_falls_back():
    indicator = REGISTRY["vwap"].build({"mode": "session"})
    assert indicator.session_fallback is True


def test_registry_rejects_invalid_vwap_params():
    with pytest.raises(ValueError):
        REGISTRY["vwap"].build({"mode": "anchored", "anchor_ts": -1})
    with pytest.raises(ValueError):
        REGISTRY["vwap"].build({"mode": "nope"})
    with pytest.raises(ValueError):
        REGISTRY["vwap"].build({"output": "nope"})
    with pytest.raises(ValueError):
        REGISTRY["vwap"].build({"mode": "session", "sessions": [[60, 60]]})
    with pytest.raises(ValueError):
        REGISTRY["vwap"].build({"mode": "session", "sessions": [[0, 1441]]})
    with pytest.raises(ValueError):
        REGISTRY["vwap"].build({"mode": "session", "sessions": "570-960"})
    with pytest.raises(ValueError):
        VWAP(mode="anchored", anchor_ts=-5)
