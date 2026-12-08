"""History coverage audit and explicit repair helpers.

The audit scans the whole local series, not just its max timestamp, and reports
internal gaps independently from the unclosed tail.
"""
from __future__ import annotations

from typing import Any

from ..kline_integrity import analyze


def audit_kline_series(symbol: str, interval: str, rows: dict[int, list], *,
                       market: str = "futures", check_trailing: bool = True) -> dict:
    report = analyze(symbol, interval, list(rows.values()), check_trailing=check_trailing)
    payload = report.to_dict()
    payload.update({
        "market": market,
        "quality": "ok" if report.complete else "partial",
        "source": "kline-store",
        "gaps": [[int(a), int(b)] for a, b in report.gaps[:200]],
    })
    return payload


def first_repair_gap(rows: dict[int, list], interval: str) -> list[int] | None:
    """Return the first internal closed gap for an explicit repair request."""
    report = analyze("", interval, list(rows.values()), check_trailing=False)
    return [int(report.gaps[0][0]), int(report.gaps[0][1])] if report.gaps else None
