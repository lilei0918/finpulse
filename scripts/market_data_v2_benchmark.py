#!/usr/bin/env python3
"""Small, reproducible latency/memory benchmark for the V2 data path.

Network latency is environment-dependent; results are descriptive, not SLAs.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.market_data.ccxt_adapter import CcxtAdapter  # noqa: E402
from app.market_data.instruments import binance_instrument  # noqa: E402
from app.market_data.model import OpenInterestPoint  # noqa: E402
from app.market_data.store import MarketDataV2Store  # noqa: E402


async def timed(fn, repeat: int = 5):
    samples = []
    for _ in range(repeat):
        start = time.perf_counter()
        await fn()
        samples.append((time.perf_counter() - start) * 1000)
    return {"runs": len(samples), "median_ms": round(statistics.median(samples), 2),
            "min_ms": round(min(samples), 2), "max_ms": round(max(samples), 2)}


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("docs/market_data/benchmark.json"))
    args = parser.parse_args()
    adapter = CcxtAdapter()
    inst = binance_instrument("BTCUSDT")
    bars = await timed(lambda: adapter.fetch_bars(inst, "5m", limit=1500), repeat=3)
    oi = await timed(lambda: adapter.fetch_oi_history(inst, "5m", limit=500), repeat=3)
    funding = await timed(lambda: adapter.fetch_funding_history(inst, limit=500), repeat=3)
    ratios = await timed(lambda: adapter.fetch_ratio_history(
        inst, "global_account", "5m", limit=500), repeat=3)
    await adapter.close()

    store = MarketDataV2Store(Path("/tmp/finpulse-v2-benchmark.db"))
    points = [OpenInterestPoint(ts=i * 300_000, amount=100 + i, value=1000 + i)
              for i in range(5000)]
    store.write_oi("binance", "usdm_perp", "BTCUSDT", "5m", points)
    tracemalloc.start()
    read_start = time.perf_counter()
    rows = store.oi_series("binance", "usdm_perp", "BTCUSDT", "5m", 0, 5000)
    read_ms = (time.perf_counter() - read_start) * 1000
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    store.close()
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "runtime": sys.version.split()[0],
        "network": {"closed_5m_bars_1500_ms": bars,
                    "native_oi_500_ms": oi, "funding_500_ms": funding,
                    "long_short_500_ms": ratios},
        "sqlite": {"oi_rows": len(rows), "read_5000_ms": round(read_ms, 2),
                   "peak_python_kib": round(peak / 1024, 1)},
        "notes": ["Network numbers include internet and exchange latency.",
                  "Do not compare across networks without repeats."],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
