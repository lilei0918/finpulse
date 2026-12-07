"""Map FinPulse display items/config onto explicit exchange identities."""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from .model import Instrument

# Existing config uses Binance-native symbols such as BTCUSDT / 1000PEPEUSDT.
_QUOTES = ("USDT", "USDC", "BUSD", "FDUSD", "BTC", "ETH")


def split_binance_symbol(symbol: str) -> tuple[str, str]:
    upper = symbol.upper()
    for quote in _QUOTES:
        if upper.endswith(quote) and len(upper) > len(quote):
            return upper[:-len(quote)], quote
    raise ValueError(f"cannot split Binance symbol: {symbol}")


def binance_instrument(symbol: str, *, market_type: str = "usdm_perp") -> Instrument:
    base, quote = split_binance_symbol(symbol)
    ccxt_symbol = f"{base}/{quote}" + (f":{quote}" if market_type == "usdm_perp" else "")
    return Instrument(
        exchange="binance", market_type=market_type, native_symbol=symbol.upper(),
        canonical_symbol=f"binance:{market_type}:{symbol.upper()}",
        base=base, quote=quote,
        settle=quote if market_type != "spot" else None,
        ccxt_symbol=ccxt_symbol, ccxt_exchange="binanceusdm" if market_type == "usdm_perp" else "binance",
        contract_size=1.0 if market_type == "usdm_perp" else None,
        linear=market_type == "usdm_perp",
    )


def okx_instrument(symbol: str, *, market_type: str = "okx_swap") -> Instrument:
    base = symbol[:-4] if symbol.upper().endswith("USDT") else symbol
    native = f"{base}-USDT-SWAP" if market_type == "okx_swap" else f"{base}-USDT"
    ccxt_symbol = f"{base}/USDT" + (":USDT" if market_type == "okx_swap" else "")
    return Instrument(
        exchange="okx", market_type=market_type, native_symbol=native,
        canonical_symbol=f"okx:{market_type}:{base}-USDT",
        base=base, quote="USDT", settle="USDT" if market_type == "okx_swap" else None,
        ccxt_symbol=ccxt_symbol, ccxt_exchange="okx",
        contract_size=None, linear=True,
    )


def instrument_for_source(symbol: str, source: str) -> Optional[Instrument]:
    """Best-effort mapping from a configured crypto display item."""
    upper = str(symbol or "").upper()
    if not upper:
        return None
    if source in ("binance_futures", "binance_perp", "binance_tradifi"):
        if source == "binance_tradifi":
            return None  # TradFi perps are not part of the crypto V2 cut-over.
        return binance_instrument(upper, market_type="usdm_perp")
    if source in ("binance_spot", "binance"):
        return binance_instrument(upper, market_type="spot")
    if source in ("okx", "okx_swap"):
        return okx_instrument(upper, market_type="okx_swap")
    return None


def instruments_for_items(items: Iterable[Any]) -> list[Instrument]:
    out: list[Instrument] = []
    seen: set[str] = set()
    for item in items:
        try:
            inst = instrument_for_source(getattr(item, "symbol", ""), getattr(item, "source", ""))
        except (ValueError, TypeError):
            inst = None
        if inst is not None and inst.identity not in seen:
            seen.add(inst.identity)
            out.append(inst)
    return out
