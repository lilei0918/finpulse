"""Liquidation price estimates using exchange maintenance-margin tiers."""
from __future__ import annotations

from decimal import Decimal


def pick_tier(tiers: list[dict], qty: Decimal) -> dict | None:
    for tier in tiers:
        try:
            if dec(tier.get("minSz")) <= qty <= dec(tier.get("maxSz")):
                return tier
        except Exception:  # noqa: BLE001
            continue
    return None


def dec(value, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:  # noqa: BLE001
        return Decimal(default)


def estimate_isolated_liquidation(entry: Decimal, qty_contracts: Decimal,
                                  contract_size: Decimal, leverage: Decimal,
                                  side: str, mmr: Decimal) -> Decimal:
    """Simple isolated-margin estimate; fees/funding excluded explicitly."""
    if entry <= 0 or qty_contracts <= 0 or leverage <= 0 or mmr < 0 or mmr >= 1:
        raise ValueError("invalid liquidation inputs")
    inv = Decimal("1") / leverage
    if side == "buy":
        return entry * (Decimal("1") - inv) / (Decimal("1") - mmr)
    return entry * (Decimal("1") + inv) / (Decimal("1") + mmr)
