"""T1 微测：五分钟历史扫描 vs 单向推进。

预填 6 分钟、单标的 500 次/秒（2ms 一笔），从 360000ms 起逐笔调用：
- old：复刻 app/store.py 基线里的线性扫描；
- new：调用修改后的 SnapshotStore.update_tick（或 _update_five_minute）。

结果写入 build/t1/t1-store.json。
"""
from __future__ import annotations

import asyncio
import json
import math
import time
from collections import deque
from pathlib import Path
from unittest.mock import patch

from app.config import AppConfig, DisplayItem
from app.models import Tick
from app.store import SnapshotStore

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build" / "t1" / "t1-store.json"


def pct(values: list[float], p: float) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    idx = max(0, min(len(ordered) - 1, math.ceil(p / 100 * len(ordered)) - 1))
    return ordered[idx]


def summary_us(values: list[float]) -> dict:
    return {
        "count": len(values),
        "p50": round(pct(values, 50) or 0, 3),
        "p95": round(pct(values, 95) or 0, 3),
        "min": round(min(values), 3) if values else None,
        "max": round(max(values), 3) if values else None,
    }


def make_config() -> AppConfig:
    return AppConfig(items={
        "BTCUSDT.PERP": DisplayItem(
            "BTCUSDT.PERP", "BTC", "crypto", "binance_futures", "BTCUSDT",
        ),
    })


def make_store() -> SnapshotStore:
    return SnapshotStore(make_config())


def old_update(store: SnapshotStore, tick: Tick, ts: int) -> None:
    """基线 _update_five_minute 的逐行复刻，用于对照。"""
    price = tick.price
    if price is None or price <= 0:
        return
    hist = store._price_history.setdefault(tick.key, deque())
    hist.append((ts, float(price)))
    cutoff = ts - 360_000
    while hist and hist[0][0] < cutoff:
        hist.popleft()
    five_ago = ts - 300_000
    base = None
    for sample_ts, sample_price in hist:
        if sample_ts <= five_ago:
            base = (sample_ts, sample_price)
        else:
            break
    if base is not None and 300_000 <= ts - base[0] <= 330_000 and base[1] > 0:
        tick.extra["change_5m"] = (float(price) / base[1] - 1) * 100


def seed_old(store: SnapshotStore, key: str, step_ms: int) -> None:
    store._price_history[key] = deque(
        (ts, 100.0) for ts in range(0, 360_000, step_ms)
    )


def seed_new(store: SnapshotStore, key: str, step_ms: int) -> None:
    samples = [(ts, 100.0) for ts in range(0, 360_000, step_ms)]
    store._price_history[key] = samples
    # 兼容 T1 实现：新代码用 list + head/base 指针。
    if hasattr(store, "_price_head"):
        store._price_head[key] = 0
    if hasattr(store, "_price_base_index"):
        # 第一次更新时 five_ago=60000ms，最后一个 <= 60000 的样本在 60000。
        store._price_base_index[key] = max(0, 60_000 // step_ms)
    if hasattr(store, "_price_last_ts"):
        store._price_last_ts[key] = samples[-1][0]


def run_old(step_ms: int, count: int) -> dict:
    store = make_store()
    key = "BTCUSDT.PERP"
    seed_old(store, key, step_ms)
    durations: list[float] = []
    changes: list[float | None] = []
    start_ts = 360_000
    for i in range(count):
        ts = start_ts + i * step_ms
        tick = Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                    market="crypto", price=100.0 + i * 0.01)
        t0 = time.perf_counter()
        old_update(store, tick, ts)
        durations.append((time.perf_counter() - t0) * 1e6)
        changes.append(tick.extra.get("change_5m"))
    return {"timing_us": summary_us(durations), "changes": changes}


def run_new(step_ms: int, count: int) -> dict:
    store = make_store()
    key = "BTCUSDT.PERP"
    seed_new(store, key, step_ms)
    durations: list[float] = []
    changes: list[float | None] = []
    start_ts = 360_000
    clock = [start_ts]
    with patch("app.store.now_ms", lambda: clock[0]):
        for i in range(count):
            clock[0] = start_ts + i * step_ms
            tick = Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                        market="crypto", price=100.0 + i * 0.01)
            t0 = time.perf_counter()
            store.update_tick(tick)
            durations.append((time.perf_counter() - t0) * 1e6)
            changes.append(store._ticks[key].extra.get("change_5m"))
    return {"timing_us": summary_us(durations), "changes": changes}


class OldStore(SnapshotStore):
    """用于事件循环对照的旧实现子类。"""

    def __init__(self) -> None:
        super().__init__(make_config())
        self._old_history: dict[str, deque[tuple[int, float]]] = {}

    def _update_five_minute(self, tick: Tick, ts: int) -> None:
        price = tick.price
        if price is None or price <= 0:
            return
        hist = self._old_history.setdefault(tick.key, deque())
        hist.append((ts, float(price)))
        cutoff = ts - 360_000
        while hist and hist[0][0] < cutoff:
            hist.popleft()
        five_ago = ts - 300_000
        base = None
        for sample_ts, sample_price in hist:
            if sample_ts <= five_ago:
                base = (sample_ts, sample_price)
            else:
                break
        if base is not None and 300_000 <= ts - base[0] <= 330_000 and base[1] > 0:
            tick.extra["change_5m"] = (float(price) / base[1] - 1) * 100


