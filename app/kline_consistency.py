"""聚合数据与原生数据的交叉校验。

为什么需要：同一根 15m 有两个来源——交易所原生 15m 与我们用 1m 聚合出来的 15m。
两者不一致说明「基础周期有缺失」或「某一边写错了」，而用户看到的正是聚合结果。
不校验就会出现：图上有 15m 的柱子，但它的成交量少了一半，且没人知道。
"""
from __future__ import annotations

from typing import Iterable, Optional

from .kline_integrity import INTERVAL_MS, expected_next
from .sources.futures_klines import aggregate_rows

#: OHLC 允许的相对误差（浮点累积 + 交易所四舍五入）。
PRICE_TOL = 1e-6
#: 成交量允许的相对误差；超过就算不一致。
VOLUME_TOL = 1e-4


def _f(value) -> Optional[float]:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _rel(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None:
        return None
    scale = max(abs(a), abs(b), 1e-12)
    return abs(a - b) / scale


def compare(native_rows: Iterable[list], source_rows: Iterable[list],
            interval: str, limit: int = 5, base_interval: str = "1m",
            now_ms: Optional[int] = None) -> dict:
    """把 1m 聚合成 interval，与原生逐桶对比。

    - `missing_in_agg`: 原生有、聚合没有 → 1m 缺了这段
    - `missing_in_native`: 聚合有、原生没有 → 原生数据缺（少见，通常是交易所补发）
    - `mismatch`: 两边都有但 OHLC/成交量对不上
    """
    native = {int(r[0]): r for r in native_rows}
    source = list(source_rows)
    agg = {int(r[0]): r for r in aggregate_rows(source, interval)}
    keys = sorted(set(native) | set(agg))

    step = INTERVAL_MS.get(interval, 60_000)
    base_step = INTERVAL_MS.get(base_interval, 60_000)
    need = max(1, step // base_step)
    now = int(now_ms if now_ms is not None else __import__("time").time() * 1000)
    # 每个桶里实际有多少根基周期 K 线
    base_count: dict[int, int] = {}
    for row in source:
        bucket = (int(row[0]) // step) * step
        base_count[bucket] = base_count.get(bucket, 0) + 1

    missing_in_agg: list[int] = []
    missing_in_native: list[int] = []
    mismatch: list[dict] = []
    unfinished: list[int] = []
    base_incomplete: list[int] = []
    checked = 0
    worst_price = 0.0
    worst_volume = 0.0

    for ts in keys:
        # 未走完的桶不能比：原生的末根是"进行中"的，聚合自然小一截。
        if expected_next(ts, interval) > now:
            unfinished.append(ts)
            continue
        # 基础周期本身不完整（1m 缺根）→ 无法判定谁错，单独归类。
        if base_count.get(ts, 0) < need:
            base_incomplete.append(ts)
            continue
        n = native.get(ts)
        a = agg.get(ts)
        if n is None:
            missing_in_native.append(ts)
            continue
        if a is None:
            missing_in_agg.append(ts)
            continue
        checked += 1
        price_dev = max(
            (_rel(_f(n[i]), _f(a[i])) or 0.0) for i in (1, 2, 3, 4)
        )
        vol_dev = _rel(_f(n[5]), _f(a[5])) or 0.0
        worst_price = max(worst_price, price_dev)
        worst_volume = max(worst_volume, vol_dev)
        if price_dev > PRICE_TOL or vol_dev > VOLUME_TOL:
            mismatch.append({
                "ts": ts,
                "price_dev": round(price_dev, 8),
                "volume_dev": round(vol_dev, 6),
                "native": {"open": _f(n[1]), "high": _f(n[2]), "low": _f(n[3]),
                           "close": _f(n[4]), "volume": _f(n[5])},
                "aggregated": {"open": _f(a[1]), "high": _f(a[2]), "low": _f(a[3]),
                               "close": _f(a[4]), "volume": _f(a[5])},
            })

    total = len(keys)
    consistent = checked - len(mismatch)
    return {
        "interval": interval,
        "buckets": total,
        "checked": checked,
        "consistent": consistent,
        "consistency": round(consistent / checked, 4) if checked else None,
        "missing_in_agg": len(missing_in_agg),
        "base_incomplete": len(base_incomplete),
        "unfinished": len(unfinished),
        "missing_in_native": len(missing_in_native),
        "mismatch": len(mismatch),
        "worst_price_dev": round(worst_price, 8),
        "worst_volume_dev": round(worst_volume, 6),
        # 基础周期不全时，聚合结果必须标记为不完整，不能装作正常。
        "source_incomplete": bool(missing_in_agg or mismatch or base_incomplete),
        "base_incomplete_examples": base_incomplete[:max(1, int(limit))],
        "samples": mismatch[:max(1, int(limit))],
        "missing_examples": missing_in_agg[:max(1, int(limit))],
    }
