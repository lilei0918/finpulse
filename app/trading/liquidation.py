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


def estimate_cross_liquidation(entry: Decimal, qty_base: Decimal, equity: Decimal,
                               side: str, mmr: Decimal) -> Decimal | None:
    """One-position cross-margin estimate; excludes fees, funding and other positions."""
    if entry <= 0 or qty_base <= 0 or equity <= 0 or mmr < 0 or mmr >= 1:
        raise ValueError("invalid cross liquidation inputs")
    if side == "buy":
        numerator = entry * qty_base - equity
        denominator = qty_base * (Decimal("1") - mmr)
        price = numerator / denominator if denominator > 0 else Decimal("0")
        if price <= 0:
            return None  # equity covers the whole notional at this leverage
        return price
    price = (equity + entry * qty_base) / (qty_base * (Decimal("1") + mmr))
    return price if price > 0 else None


def estimate_cross_portfolio_shock(entry: Decimal, qty_base_signed: Decimal,
                                   equity: Decimal, other_maintenance: Decimal,
                                   mmr: Decimal) -> Decimal | None:
    """Liquidation price if only one symbol moves and all others are held constant.

    This is a portfolio-shock estimate, not a full simultaneous liquidation model.
    Fees and funding are excluded.
    """
    if entry <= 0 or qty_base_signed == 0 or equity <= 0 or other_maintenance < 0:
        raise ValueError("invalid portfolio shock inputs")
    if mmr < 0 or mmr >= 1:
        raise ValueError("invalid maintenance margin rate")
    q = abs(qty_base_signed)
    if qty_base_signed > 0:
        numerator = other_maintenance - equity + entry * q
        denominator = q * (Decimal("1") - mmr)
    else:
        numerator = equity + entry * q - other_maintenance
        denominator = q * (Decimal("1") + mmr)
    if denominator <= 0:
        return None
    price = numerator / denominator
    return price if price > 0 else None
