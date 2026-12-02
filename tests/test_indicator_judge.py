"""多周期指标判读测试。"""

from __future__ import annotations

from app.indicators.judge import (
    FramePlan,
    SHORT,
    LONG,
    evaluate_frame,
    judge_derivatives,
    judge_snapshot,
)
from app.indicators.types import Candle, SeriesResult


def _candles(last_close: float = 110.0, last_open: float = 100.0, count: int = 40) -> list[Candle]:
    out: list[Candle] = []
    for i in range(count):
        close = 100.0 + i * 0.2
        out.append(Candle(ts=1_700_000_000_000 + i * 60_000, open=close - 0.1, high=close + 0.5, low=close - 0.5, close=close, volume=10 + i))
    out[-1] = Candle(
        ts=out[-1].ts,
        open=last_open,
        high=max(last_open, last_close) + 1,
        low=min(last_open, last_close) - 1,
        close=last_close,
        volume=50,
    )
    return out


def _series(name: str, values: list[float | None], period: int | None = None) -> SeriesResult:
    params = {"period": period} if period is not None else {}
    return SeriesResult(
        name=name,
        params=params,
        version=1,
        times=list(range(len(values))),
        values=values,
    )


def _bullish_series(period: int | None = None) -> dict[str, SeriesResult]:
    values = [100.0] * 40
    cvd = [100.0] * 20 + [120.0] * 20
    return {
        "ema:9": _series("ema", values, 9),
        "ema:21": _series("ema", [95.0] * 40, 21),
        "ema:50": _series("ema", [90.0] * 40, 50),
        "rsi:14": _series("rsi", [55.0] * 40, 14),
        "vwap:day_utc": _series("vwap", [105.0] * 40),
        "rvol:20": _series("rvol", [2.0] * 40, 20),
        "cvd": _series("cvd", cvd),
    }


def test_evaluate_frame_counts_bullish_signals():
    plan = FramePlan("1h", "1H", "交易方向", "ema:9,21,50|rsi:14|vwap:day_utc|rvol:20|cvd")
    result = evaluate_frame(plan, _candles(), _bullish_series())
    assert result["error"] is None
    assert result["long"] == 5
    assert result["short"] == 0
    assert result["bias"] == LONG
    labels = {signal["id"] for signal in result["signals"]}
    assert {"ema", "rsi", "vwap", "rvol", "cvd"} <= labels


def test_evaluate_frame_counts_bearish_signals():
    plan = FramePlan("1h", "1H", "交易方向", "ema:9,21,50|rsi:14|vwap:day_utc|rvol:20|cvd")
    series = _bullish_series()
    series["ema:9"].values = [90.0] * 40
    series["ema:21"].values = [95.0] * 40
    series["ema:50"].values = [100.0] * 40
    series["rsi:14"].values = [45.0] * 40
    series["vwap:day_utc"].values = [120.0] * 40
    series["rvol:20"].values = [2.0] * 40
    series["cvd"].values = [120.0] * 20 + [100.0] * 20
    result = evaluate_frame(plan, _candles(last_close=90.0, last_open=100.0), series)
    assert result["short"] == 5
    assert result["long"] == 0
    assert result["bias"] == SHORT


def test_evaluate_frame_marks_low_volume_neutral():
    plan = FramePlan("1m", "1m", "精细入场", "ema:9|vwap:day_utc|rvol:20")
    series = _bullish_series()
    series["rvol:20"].values = [0.8] * 40
    result = evaluate_frame(plan, _candles(), series)
    rvol = next(signal for signal in result["signals"] if signal["id"] == "rvol")
    assert rvol["direction"] == "neutral"


def test_judge_derivatives_oi_price_up():
    derivatives = {
        "oi_points": [{"ts": 1, "oi": 100.0}, {"ts": 2, "oi": 103.0}],
        "funding": 0.0002,
        "liquidation": {"event_count": 0},
    }
    result = judge_derivatives(derivatives, price_change_pct=1.2)
    oi = next(signal for signal in result["signals"] if signal["id"] == "oi")
    assert oi["direction"] == LONG


def test_judge_derivatives_oi_price_down():
    derivatives = {
        "oi_points": [{"ts": 1, "oi": 100.0}, {"ts": 2, "oi": 103.0}],
        "funding": -0.0002,
        "liquidation": {"event_count": 0},
    }
    result = judge_derivatives(derivatives, price_change_pct=-1.2)
    oi = next(signal for signal in result["signals"] if signal["id"] == "oi")
    assert oi["direction"] == SHORT


def test_judge_snapshot_totals_and_disclaimer():
    plan = FramePlan("1h", "1H", "交易方向", "ema:9,21,50|rsi:14|vwap:day_utc|rvol:20|cvd")
    payload = judge_snapshot("BTCUSDT", [(plan, _candles(), _bullish_series())])
    assert payload["total"] == {"long": 5, "short": 0, "neutral": 0}
    assert payload["bias"] == LONG
    assert "不构成" in payload["disclaimer"]


def test_evaluate_frame_single_ema_is_directional():
    plan = FramePlan("1m", "1m", "精细入场", "ema:9")
    series = {"ema:9": _series("ema", [100.0] * 40, 9)}
    result = evaluate_frame(plan, _candles(), series)
    ema = next(signal for signal in result["signals"] if signal["id"] == "ema")
    assert ema["direction"] == LONG
    assert result["long"] == 1


def test_evaluate_frame_without_candles_reports_error():
    plan = FramePlan("1d", "1D", "宏观趋势", "sma:50,200")
    result = evaluate_frame(plan, [], {})
    assert result["error"] == "没有 K 线数据"
    assert result["long"] == 0
    assert result["short"] == 0
