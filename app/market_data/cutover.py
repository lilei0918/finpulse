"""Readiness gate for switching V2 realtime to authoritative/default.

The gate is deliberately conservative and reads durable shadow evidence; it never
flips a flag by itself.
"""
from __future__ import annotations

import time
from typing import Any

from .store import MarketDataV2Store

DEFAULT_MIN_COMPARED = 10_000
DEFAULT_SHADOW_HOURS = 168
DEFAULT_MAX_MISMATCH_RATE = 0.0001  # 1 bp of comparisons


def evaluate_quote_cutover(store: MarketDataV2Store, *,
                           hours: int = DEFAULT_SHADOW_HOURS,
                           min_compared: int = DEFAULT_MIN_COMPARED,
                           max_mismatch_rate: float = DEFAULT_MAX_MISMATCH_RATE) -> dict:
    rows = store.shadow_quote_series(hours=hours)
    compared = sum(int(r["compared"]) for r in rows)
    mismatched = sum(int(r["mismatched"]) for r in rows)
    now_hour = int(time.time() * 1000) // 3_600_000 * 3_600_000
    expected_hours = {now_hour - i * 3_600_000 for i in range(hours)}
    seen_hours = {int(r["hour_ts"]) for r in rows}
    hours_seen = len(seen_hours & expected_hours)
    missing_hours = len(expected_hours - seen_hours)
    latest_hour = max(seen_hours) if seen_hours else None
    latest_age_ms = (now_hour - latest_hour) if latest_hour is not None else None
    symbols = sorted({r["symbol"] for r in rows})
    avg_bps = (sum(float(r["sum_bps"]) for r in rows) / compared) if compared else None
    max_bps = max((float(r["max_bps"]) for r in rows), default=None)
    mismatch_rate = (mismatched / compared) if compared else None
    blockers: list[str] = []
    if hours_seen < hours:
        blockers.append(f"shadow coverage {hours_seen}h < required {hours}h")
    if missing_hours:
        blockers.append(f"shadow has {missing_hours} missing hourly buckets")
    if latest_age_ms is None or latest_age_ms > 2 * 3_600_000:
        blockers.append("shadow latest sample is older than 2h")
    if compared < min_compared:
        blockers.append(f"comparisons {compared} < required {min_compared}")
    if mismatch_rate is None or mismatch_rate > max_mismatch_rate:
        blockers.append(f"mismatch rate {mismatch_rate} > {max_mismatch_rate}")
    return {
        "ready": not blockers,
        "evaluated_at": int(time.time() * 1000),
        "window_hours": hours,
        "shadow_hours": hours_seen,
        "missing_hours": missing_hours,
        "latest_age_ms": latest_age_ms,
        "symbols": symbols,
        "compared": compared,
        "mismatched": mismatched,
        "mismatch_rate": round(mismatch_rate, 9) if mismatch_rate is not None else None,
        "avg_bps": round(avg_bps, 3) if avg_bps is not None else None,
        "max_bps": max_bps,
        "blockers": blockers,
        "requirements": {"min_compared": min_compared,
                         "max_mismatch_rate": max_mismatch_rate,
                         "shadow_hours": hours},
        "note": "This gate does not change MARKET_DATA_ENGINE or QUOTES flags.",
    }
