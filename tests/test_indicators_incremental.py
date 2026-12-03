"""增量一致性、幂等、历史修正与状态机行为。"""

from __future__ import annotations

import json
import os
from dataclasses import replace

import pytest

from app.indicators.cvd import CVD
from app.indicators.momentum import RSI
from app.indicators.trend import EMA, SMA
from app.indicators.types import Candle, OutOfOrderCandle
from app.indicators.volatility import ATR
from app.indicators.volume import RVOL, VolumeMA
from app.indicators.vwap import VWAP

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "indicator_golden.json")
INTERVAL = 900_000


def _candles(name: str) -> list[Candle]:
    with open(FIXTURE, encoding="utf-8") as fh:
        payload = json.load(fh)
    case = next(c for c in payload["cases"] if c["name"] == name)
    return [
        Candle(ts=int(r[0]), open=float(r[1]), high=float(r[2]), low=float(r[3]),
               close=float(r[4]), volume=float(r[5]))
        for r in case["candles"]
    ]


FACTORIES = {
    "sma20": lambda: SMA(20, interval_ms=INTERVAL),
    "ema9": lambda: EMA(9, interval_ms=INTERVAL),
    "ema50": lambda: EMA(50, interval_ms=INTERVAL),
    "rsi14": lambda: RSI(14, interval_ms=INTERVAL),
    "atr14": lambda: ATR(14, interval_ms=INTERVAL),
    "volume_ma20": lambda: VolumeMA(20, interval_ms=INTERVAL),
    "rvol20": lambda: RVOL(20, interval_ms=INTERVAL),
    "vwap_day": lambda: VWAP(mode="day_utc", interval_ms=INTERVAL),
}


@pytest.mark.parametrize("key", list(FACTORIES))
def test_batch_equals_incremental(key):
    candles = _candles("trend_up")
    batch = FACTORIES[key]().warmup(candles)

    incremental = FACTORIES[key]()
    values = []
    for candle in candles:
        values.append(incremental.update(candle, closed=True).value)

    assert len(values) == len(batch)
    for i, (a, b) in enumerate(zip(values, batch)):
        if a is None or b is None:
            assert a is b is None, f"{key}[{i}]: {a} vs {b}"
        else:
            assert abs(a - b) <= 1e-9 + 1e-12 * abs(b), f"{key}[{i}]: {a} vs {b}"


@pytest.mark.parametrize("key", list(FACTORIES))
def test_provisional_updates_do_not_accumulate(key):
    candles = _candles("trend_up")
    indicator = FACTORIES[key]()
    for candle in candles[:-1]:
        indicator.update(candle, closed=True)

    confirmed_len = len(indicator.get_series())
    confirmed_ts = indicator._confirmed_ts
    forming = candles[-1]

    values = [indicator.update(forming, closed=False).value for _ in range(100)]
    assert len(indicator.get_series()) == confirmed_len, "未收盘更新不得追加序列"
    assert indicator._confirmed_ts == confirmed_ts, "未收盘更新不得推进正式状态"
    assert all(v == values[0] for v in values), "重复未收盘更新必须稳定"


def test_close_without_provisional_is_correct():
    candles = _candles("trend_up")
    batch = EMA(21).warmup(candles)
    indicator = EMA(21)
    for candle in candles:
        indicator.update(candle, closed=True)  # 从未调用 closed=False
    assert abs(indicator.get_series()[-1] - batch[-1]) < 1e-9


def test_repeated_close_is_idempotent():
    candles = _candles("trend_up")
    indicator = EMA(21)
    for candle in candles:
        indicator.update(candle, closed=True)
    before = indicator.get_series()
    result = indicator.update(candles[-1], closed=True)
    assert result.committed is False
    assert indicator.get_series() == before


def test_last_bar_correction_recomputes_without_reinit():
    candles = _candles("trend_up")
    indicator = EMA(21)
    indicator.warmup(candles)

    fixed = Candle(ts=candles[-1].ts, open=candles[-1].open, high=candles[-1].high + 3,
                   low=candles[-1].low, close=candles[-1].close + 2.5,
                   volume=candles[-1].volume)
    result = indicator.update(fixed, closed=True)
    assert result.corrected is True

    expected = EMA(21).warmup(candles[:-1] + [fixed])
    assert abs(indicator.get_series()[-1] - expected[-1]) < 1e-9
    assert indicator.get_series()[:-1] == EMA(21).warmup(candles[:-1])


