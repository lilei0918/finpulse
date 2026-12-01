"""生成指标 Golden Fixture。

重要：本脚本**不导入** app.indicators，也不使用待测实现。
期望值来自独立参考实现：

- SMA / Volume MA / RVOL：numpy 滑窗均值（与实现的顺序累加不同）
- EMA：闭式加权和（不依赖递推）
- RSI / ATR：对每个下标从头重算的 O(n^2) 暴力实现（与增量状态机无关）
- VWAP：按 session 分组的 numpy cumsum

运行：
    .venv/bin/python scripts/gen_indicator_fixture.py
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone

import numpy as np

INTERVAL_MS = 900_000  # 15m
OUT = os.path.join(os.path.dirname(__file__), "..", "tests", "fixtures", "indicator_golden.json")

SMA_PERIODS = [5, 20, 50, 200]
EMA_PERIODS = [9, 21, 50]
RSI_PERIOD = 14
ATR_PERIOD = 14
VOLUME_MA_PERIOD = 20
RVOL_PERIOD = 20


# ------------------------------------------------------------------ 参考实现


def ref_sma(values: np.ndarray, period: int) -> list[float | None]:
    out: list[float | None] = []
    for i in range(len(values)):
        if i + 1 < period:
            out.append(None)
        else:
            out.append(float(np.mean(values[i + 1 - period : i + 1])))
    return out


def ref_ema(values: np.ndarray, period: int) -> list[float | None]:
    """闭式：ema_t = (1-k)^m * seed + Σ k(1-k)^(t-i) close_i。"""
    k = 2.0 / (period + 1.0)
    out: list[float | None] = []
    seed_index = period - 1
    seed = float(np.mean(values[:period])) if len(values) >= period else None
    for i in range(len(values)):
        if i < seed_index:
            out.append(None)
            continue
        m = i - seed_index
        value = (1.0 - k) ** m * float(seed)
        for j in range(seed_index + 1, i + 1):
            value += k * (1.0 - k) ** (i - j) * float(values[j])
        out.append(value)
    return out


def _rsi_value(gains: np.ndarray, losses: np.ndarray, index: int, period: int) -> float:
    avg_gain = float(np.mean(gains[:period]))
    avg_loss = float(np.mean(losses[:period]))
    for j in range(period, index):
        avg_gain = (avg_gain * (period - 1) + float(gains[j])) / period
        avg_loss = (avg_loss * (period - 1) + float(losses[j])) / period
    if avg_loss == 0.0 and avg_gain == 0.0:
        return 50.0
    if avg_loss == 0.0:
        return 100.0
    if avg_gain == 0.0:
        return 0.0
    return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


def ref_rsi(closes: np.ndarray, period: int) -> list[float | None]:
    deltas = np.diff(closes)
    gains = np.where(deltas > 0, deltas, 0.0)
    losses = np.where(deltas < 0, -deltas, 0.0)
    out: list[float | None] = []
    for i in range(len(closes)):
        if i < period:
            out.append(None)
        else:
            out.append(_rsi_value(gains, losses, i, period))
    return out


def ref_atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int) -> list[float | None]:
    tr = np.empty(len(close))
    tr[0] = high[0] - low[0]
    for i in range(1, len(close)):
        tr[i] = max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1]))
    out: list[float | None] = []
    for i in range(len(close)):
        if i + 1 < period:
            out.append(None)
            continue
        avg = float(np.mean(tr[:period]))
        for j in range(period, i + 1):
            avg = (avg * (period - 1) + float(tr[j])) / period
        out.append(avg)
    return out


def ref_atr_pct(high, low, close, period) -> list[float | None]:
    atr = ref_atr(high, low, close, period)
    return [None if a is None or c == 0 else a / c * 100.0 for a, c in zip(atr, close)]


def ref_vwap(ts: np.ndarray, high, low, close, volume) -> list[float | None]:
    hlc3 = (high + low + close) / 3.0
    day = (ts // 86_400_000)
    out: list[float | None] = []
    cum_pv = 0.0
    cum_v = 0.0
    current = None
    for i in range(len(ts)):
        if day[i] != current:
            current = day[i]
            cum_pv = 0.0
            cum_v = 0.0
        vol = float(volume[i]) if volume[i] > 0 else 0.0
        cum_pv += float(hlc3[i]) * vol
        cum_v += vol
        out.append(cum_pv / cum_v if cum_v > 0 else None)
    return out


def ref_rvol(volume: np.ndarray, period: int) -> list[float | None]:
    out: list[float | None] = []
    for i in range(len(volume)):
        if i < period:
            out.append(None)
            continue
        window = volume[i - period : i]
        avg = float(np.mean(window))
        out.append(float(volume[i]) / avg if avg > 0 else None)
    return out


# ------------------------------------------------------------------ 行情生成


def make_series(kind: str, n: int, seed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    start = 1_796_000_000_000 - (1_796_000_000_000 % INTERVAL_MS)
    ts = np.array([start + i * INTERVAL_MS for i in range(n)], dtype=np.int64)

    if kind == "trend_up":
        close = 100 + np.cumsum(rng.normal(0.35, 0.8, n))
        volume = rng.integers(800, 1600, n).astype(float)
    elif kind == "trend_down":
        close = 300 - np.cumsum(rng.normal(0.3, 0.9, n))
        volume = rng.integers(700, 1500, n).astype(float)
    elif kind in {"range", "short", "cross_day"}:
        close = 150 + 6 * np.sin(np.arange(n) / 7.0) + rng.normal(0, 0.7, n)
        volume = rng.integers(500, 2000, n).astype(float)
    elif kind == "flat":
        close = np.full(n, 42.0)
        volume = np.full(n, 1000.0)
    elif kind == "gap":
        close = 200 + np.cumsum(rng.normal(0, 0.6, n))
        for i in range(20, n, 17):
            close[i:] += 4.5
        volume = rng.integers(600, 1800, n).astype(float)
    elif kind == "zero_volume":
        close = 80 + np.cumsum(rng.normal(0.05, 0.5, n))
        volume = rng.integers(100, 900, n).astype(float)
        volume[::9] = 0.0
    elif kind == "volatile":
        close = 500 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
        volume = rng.integers(200, 5000, n).astype(float)
    elif kind == "micro":
        close = np.array([10.0, 11.0, 10.5, 12.0, 11.5, 13.0, 12.5, 14.0])
        volume = np.array([100.0, 200.0, 150.0, 300.0, 250.0, 400.0, 350.0, 500.0])
    else:
        raise ValueError(kind)

    close = np.maximum(close, 0.01)
    open_ = np.concatenate([[close[0]], close[:-1]])
    span = np.maximum(np.abs(close - open_), 0.05)
    high = np.maximum(open_, close) + span * rng.uniform(0.1, 0.6, n)
    low = np.minimum(open_, close) - span * rng.uniform(0.1, 0.6, n)
    low = np.maximum(low, 0.01)
    return ts, open_, high, low, close, volume


def build_case(kind: str, n: int, seed: int, interval_ms: int = INTERVAL_MS) -> dict:
    ts, open_, high, low, close, volume = make_series(kind, n, seed)
    candles = [
        [int(ts[i]), round(float(open_[i]), 6), round(float(high[i]), 6),
         round(float(low[i]), 6), round(float(close[i]), 6), round(float(volume[i]), 6)]
        for i in range(n)
    ]

    # 参考值必须基于写入 fixture 的同一份数值计算，否则会引入舍入差异
    rows = np.array(candles, dtype=float)
    ts_r = rows[:, 0].astype(np.int64)
    open_r, high_r, low_r, close_r, volume_r = (rows[:, i] for i in range(1, 6))

    expected: dict[str, list] = {}
    for period in SMA_PERIODS:
        expected[f"sma:{period}"] = ref_sma(close_r, period)
    for period in EMA_PERIODS:
        expected[f"ema:{period}"] = ref_ema(close_r, period)
    expected[f"rsi:{RSI_PERIOD}"] = ref_rsi(close_r, RSI_PERIOD)
    expected[f"atr:{ATR_PERIOD}"] = ref_atr(high_r, low_r, close_r, ATR_PERIOD)
    expected[f"atr_pct:{ATR_PERIOD}"] = ref_atr_pct(high_r, low_r, close_r, ATR_PERIOD)
    expected[f"volume_ma:{VOLUME_MA_PERIOD}"] = ref_sma(volume_r, VOLUME_MA_PERIOD)
    expected["vwap:day_utc"] = ref_vwap(ts_r, high_r, low_r, close_r, volume_r)
    expected[f"rvol:{RVOL_PERIOD}"] = ref_rvol(volume_r, RVOL_PERIOD)

    rounded = {
        key: [None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), 10) for v in values]
        for key, values in expected.items()
    }
    return {"name": kind, "interval_ms": interval_ms, "candles": candles, "expected": rounded}


def main() -> None:
    cases = [
        build_case("micro", 8, 7),
        build_case("trend_up", 240, 11),
        build_case("trend_down", 240, 12),
        build_case("range", 240, 13),
        build_case("flat", 120, 14),
        build_case("gap", 240, 15),
        build_case("zero_volume", 240, 16),
        build_case("volatile", 240, 17),
        build_case("short", 10, 18),
        build_case("cross_day", 200, 19),
    ]
    payload = {
        "version": 1,
        "generated_by": "scripts/gen_indicator_fixture.py（独立 numpy 参考实现）",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "tolerance": {"atol": 1e-8, "rtol": 1e-9},
        "cases": cases,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
    size = os.path.getsize(OUT)
    print(f"wrote {OUT} ({size/1024:.1f} KB, {len(cases)} cases)")


if __name__ == "__main__":
    main()
