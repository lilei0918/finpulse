"""I1 指标性能基准与 Python/TypeScript 交叉校验。

用法：
    .venv/bin/python scripts/indicator_bench.py
需要先编译 TS 并生成导出：
    web/node_modules/.bin/tsc -p web/tsconfig.indicator-tests.json
    node web/scripts/dump-ts-series.cjs > /tmp/ts-indicators.json
"""

from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
import tracemalloc

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.indicators.momentum import RSI  # noqa: E402
from app.indicators.trend import EMA, SMA  # noqa: E402
from app.indicators.types import Candle  # noqa: E402
from app.indicators.volatility import ATR, ATRPercent  # noqa: E402
from app.indicators.volume import RVOL, VolumeMA  # noqa: E402
from app.indicators.vwap import VWAP  # noqa: E402

FIXTURE = os.path.join(ROOT, "tests", "fixtures", "indicator_golden.json")
TS_DUMP = "/tmp/ts-indicators.json"


def build(key: str):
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


def to_candles(rows) -> list[Candle]:
    return [
        Candle(ts=int(r[0]), open=float(r[1]), high=float(r[2]), low=float(r[3]),
               close=float(r[4]), volume=float(r[5]))
        for r in rows
    ]


def synthetic(n: int) -> list[Candle]:
    rng = np.random.default_rng(20261202)
    close = 100 + np.cumsum(rng.normal(0, 1.0, n))
    close = np.maximum(close, 0.01)
    open_ = np.concatenate([[close[0]], close[:-1]])
    span = np.maximum(np.abs(close - open_), 0.05)
    high = np.maximum(open_, close) + span * rng.uniform(0.1, 0.6, n)
    low = np.maximum(np.minimum(open_, close) - span * rng.uniform(0.1, 0.6, n), 0.01)
    volume = rng.integers(500, 2000, n).astype(float)
    base = 1_796_000_000_000
    return [
        Candle(ts=base + i * 900_000, open=float(open_[i]), high=float(high[i]),
               low=float(low[i]), close=float(close[i]), volume=float(volume[i]))
        for i in range(n)
    ]


def pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(p / 100 * len(ordered)))
    return ordered[idx]


def bench_python() -> dict:
    candles = synthetic(5000)
    specs = [
        ("sma", 20), ("sma", 50), ("ema", 9), ("ema", 21),
        ("rsi", 14), ("atr", 14), ("volume_ma", 20), ("vwap", None),
    ]

    def make(name: str, arg):
        return SMA(arg) if name == "sma" else EMA(arg) if name == "ema" else \
            RSI(arg) if name == "rsi" else ATR(arg) if name == "atr" else \
            VolumeMA(arg) if name == "volume_ma" else VWAP(mode="day_utc")

    batch = []
    for _ in range(15):
        t0 = time.perf_counter()
        for name, arg in specs:
            make(name, arg).warmup(candles)
        batch.append((time.perf_counter() - t0) * 1000)

    insts = [make(name, arg) for name, arg in specs]
    for inst in insts:
        inst.warmup(candles)
    inc = []
    for k in range(1, 201):
        last = candles[-1]
        candle = Candle(ts=last.ts + k * 900_000, open=last.open, high=last.high + 1,
                        low=last.low, close=last.close + (k % 7) - 3, volume=last.volume)
        t0 = time.perf_counter()
        for inst in insts:
            inst.update(candle, closed=True)
        inc.append((time.perf_counter() - t0) * 1000)

    param = []
    for r in range(10):
        t0 = time.perf_counter()
        EMA(21 + r % 5).warmup(candles)
        param.append((time.perf_counter() - t0) * 1000)

    corr_inst = EMA(21)
    corr_inst.warmup(candles)
    corr = []
    for r in range(10):
        modified = list(candles)
        target = modified[2500]
        modified[2500] = Candle(ts=target.ts, open=target.open, high=target.high,
                                low=target.low, close=target.close * (1 + 0.001 * (r + 1)),
                                volume=target.volume)
        t0 = time.perf_counter()
        corr_inst.apply_correction(modified, 2500)
        corr.append((time.perf_counter() - t0) * 1000)

    tracemalloc.start()
    for name, arg in specs:
        make(name, arg).warmup(candles)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    # 保留内存：4 张图 × 6 指标 × 5000 根全部留在内存
    retention_specs = [("ema", 9), ("ema", 21), ("rsi", 14), ("atr", 14),
                       ("volume_ma", 20), ("vwap", None)]
    tracemalloc.start()
    kept = []
    for _chart in range(4):
        for name, arg in retention_specs:
            kept.append(make(name, arg).warmup(candles))
    retained, _ = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    return {
        "language": "python",
        "bars": 5000,
        "timing": {
            "batch_ms": {"p50": statistics.median(batch), "p95": pct(batch, 95), "p99": pct(batch, 99),
                         "min": min(batch), "max": max(batch)},
            "incremental_ms": {"p50": statistics.median(inc), "p95": pct(inc, 95), "p99": pct(inc, 99),
                               "min": min(inc), "max": max(inc)},
            "param_change_ms": {"p50": statistics.median(param), "p95": pct(param, 95), "p99": pct(param, 99)},
            "correction_ms": {"p50": statistics.median(corr), "p95": pct(corr, 95), "p99": pct(corr, 99)},
        },
        "memory_peak_mb": peak / 1024 / 1024,
        "retained_mb": retained / 1024 / 1024,
        "retained_series": len(kept),
    }


def ensure_ts_dump() -> dict:
    if not os.path.exists(TS_DUMP):
        subprocess.run(["node", "web/scripts/dump-ts-series.cjs"], cwd=ROOT,
                       stdout=open(TS_DUMP, "w"), check=True)
    with open(TS_DUMP, encoding="utf-8") as fh:
        return json.load(fh)


def crosscheck(ts: dict) -> dict:
    with open(FIXTURE, encoding="utf-8") as fh:
        payload = json.load(fh)
    max_diff = 0.0
    worst = ""
    compared = 0
    for case in payload["cases"]:
        candles = to_candles(case["candles"])
        for key in case["expected"]:
            py = build(key).warmup(candles)
            other = ts["values"].get(f"{case['name']}|{key}")
            if other is None:
                continue
            for a, b in zip(py, other):
                if a is None or b is None:
                    assert a is b, f"{case['name']}/{key}: None 不一致"
                    continue
                diff = abs(a - b)
                compared += 1
                if diff > max_diff:
                    max_diff = diff
                    worst = f"{case['name']}/{key}"
    return {"compared_points": compared, "max_abs_diff": max_diff, "worst": worst}


def main() -> None:
    ts = ensure_ts_dump()
    report = {
        "python": bench_python(),
        "typescript": {k: ts[k] for k in ("timing", "heap_used_mb", "rss_mb", "retained_mb", "retained_series")},
        "crosscheck": crosscheck(ts),
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