async def event_loop_bench(store: SnapshotStore, prefill: bool, rate: float,
                           seconds: float) -> dict:
    import asyncio

    key = "BTCUSDT.PERP"
    if prefill:
        if isinstance(store, OldStore):
            store._old_history[key] = deque(
                (ts, 100.0) for ts in range(0, 360_000, 2)
            )
        else:
            seed_new(store, key, 2)
    clock = [360_000]
    delays: list[float] = []
    stop = asyncio.Event()

    async def monitor() -> None:
        loop = asyncio.get_running_loop()
        expected = loop.time() + 0.01
        while not stop.is_set():
            await asyncio.sleep(max(0.0, expected - loop.time()))
            now = loop.time()
            delays.append(max(0.0, (now - expected) * 1000))
            expected += 0.01
            if expected < now:
                expected = now + 0.01

    async def drive() -> None:
        loop = asyncio.get_running_loop()
        interval = 1.0 / rate
        next_at = loop.time()
        n = int(rate * seconds)
        with patch("app.store.now_ms", lambda: clock[0]):
            for i in range(n):
                clock[0] += 2
                store.update_tick(Tick(
                    key=key, source="binance_futures", symbol="BTCUSDT",
                    market="crypto", price=100.0 + i * 0.001,
                ))
                next_at += interval
                await asyncio.sleep(max(0.0, next_at - loop.time()))

    monitor_task = asyncio.create_task(monitor())
    try:
        await drive()
    finally:
        stop.set()
        monitor_task.cancel()
        await asyncio.gather(monitor_task, return_exceptions=True)
    return summary_us(delays)


def differential(events: int = 2000) -> dict:
    """随机间隔/同毫秒/长断流下，逐笔对照旧实现。"""
    import random
    rng = random.Random(20261129)
    key = "BTCUSDT.PERP"
    old_store = make_store()
    new_store = make_store()
    seed_old(old_store, key, 2)
    seed_new(new_store, key, 2)
    old_tick = Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                    market="crypto", price=100.0)
    ts = 360_000
    clock = [ts]
    mismatches = []
    with patch("app.store.now_ms", lambda: clock[0]):
        for i in range(events):
            delta = rng.choice([0, 1, 2, 2, 2, 500, 1_000, 400_000])
            ts += delta
            clock[0] = ts
            price = 100.0 + i * 0.01
            old_tick.price = price
            old_update(old_store, old_tick, ts)
            new_store.update_tick(Tick(
                key=key, source="binance_futures", symbol="BTCUSDT",
                market="crypto", price=price,
            ))
            old_value = old_tick.extra.get("change_5m")
            new_value = new_store._ticks[key].extra.get("change_5m")
            if old_value != new_value:
                mismatches.append({
                    "i": i, "ts": ts, "delta": delta,
                    "old": old_value, "new": new_value,
                })
                if len(mismatches) >= 10:
                    break
    return {
        "events": events,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "new_history_len": len(new_store._price_history[key]),
    }


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    step_ms = 2
    count = 101
    old = run_old(step_ms, count)
    new = run_new(step_ms, count)
    mismatches = [
        {"i": i, "old": old["changes"][i], "new": new["changes"][i]}
        for i in range(count) if old["changes"][i] != new["changes"][i]
    ]
    diff = differential()
    old_loop = asyncio.run(event_loop_bench(OldStore(), True, 500.0, 5.0))
    new_loop = asyncio.run(event_loop_bench(make_store(), True, 500.0, 5.0))
    result = {
        "input": {
            "prefill_ms": 360_000,
            "step_ms": step_ms,
            "events_per_second": 1000 / step_ms,
            "calls": count,
            "price_start": 100.0,
            "price_step": 0.01,
        },
        "old": old["timing_us"],
        "new_update_tick": new["timing_us"],
        "speedup_p50": round(old["timing_us"]["p50"] / new["timing_us"]["p50"], 2),
        "speedup_p95": round(old["timing_us"]["p95"] / new["timing_us"]["p95"], 2),
        "reduction_p95_pct": round((1 - new["timing_us"]["p95"] / old["timing_us"]["p95"]) * 100, 2),
        "mismatches": mismatches[:10],
        "mismatch_count": len(mismatches),
        "differential": diff,
        "event_loop_500s_prefilled_6m": {
            "old": old_loop,
            "new": new_loop,
            "p95_reduction_pct": round(
                (1 - new_loop["p95"] / old_loop["p95"]) * 100, 2
            ) if old_loop["p95"] else None,
        },
    }
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
