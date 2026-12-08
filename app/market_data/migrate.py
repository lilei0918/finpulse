"""One-time/idempotent migration of legacy derivative observations into V2.

V1 OI was collected from Binance openInterestHist at a fixed 5m period.  It is
copied as native sampled OI, never interpolated.  The legacy OI amount is stored as
contracts; V1 did not persist contract size, so base_quantity remains None.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Optional

from .model import FundingPoint, LiquidationEvent, OpenInterestPoint
from .store import MarketDataV2Store


def migrate_legacy_derivatives(path: Path, store: MarketDataV2Store, *,
                               dry_run: bool = True,
                               symbols: Optional[list[str]] = None) -> dict:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        selected = sorted(symbols or [row[0] for row in conn.execute(
            "SELECT DISTINCT symbol FROM oi_history").fetchall()])
        report = {"dry_run": dry_run, "path": str(path), "symbols": {}}
        for symbol in selected:
            oi_rows = conn.execute(
                "SELECT ts, oi, oi_value FROM oi_history WHERE symbol=? ORDER BY ts",
                (symbol,)).fetchall()
            funding_rows = conn.execute(
                "SELECT funding_time, rate, mark_price FROM funding_history "
                "WHERE symbol=? ORDER BY funding_time", (symbol,)).fetchall()
            liq_rows = conn.execute(
                "SELECT id, ts, side, price, qty, notional FROM liquidations "
                "WHERE symbol=? ORDER BY ts", (symbol,)).fetchall()
            item = {"oi": len(oi_rows), "funding": len(funding_rows),
                    "liquidations": len(liq_rows)}
            if not dry_run:
                points = [OpenInterestPoint(
                    ts=int(r[0]), amount=r[1], amount_unit="contracts",
                    value=r[2], value_currency="quote", interval="5m",
                    source="v1-migrated", native_sampling=True,
                ) for r in oi_rows]
                item["oi_written"] = store.write_oi(
                    "binance", "usdm_perp", symbol, "5m", points)
                funding = [FundingPoint(ts=int(r[0]), rate=r[1],
                                        mark_price=r[2], source="v1-migrated")
                           for r in funding_rows]
                item["funding_written"] = store.write_funding(
                    "binance", "usdm_perp", symbol, funding)
                events = [LiquidationEvent(
                    ts=int(r[1]), side=str(r[2]), price=r[3], quantity=r[4],
                    notional=r[5], source="v1-migrated", exchange_event_id=str(r[0]),
                ) for r in liq_rows]
                item["liquidations_written"] = store.write_liquidations(
                    "binance", "usdm_perp", symbol, events)
            report["symbols"][symbol] = item
        report["totals"] = {
            key: sum(v.get(key, 0) for v in report["symbols"].values())
            for key in ("oi", "funding", "liquidations", "oi_written",
                        "funding_written", "liquidations_written")
        }
        return report
    finally:
        conn.close()
