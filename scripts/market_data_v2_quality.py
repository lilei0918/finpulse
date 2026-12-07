#!/usr/bin/env python3
"""Snapshot the V1/V2 data stores for the migration and quality reports.

Read-only.  Does not repair or delete anything.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.derivatives import DerivativeStore  # noqa: E402
from app.kline_db import KlineStore  # noqa: E402
from app.kline_integrity import analyze  # noqa: E402
from app.market_data.store import MarketDataV2Store  # noqa: E402


def main() -> int:
    kline = KlineStore()
    try:
        with sqlite3.connect(kline.path) as conn:
            rows = conn.execute(
                "SELECT market, interval, COUNT(*), MIN(ts), MAX(ts) "
                "FROM bars GROUP BY market, interval ORDER BY market, interval").fetchall()
        symbols = {}
        for symbol in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
            for market in ("futures", "spot"):
                for interval in ("5m", "15m", "1h", "4h", "1d"):
                    bars = kline.load_bars(symbol, interval, market=market)
                    if not bars:
                        continue
                    report = analyze(symbol, interval, list(bars.values()),
                                     check_trailing=False)
                    symbols[f"{market}:{symbol}:{interval}"] = {
                        "count": len(bars), "gaps": report.missing_count,
                        "quality": "ok" if report.complete else "partial",
                        "coverage_start": report.coverage_start,
                        "coverage_end": report.coverage_end,
                    }
        v1 = {"path": str(kline.path), "size_mb": round(kline.path.stat().st_size / 1024 / 1024, 2),
              "series": [{"market": r[0], "interval": r[1], "count": r[2],
                          "coverage_start": r[3], "coverage_end": r[4]} for r in rows],
              "audited_series": symbols}
    finally:
        kline.close()

    derivative = DerivativeStore()
    try:
        dv1 = derivative.stats()
    finally:
        derivative.close()

    v2 = MarketDataV2Store()
    try:
        dv2 = v2.stats()
        with sqlite3.connect(v2.path) as conn:
            oi = conn.execute(
                "SELECT exchange, market_type, symbol, interval, COUNT(*), MIN(ts), MAX(ts) "
                "FROM oi_points GROUP BY exchange, market_type, symbol, interval").fetchall()
        dv2["series"] = [{"exchange": r[0], "market_type": r[1], "symbol": r[2],
                          "interval": r[3], "count": r[4], "coverage_start": r[5],
                          "coverage_end": r[6]} for r in oi]
    finally:
        v2.close()

    base = Path.home() / ".local/share/finpulse"
    backups = sorted((base / "backups").glob("marketdata-v1-*")) if (base / "backups").exists() else []
    report = {"v1_kline": v1, "v1_derivatives": dv1, "v2": dv2,
              "backup_dir": str(backups[-1]) if backups else None,
              "notes": ["V1 is still the active engine.",
                        "V2 tables are additive and isolated by source/units.",
                        "No data was deleted or migrated by this report."]}
    out = ROOT / "docs/market_data/quality_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
