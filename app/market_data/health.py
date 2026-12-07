"""Market Data Health Center calculations.

Every detector reports facts; it never repairs data or fabricates samples.
"""
from __future__ import annotations

import time
from typing import Any, Iterable, Optional

from ..kline_integrity import INTERVAL_MS
from .capabilities import capability_for
from .model import Bar

DEFAULT_MAX_AGE_MS = {
    "5m": 15 * 60_000, "15m": 45 * 60_000, "30m": 90 * 60_000,
    "1h": 3 * 3_600_000, "2h": 6 * 3_600_000, "4h": 12 * 3_600_000,
    "1d": 2 * 86_400_000,
}


def _ts(rows: Iterable[dict]) -> list[int]:
    return sorted(int(r["ts"]) for r in rows if r.get("ts") is not None)


def oi_health(rows: list[dict], interval: str, *, now_ms: Optional[int] = None) -> dict:
    now = now_ms or int(time.time() * 1000)
    step = INTERVAL_MS.get(interval)
    stamps = _ts(rows)
    duplicates = len(stamps) - len(set(stamps))
    gaps = []
    if step and stamps:
        for prev, current in zip(stamps, stamps[1:]):
            if current - prev > step * 1.5:
                gaps.append({"start": prev + step, "end": current - step,
                             "missing": max(0, (current - prev) // step - 1)})
    latest = stamps[-1] if stamps else None
    age = now - latest if latest is not None else None
    max_age = DEFAULT_MAX_AGE_MS.get(interval)
    stale = age is not None and max_age is not None and age > max_age
    expected = 0
    if step and stamps:
        expected = max(0, (stamps[-1] - stamps[0]) // step + 1)
    return {
        "data_type": "open_interest",
        "interval": interval,
        "count": len(stamps),
        "expected_count": expected,
        "completeness": round(len(set(stamps)) / expected, 6) if expected else None,
        "duplicates": duplicates,
        "gaps": gaps[:50],
        "gap_count": len(gaps),
        "latest_ts": latest,
        "latest_age_ms": age,
        "stale": stale,
        "quality": ("ok" if stamps and not gaps and not stale and duplicates == 0
                    else "partial" if stamps else "insufficient"),
        "native_sampling": True,
        "note": "OI is sampled at native exchange periods; values are never summed or interpolated.",
    }


def bars_health(bars: list[Bar], interval: str, *, now_ms: Optional[int] = None) -> dict:
    now = now_ms or int(time.time() * 1000)
    step = INTERVAL_MS.get(interval)
    stamps = sorted(b.ts for b in bars)
    gaps = []
    if step and stamps:
        for prev, current in zip(stamps, stamps[1:]):
            if current - prev > step * 1.5:
                gaps.append({"start": prev + step, "end": current - step,
                             "missing": max(0, (current - prev) // step - 1)})
    latest = stamps[-1] if stamps else None
    age = now - latest if latest is not None else None
    max_age = DEFAULT_MAX_AGE_MS.get(interval)
    expected = max(0, (stamps[-1] - stamps[0]) // step + 1) if step and stamps else 0
    return {
        "data_type": "ohlcv", "interval": interval, "count": len(stamps),
        "expected_count": expected,
        "completeness": round(len(set(stamps)) / expected, 6) if expected else None,
        "duplicates": len(stamps) - len(set(stamps)),
        "gaps": gaps[:50], "gap_count": len(gaps),
        "latest_ts": latest, "latest_age_ms": age,
        "stale": bool(max_age and age is not None and age > max_age),
        "quality": "ok" if stamps and not gaps else "partial" if stamps else "insufficient",
        "synthetic": any(b.synthetic for b in bars),
    }


def capability_health(exchange: str, market_type: str) -> dict:
    cap = capability_for(exchange, market_type)
    return {
        "exchange": exchange, "market_type": market_type,
        "oi_native_history": cap.rest_oi_history,
        "oi_history_days": cap.oi_history_days,
        "oi_intervals": list(cap.oi_intervals),
        "liquidation": {"ws": cap.liquidation_ws, "history": cap.liquidation_history},
        "rest_ohlcv": cap.rest_ohlcv,
        "notes": cap.notes,
    }


def health_center_payload(engine, instruments: Iterable[Any]) -> dict:
    """Build a payload for the permanent health center without network I/O."""
    items = []
    for inst in instruments:
        cap = capability_health(inst.exchange, inst.market_type)
        oi = []
        if inst.is_perp and cap["oi_native_history"]:
            interval = cap["oi_intervals"][0] if cap["oi_intervals"] else "5m"
            rows = engine.store.oi_series(inst.exchange, inst.market_type,
                                           inst.native_symbol, interval, 0, 20000)
            oi = oi_health(rows, interval)
        items.append({**cap, "identity": inst.identity,
                      "symbol": inst.native_symbol, "oi_health": oi,
                      "funding_points": len(engine.store.funding_series(
                          inst.exchange, inst.market_type, inst.native_symbol, 1))})
    return {"server_ts": int(time.time() * 1000), "items": items}