def test_deep_correction_replays_from_checkpoint():
    candles = _candles("trend_up")
    indicator = RSI(14)
    indicator.warmup(candles)
    before = indicator.get_series()[:50]

    modified = list(candles)
    target = modified[100]
    modified[100] = Candle(ts=target.ts, open=target.open, high=target.high,
                           low=target.low, close=target.close + 4.0, volume=target.volume)

    indicator.apply_correction(modified, 100)
    expected = RSI(14).warmup(modified)
    actual = indicator.get_series()
    assert len(actual) == len(expected)
    for i, (a, e) in enumerate(zip(actual, expected)):
        if e is None:
            assert a is None, f"[{i}] 期望 None，实际 {a}"
        else:
            assert abs(a - e) <= 1e-12 + 1e-12 * abs(e), f"[{i}] {a} vs {e}"
    assert indicator.get_series()[:50] == before, "修正点之前不得变化"


def test_out_of_order_raises():
    candles = _candles("trend_up")
    indicator = EMA(9)
    for candle in candles[:10]:
        indicator.update(candle, closed=True)
    with pytest.raises(OutOfOrderCandle):
        indicator.update(candles[3], closed=True)


def test_gap_sets_needs_backfill():
    candles = _candles("trend_up")
    indicator = EMA(9, interval_ms=INTERVAL)
    indicator.update(candles[0], closed=True)
    indicator.update(candles[1], closed=True)
    result = indicator.update(candles[5], closed=True)  # 跳过 2、3、4
    assert result.needs_backfill is True


def test_new_bar_without_close_is_flagged():
    candles = _candles("trend_up")
    indicator = EMA(9, interval_ms=INTERVAL)
    for candle in candles[:5]:
        indicator.update(candle, closed=True)
    indicator.update(candles[5], closed=False)
    result = indicator.update(candles[6], closed=False)
    assert result.unconfirmed_gap is True
    assert indicator._confirmed_ts == candles[4].ts, "上一根未确认时不得推进正式状态"


def test_reset_is_repeatable():
    candles = _candles("range")
    indicator = ATR(14)
    first = indicator.warmup(candles)
    second = indicator.warmup(candles)
    assert first == second
    indicator.reset()
    assert indicator.get_series() == []
    assert indicator.warmup(candles) == first


def test_parameter_change_changes_result():
    candles = _candles("range")
    assert EMA(9).warmup(candles) != EMA(21).warmup(candles)


def test_vwap_anchored_returns_none_before_anchor():
    candles = _candles("trend_up")
    anchor = candles[30].ts
    values = VWAP(mode="anchored", anchor_ts=anchor).warmup(candles)
    assert all(v is None for v in values[:30])
    assert values[30] is not None


# ---------------------------------------------------------------- CVD 纯函数状态

CVD_INTERVAL = 900_000


def _cvd_candles(count: int = 10) -> list[Candle]:
    """构造带 taker 列的 K 线：taker 在 60..100 之间循环，成交量为 100。"""
    candles: list[Candle] = []
    price = 2.0
    for i in range(count):
        taker = 60.0 + (i % 5) * 10.0
        volume = 100.0
        candles.append(
            Candle(
                ts=i * CVD_INTERVAL,
                open=price,
                high=price,
                low=price,
                close=price,
                volume=volume,
                quote_volume=volume * price,
                taker_buy_base=taker,
                taker_buy_quote=taker * price,
            )
        )
    return candles


@pytest.mark.parametrize("basis", ["base", "quote"])
def test_cvd_provisional_then_commit_equals_batch(basis):
    """逐根 provisional + commit 必须与一次性批量结果完全一致。"""
    candles = _cvd_candles(10)
    batch = CVD(basis).warmup(candles)

    indicator = CVD(basis)
    values = []
    for candle in candles:
        provisional = indicator.update(candle, closed=False)
        assert provisional.provisional is True
        assert provisional.committed is False
        committed = indicator.update(candle, closed=True)
        assert committed.committed is True
        values.append(committed.value)

    assert values == batch
    assert indicator.get_series() == batch
    if basis == "base":
        # 每根 delta 依次 +20/+40/+60/+80/+100，十根累计 600（旧实现会翻倍到 1200）。
        assert values[-1] == 600.0


