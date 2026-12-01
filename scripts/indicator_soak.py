"""指标计算长稳测试：固定回放，60s × 3 轮 + 300s × 1 轮。

只测纯计算（不含网络与渲染）：以 10Hz 推送新 K 线，记录单次耗时与内存增长。
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.indicators.momentum import RSI  # noqa: E402
from app.indicators.trend import EMA  # noqa: E402
from app.indicators.types import Candle  # noqa: E402
from app.indicators.volatility import ATR  # noqa: E402
from app.indicators.volume import RVOL, VolumeMA  # noqa: E402
from app.indicators.vwap import VWAP  # noqa: E402


def rss_mb() -> float:
    with open("/proc/self/statm", encoding="utf-8") as fh:
        pages = int(fh.read().split()[1])
    return pages * os.sysconf("SC_PAGE_SIZE") / 1024 / 1024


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


def run_round(seconds: int, bars: int = 5000) -> dict:
    candles = synthetic(bars)
    insts = [EMA(9), EMA(21), RSI(14), ATR(14), VolumeMA(20), RVOL(20), VWAP(mode="day_utc")]
    for inst in insts:
        inst.warmup(candles)

    rss_start = rss_mb()
    latencies: list[float] = []
    last = candles[-1]
    tick = 0
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        tick += 1
        candle = Candle(
            ts=last.ts + tick * 900_000,
            open=last.close,
            high=last.close + 1.5,
            low=last.close - 1.5,
            close=last.close + ((tick % 9) - 4) * 0.3,
            volume=800 + (tick % 500),
        )
        t0 = time.perf_counter()
        for inst in insts:
            inst.update(candle, closed=True)
        latencies.append((time.perf_counter() - t0) * 1000)
        # 每 256 根清理一次序列前缀，模拟真实窗口上限
        if tick % 256 == 0:
            for inst in insts:
                inst._series = inst._series[-6000:]
                inst._times = inst._times[-6000:]
        time.sleep(0.1)

    ordered = sorted(latencies)
    return {
        "seconds": seconds,
        "updates": len(latencies),
        "p50_ms": statistics.median(latencies),
        "p95_ms": ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))],
        "p99_ms": ordered[min(len(ordered) - 1, int(0.99 * len(ordered)))],
        "max_ms": max(latencies),
        "rss_start_mb": round(rss_start, 1),
        "rss_end_mb": round(rss_mb(), 1),
        "rss_growth_mb": round(rss_mb() - rss_start, 2),
    }


def main() -> None:
    out = {"rounds_60s": [], "rounds_300s": []}
    for _ in range(3):
        out["rounds_60s"].append(run_round(60))
    out["rounds_300s"].append(run_round(300))
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
