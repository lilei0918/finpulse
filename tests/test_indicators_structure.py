"""SMC 结构指标：Swing / BOS / CHoCH / FVG 与防未来数据验证。"""

from __future__ import annotations

import pytest

from app.indicators.structure import BOS, CHoCH, FVG, SwingHigh, SwingLow, fvg_events
from app.indicators.types import Candle

INTERVAL = 900_000


def _candles(closes: list[float], highs: list[float] | None = None,
             lows: list[float] | None = None) -> list[Candle]:
    highs = highs or [c + 1 for c in closes]
    lows = lows or [c - 1 for c in closes]
    return [
        Candle(ts=i * INTERVAL, open=closes[i], high=highs[i], low=lows[i],
               close=closes[i], volume=100.0)
        for i in range(len(closes))
    ]


def test_swing_high_confirmed_only_after_right_window():
    # 中间一根明显最高，右侧需要 2 根确认
    closes = [10, 10.5, 11, 15, 11.2, 11.1, 11.3, 11.4]
    candles = _candles(closes)
    indicator = SwingHigh(left=2, right=2)
    values = indicator.warmup(candles)
    # 确认点是 index 3 + right(2) = 5，之前必须为 None
    assert values[:5] == [None] * 5
    assert values[5] == pytest.approx(16.0)  # high = close + 1


def test_swing_low_detects_bottom():
    closes = [12, 11.5, 11, 8, 11.2, 11.4, 11.6, 11.8]
    candles = _candles(closes)
    values = SwingLow(left=2, right=2).warmup(candles)
    assert values[:5] == [None] * 5
    assert values[5] == pytest.approx(7.0)


def test_no_lookahead_prefix_equals_full_series():
    """逐根回放：任意前缀算出的最后值必须等于全量序列对应位置。"""
    closes = [10, 10.4, 10.9, 11.6, 11.1, 10.8, 11.4, 12.2, 11.7, 11.9, 12.8, 12.1]
    candles = _candles(closes)
    for factory in (lambda: SwingHigh(2, 2), lambda: SwingLow(2, 2), BOS, CHoCH, FVG):
        full = factory().warmup(candles)
        for i in range(len(candles)):
            prefix = factory().warmup(candles[: i + 1])
            assert prefix[-1] == full[i], f"{factory} 在 {i} 处出现未来数据"


def test_bos_emits_on_close_break_in_trend():
    # 上行：不断抬高的高点，最后一根收盘突破前高
    closes = [10, 10.6, 11.2, 11.9, 11.3, 11.5, 12.0, 12.6, 13.4]
    candles = _candles(closes)
    values = BOS(left=1, right=1).warmup(candles)
    assert any(v == 1.0 for v in values), "应出现多头 BOS"


def test_choch_emits_only_against_existing_trend():
    from app.indicators.structure import _structure_step

    # 已处于上行结构，最后一根跌破前低 → 结构转变
    state = ((), (), None, 10.0, 1)
    candle = Candle(ts=0, open=11, high=11.2, low=9.5, close=9.6, volume=1)
    _next, event = _structure_step(state, candle, 1, 1)
    assert event == -1

    # 同样情形下 BOS 不应触发（反向突破不属于 BOS）
    bos_values = BOS(left=1, right=1).warmup(_candles([10, 10.6, 11.2, 11.9, 11.3, 11.5, 12.0]))
    assert all(v != -1.0 for v in bos_values)


def test_choch_not_emitted_without_prior_trend():
    from app.indicators.structure import _structure_step

    # 趋势未定（trend=0）时跌破前低，只算首次突破，不算 CHoCH
    state = ((), (), None, 10.0, 0)
    candle = Candle(ts=0, open=11, high=11.2, low=9.5, close=9.6, volume=1)
    _next, event = _structure_step(state, candle, 1, 1)
    assert event == -1
    choch = CHoCH(left=1, right=1)
    value = choch._step(state, candle)[1]
    assert value is None, "没有既有趋势时不应报 CHoCH"


def test_fvg_bullish_and_bearish_detection():
    # 多头缺口：第 3 根低点高于第 1 根高点
    bull = [
        Candle(ts=0, open=10, high=10.2, low=9.8, close=10.1, volume=1),
        Candle(ts=INTERVAL, open=10.1, high=10.6, low=10.0, close=10.5, volume=1),
        Candle(ts=2 * INTERVAL, open=10.5, high=11.2, low=10.9, close=11.0, volume=1),
    ]
    values = FVG().warmup(bull)
    assert values[:2] == [None, None]
    assert values[2] == pytest.approx(0.7)

    bear = [
        Candle(ts=0, open=11, high=11.2, low=10.8, close=10.9, volume=1),
        Candle(ts=INTERVAL, open=10.9, high=11.0, low=10.4, close=10.5, volume=1),
        Candle(ts=2 * INTERVAL, open=10.5, high=10.6, low=10.0, close=10.1, volume=1),
    ]
    values = FVG().warmup(bear)
    assert values[2] == pytest.approx(-0.2)


def test_fvg_events_track_fill_ratio():
    candles = [
        Candle(ts=0, open=10, high=10.2, low=9.8, close=10.1, volume=1),
        Candle(ts=INTERVAL, open=10.1, high=10.6, low=10.0, close=10.5, volume=1),
        Candle(ts=2 * INTERVAL, open=10.5, high=11.2, low=10.9, close=11.0, volume=1),
        Candle(ts=3 * INTERVAL, open=11.0, high=11.1, low=10.55, close=10.7, volume=1),
    ]
    events = fvg_events(candles)
    assert len(events) == 1
    event = events[0]
    assert event["kind"] == "bullish"
    assert event["top"] == pytest.approx(10.9)
    assert event["bottom"] == pytest.approx(10.2)
    assert 0 < event["fill_ratio"] < 1
    assert event["filled"] is False


def test_insufficient_history_returns_none():
    candles = _candles([10, 10.5, 11])
    assert all(v is None for v in SwingHigh(5, 5).warmup(candles))
    assert all(v is None for v in BOS(5, 5).warmup(candles))
