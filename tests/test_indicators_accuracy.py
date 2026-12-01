"""指标准确性：与独立参考实现（golden fixture）逐点比对。"""

from __future__ import annotations

import json
import math
import os

import pytest

from app.indicators.momentum import RSI
from app.indicators.trend import EMA, SMA
from app.indicators.types import Candle
from app.indicators.volatility import ATR, ATRPercent
from app.indicators.volume import RVOL, VolumeMA
from app.indicators.vwap import VWAP

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "indicator_golden.json")


@pytest.fixture(scope="module")
def golden() -> dict:
    with open(FIXTURE, encoding="utf-8") as fh:
        return json.load(fh)


def _candles(rows: list) -> list[Candle]:
    return [
        Candle(
            ts=int(r[0]),
            open=float(r[1]),
            high=float(r[2]),
            low=float(r[3]),
            close=float(r[4]),
            volume=float(r[5]),
        )
        for r in rows
    ]


def _build(key: str):
    name, _, arg = key.partition(":")
    if name == "sma":
        return SMA(int(arg))
    if name == "ema":
        return EMA(int(arg))
    if name == "rsi":
        return RSI(int(arg))
    if name == "atr":
        return ATR(int(arg))
    if name == "atr_pct":
        return ATRPercent(int(arg))
    if name == "volume_ma":
        return VolumeMA(int(arg))
    if name == "rvol":
        return RVOL(int(arg))
    if name == "vwap":
        return VWAP(mode=arg)
    raise KeyError(key)


def _assert_close(actual, expected, atol: float, rtol: float, where: str) -> None:
    if expected is None:
        assert actual is None, f"{where}: 期望 None，实际 {actual}"
        return
    assert actual is not None, f"{where}: 期望 {expected}，实际 None"
    assert not math.isnan(actual), f"{where}: 实际为 NaN"
    diff = abs(actual - expected)
    assert diff <= atol + rtol * abs(expected), (
        f"{where}: {actual!r} vs {expected!r}（差 {diff:.3e}）"
    )


def test_fixture_has_all_cases(golden):
    names = {case["name"] for case in golden["cases"]}
    assert {"micro", "trend_up", "trend_down", "range", "flat", "gap", "zero_volume",
            "volatile", "short", "cross_day"} <= names


@pytest.mark.parametrize("case_name", [
    "micro", "trend_up", "trend_down", "range", "flat", "gap",
    "zero_volume", "volatile", "short", "cross_day",
])
def test_matches_reference(golden, case_name):
    case = next(c for c in golden["cases"] if c["name"] == case_name)
    candles = _candles(case["candles"])
    atol = golden["tolerance"]["atol"]
    rtol = golden["tolerance"]["rtol"]

    for key, expected in case["expected"].items():
        indicator = _build(key)
        actual = indicator.warmup(candles)
        assert len(actual) == len(candles), f"{case_name}/{key}: 长度不一致"
        for i, (a, e) in enumerate(zip(actual, expected)):
            _assert_close(a, e, atol, rtol, f"{case_name}/{key}[{i}]")


def test_flat_market_rsi_is_neutral(golden):
    case = next(c for c in golden["cases"] if c["name"] == "flat")
    candles = _candles(case["candles"])
    values = [v for v in RSI(14).warmup(candles) if v is not None]
    assert values and all(abs(v - 50.0) < 1e-12 for v in values)


def test_zero_volume_vwap_is_none_until_traded(golden):
    case = next(c for c in golden["cases"] if c["name"] == "zero_volume")
    candles = _candles(case["candles"])
    values = VWAP(mode="day_utc").warmup(candles)
    # 首根若成交量为 0，则 VWAP 无定义
    if candles[0].volume == 0:
        assert values[0] is None
    assert any(v is not None for v in values)


def test_insufficient_history_returns_none(golden):
    case = next(c for c in golden["cases"] if c["name"] == "short")
    candles = _candles(case["candles"])
    assert all(v is None for v in SMA(200).warmup(candles))
    assert all(v is None for v in EMA(50).warmup(candles))
    assert all(v is None for v in RVOL(20).warmup(candles))


def test_atr_handles_gaps(golden):
    case = next(c for c in golden["cases"] if c["name"] == "gap")
    candles = _candles(case["candles"])
    values = ATR(14).warmup(candles)
    assert any(v is not None and v > 1.0 for v in values), "跳空应显著抬高 ATR"


def test_ema_seed_matches_sma_for_first_value(golden):
    case = next(c for c in golden["cases"] if c["name"] == "trend_up")
    candles = _candles(case["candles"])
    ema = EMA(21).warmup(candles)
    sma = SMA(21).warmup(candles)
    assert ema[20] == pytest.approx(sma[20], rel=1e-12, abs=1e-12)
