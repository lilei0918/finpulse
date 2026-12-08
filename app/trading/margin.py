"""Portfolio maintenance-margin aggregation helpers."""
from __future__ import annotations

from decimal import Decimal

from .liquidation import dec, pick_tier


def maintenance_for_position(qty_base: Decimal, mark: Decimal, mmr: Decimal) -> Decimal:
    return abs(qty_base) * mark * mmr


def aggregate_maintenance(positions: list[dict], tiers: dict[str, list[dict]],
                          marks: dict[str, Decimal]) -> dict:
    total = Decimal("0")
    missing = []
    rows = []
    for pos in positions:
        symbol = str(pos.get("symbol") or "")
        qty_base = dec(pos.get("qty_base") or pos.get("qty"))
        mark = marks.get(symbol) or dec(pos.get("mark_price") or 0)
        tier = pick_tier(tiers.get(symbol) or [], abs(qty_base))
        if mark <= 0 or tier is None:
            missing.append(symbol)
            continue
        mmr = dec(tier.get("mmr"))
        amount = maintenance_for_position(qty_base, mark, mmr)
        total += amount
        rows.append({"symbol": symbol, "mmr": str(mmr),
                     "maintenance_margin": str(amount)})
    return {"maintenance_margin": total, "positions": rows,
            "missing": missing, "complete": not missing}


def margin_ratio(maintenance: Decimal, equity: Decimal) -> Decimal | None:
    if equity <= 0:
        return None
    if maintenance == 0:
        return Decimal("0")
    return maintenance / equity
