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


def audit_many(db, symbols: list[str], interval: str, *,
               market: str = "futures") -> dict:
    """Scan many local series for the health center; read-only."""
    items = []
    total_missing = 0
    for symbol in symbols:
        rows = db.load_bars(symbol, interval, market=market)
        if not rows:
            items.append({"symbol": symbol, "quality": "insufficient",
                          "count": 0, "missing_count": 0, "gaps": []})
            continue
        report = audit_kline_series(symbol, interval, rows, market=market,
                                    check_trailing=False)
        total_missing += int(report.get("missing_count") or 0)
        items.append({
            "symbol": symbol, "quality": report["quality"],
            "count": report["count"], "missing_count": report["missing_count"],
            "coverage_start": report.get("coverage_start"),
            "coverage_end": report.get("coverage_end"),
            "gaps": report.get("gaps", [])[:5],
        })
    return {"interval": interval, "market": market, "series": len(items),
            "total_missing": total_missing,
            "partial": sum(1 for item in items if item["quality"] == "partial"),
            "insufficient": sum(1 for item in items if item["quality"] == "insufficient"),
            "items": items}
