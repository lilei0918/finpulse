"""指标事件引擎测试。"""

from app.indicators.events import EventEngine, snapshot_state, _cross_up, _cross_down
from app.indicators.trend import EMA
from app.indicators.types import Candle, SeriesResult


def _candles(closes: list[float]) -> list[Candle]:
    return [
        Candle(ts=i, open=c, high=c, low=c, close=c, volume=1)
        for i, c in enumerate(closes)
    ]


def _series(name: str, values: list[float | None], params: dict | None = None) -> SeriesResult:
    return SeriesResult(
        name=name,
        params=params or {},
        version=1,
        times=list(range(len(values))),
        values=values,
    )


def test_cross_helpers():
    assert _cross_up([1, 2], [2, 1])
    assert not _cross_up([1, 1.5], [2, 1.6])
    assert _cross_down([2, 1], [1, 2])


def test_ema_cross_event():
    engine = EventEngine()
    candles = _candles([100] * 30)
    ema9 = EMA(9).warmup(candles)
    ema21 = EMA(21).warmup(candles)
    series = {
        "ema:9": _series("ema", ema9, {"period": 9}),
        "ema:21": _series("ema", ema21, {"period": 21}),
    }
    # 横盘无事件
    events = engine.detect("BTCUSDT", "15m", candles, series, {}, 900_000)
    assert not any(e.event_type.startswith("EMA_CROSS") for e in events)


def test_ema_cross_up_synthetic():
    engine = EventEngine()
    # 构造让 fast 从下方穿越 slow 的序列
    fast = [10.0] * 9 + [10.5, 11.0]
    slow = [11.0] * 9 + [10.8, 10.9]
    candles = _candles([10.0] * 11)
    series = {
        "ema:9": _series("ema", fast, {"period": 9}),
        "ema:21": _series("ema", slow, {"period": 21}),
    }
    events = engine.detect("BTCUSDT", "15m", candles, series, {}, 900_000)
    assert any(e.event_type == "EMA_CROSS_UP" for e in events)


def test_cooldown_dedup():
    engine = EventEngine()
    fast = [10.0] * 9 + [10.5, 11.0]
    slow = [11.0] * 9 + [10.8, 10.9]
    candles = _candles([10.0] * 11)
    series = {
        "ema:9": _series("ema", fast, {"period": 9}),
        "ema:21": _series("ema", slow, {"period": 21}),
    }
    e1 = engine.detect("BTCUSDT", "15m", candles, series, {}, 900_000)
    e2 = engine.detect("BTCUSDT", "15m", candles, series, {}, 900_000)
    assert len(e1) == 1
    assert len(e2) == 0, "同一事件在冷却期内应被去重"


def test_snapshot_state():
    candles = _candles([100] * 30)
    ema9 = EMA(9).warmup(candles)
    ema21 = EMA(21).warmup(candles)
    series = {
        "ema:9": _series("ema", ema9, {"period": 9}),
        "ema:21": _series("ema", ema21, {"period": 21}),
    }
    state = snapshot_state(series, candles, {})
    assert state["trend_state"] == "neutral"
    assert state["data_quality"] == "ok"