def test_cvd_provisional_ticks_do_not_accumulate():
    """同一根 K 线的重复 tick 只派生，不推进正式状态。"""
    candles = _cvd_candles(10)
    indicator = CVD("base")
    for candle in candles[:-1]:
        indicator.update(candle, closed=True)
    assert indicator.get_series()[-1] == 500.0

    forming = candles[-1]
    tick = replace(forming, taker_buy_base=95.0)
    values = [indicator.update(tick, closed=False).value for _ in range(5)]
    assert all(v == values[0] for v in values)
    assert indicator.get_series()[-1] == 500.0, "tick 不得回写正式序列"
    assert indicator._confirmed_ts == candles[-2].ts, "tick 不得推进正式状态"

    final = indicator.update(forming, closed=True)
    assert final.committed is True
    assert final.value == 600.0


def test_cvd_last_tick_correction_equals_batch():
    """末根 tick 修正必须从 state_prev 重算，等于批量重算。"""
    candles = _cvd_candles(10)
    indicator = CVD("base")
    for candle in candles[:-1]:
        indicator.update(candle, closed=True)

    last = candles[-1]
    # 先收到一个 provisional tick，再收盘提交，最后又收到一个 tick 修正。
    indicator.update(replace(last, taker_buy_base=95.0), closed=False)
    assert indicator.update(last, closed=True).value == 600.0

    tick = replace(last, taker_buy_base=105.0)  # OHLCV 相同，taker 变化
    result = indicator.update(tick, closed=True)
    assert result.corrected is True
    assert result.value == 610.0
    expected = CVD("base").warmup(candles[:-1] + [tick])
    assert indicator.get_series() == expected


def test_cvd_taker_change_with_same_ohlcv_triggers_correction():
    """OHLCV 相同但 taker 变化必须走 corrected，而不是幂等短路。"""
    candles = _cvd_candles(10)
    indicator = CVD("base")
    indicator.warmup(candles)

    last = candles[-1]
    fixed = replace(last, taker_buy_base=last.taker_buy_base + 10.0)
    result = indicator.update(fixed, closed=True)
    assert result.corrected is True
    assert result.value == 620.0
    assert indicator.get_series() == CVD("base").warmup(candles[:-1] + [fixed])

    # 修正后的同一根完全一致时恢复幂等。
    repeated = indicator.update(fixed, closed=True)
    assert repeated.committed is False
    assert repeated.corrected is False


def test_cvd_apply_correction_resets_state_for_later_updates():
    """整段修正后必须同步 state，后续新 K 线继续从修正后的累计值推进。"""
    candles = _cvd_candles(6)
    indicator = CVD("base")
    indicator.warmup(candles)

    modified = list(candles)
    modified[3] = replace(modified[3], taker_buy_base=100.0)
    indicator.apply_correction(modified, 3)
    expected = CVD("base").warmup(modified)
    assert indicator.get_series() == expected
    assert indicator._state == expected[-1]

    extra = Candle(
        ts=6 * CVD_INTERVAL, open=2, high=2, low=2, close=2, volume=100,
        quote_volume=200, taker_buy_base=70, taker_buy_quote=140,
    )
    result = indicator.update(extra, closed=True)
    assert result.value == expected[-1] + 40.0


def test_cvd_same_bar_includes_taker_columns():
    """same_bar 必须比较 quote_volume / taker_buy_base / taker_buy_quote。"""
    candle = _cvd_candles(1)[0]
    assert candle.same_bar(replace(candle))
    assert candle.same_bar(replace(candle, open=3.0)) is False
    assert candle.same_bar(replace(candle, quote_volume=999.0)) is False
    assert candle.same_bar(replace(candle, taker_buy_base=0.0)) is False
    assert candle.same_bar(replace(candle, taker_buy_quote=0.0)) is False


def test_cvd_version_bumped():
    assert CVD.version == 2
