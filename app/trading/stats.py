"""Pure trade-statistics helpers (no I/O)."""
from __future__ import annotations

from decimal import Decimal
from typing import Iterable

from .models import dec


def realized_pnl(fills: Iterable[dict]) -> dict:
    """Average-cost round-trip PnL from fills.

    Fill qty is in exchange units (contracts for derivatives); contract_size
    converts to base quantity.  Fees are subtracted from realized PnL.
    """
    by_symbol: dict[str, dict] = {}
    closed: list[Decimal] = []
    fees_total = Decimal("0")
    for fill in sorted(fills, key=lambda f: int(f.get("ts") or 0)):
        symbol = str(fill.get("symbol") or "")
        qty = dec(fill.get("qty"))
        price = dec(fill.get("price"))
        contract = dec(fill.get("contract_size") or 1, "1")
        base_qty = qty * contract
        fee = abs(dec(fill.get("fee") or 0)) if fill.get("fee_currency") == "USDT" else Decimal("0")
        fees_total += fee
        slot = by_symbol.setdefault(symbol, {"qty": Decimal("0"), "avg": Decimal("0")})
        signed = base_qty if fill.get("side") == "buy" else -base_qty
        current = slot["qty"]
        if current == 0 or (current > 0) == (signed > 0):
            new_qty = current + signed
            if new_qty != 0:
                slot["avg"] = (abs(current) * slot["avg"] + abs(signed) * price) / abs(new_qty)
            slot["qty"] = new_qty
            continue
        closing = min(abs(current), abs(signed))
        direction = Decimal("1") if current > 0 else Decimal("-1")
        pnl = (price - slot["avg"]) * closing * direction
        closed.append(pnl)
        slot["qty"] = current + signed
        if slot["qty"] == 0:
            slot["avg"] = Decimal("0")
    wins = [p for p in closed if p > 0]
    losses = [p for p in closed if p < 0]
    gross_profit = sum(wins, Decimal("0"))
    gross_loss = abs(sum(losses, Decimal("0")))
    return {
        "realized_pnl": str(sum(closed, Decimal("0")) - fees_total),
        "gross_realized_pnl": str(sum(closed, Decimal("0"))),
        "closed_trades": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": (len(wins) / len(closed)) if closed else None,
        "gross_profit": str(gross_profit),
        "gross_loss": str(gross_loss),
        "profit_factor": (gross_profit / gross_loss) if gross_loss else None,
        "avg_win": str(gross_profit / len(wins)) if wins else None,
        "avg_loss": str(gross_loss / len(losses)) if losses else None,
        "fees_usdt": str(fees_total),
    }


def max_drawdown(values: Iterable[Decimal]) -> Decimal:
    peak = Decimal("0")
    worst = Decimal("0")
    for value in values:
        if value > peak:
            peak = value
        if peak > 0:
            worst = min(worst, (value - peak) / peak)
    return worst


def closed_legs(fills: Iterable[dict]) -> list[dict]:
    """Return closing-leg PnL events (fee on the closing leg included)."""
    by_symbol: dict[str, dict] = {}
    events: list[dict] = []
    for fill in sorted(fills, key=lambda f: int(f.get("ts") or 0)):
        symbol = str(fill.get("symbol") or "")
        qty = dec(fill.get("qty"))
        price = dec(fill.get("price"))
        contract = dec(fill.get("contract_size") or 1, "1")
        base_qty = qty * contract
        fee = abs(dec(fill.get("fee") or 0)) if fill.get("fee_currency") == "USDT" else Decimal("0")
        slot = by_symbol.setdefault(symbol, {"qty": Decimal("0"), "avg": Decimal("0")})
        signed = base_qty if fill.get("side") == "buy" else -base_qty
        current = slot["qty"]
        if current == 0 or (current > 0) == (signed > 0):
            new_qty = current + signed
            if new_qty != 0:
                slot["avg"] = (abs(current) * slot["avg"] + abs(signed) * price) / abs(new_qty)
            slot["qty"] = new_qty
            continue
        closing = min(abs(current), abs(signed))
        direction = Decimal("1") if current > 0 else Decimal("-1")
        pnl = (price - slot["avg"]) * closing * direction - fee
        events.append({"symbol": symbol, "ts": int(fill.get("ts") or 0),
                       "pnl": pnl, "local_id": fill.get("local_id"),
                       "exchange_fill_id": fill.get("exchange_fill_id")})
        slot["qty"] = current + signed
        if slot["qty"] == 0:
            slot["avg"] = Decimal("0")
    return events
