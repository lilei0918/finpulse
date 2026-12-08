"""Explicit exchange capability registry.

Features are advertised only after adapter/version validation; the UI must not
assume parity across exchanges.
"""
from __future__ import annotations

CAPABILITIES: dict[str, dict] = {
    "okx": {
        "exchange": "okx",
        "rest_order": True,
        "private_ws": True,
        "market": True,
        "limit": True,
        "edit_order": True,
        "cancel_all": True,
        "batch_order": True,
        "reduce_only": True,
        "post_only": True,
        "time_in_force": ["GTC", "IOC", "FOK"],
        "stop_loss": True,
        "take_profit": True,
        "trailing_stop": True,
        "native_trigger": True,
        "native_trailing": True,
        "margin_modes": ["cross", "isolated"],
        "position_modes": ["net", "long_short"],
        "demo": True,
    },
    "binanceusdm": {
        "exchange": "binance",
        "rest_order": True,
        "private_ws": True,
        "market": True,
        "limit": True,
        "edit_order": True,
        "cancel_all": True,
        "batch_order": True,
        "reduce_only": True,
        "post_only": True,
        "time_in_force": ["GTC", "IOC", "FOK"],
        "stop_loss": True,
        "take_profit": True,
        "trailing_stop": False,
        "native_trigger": False,
        "native_trailing": False,
        "margin_modes": ["cross", "isolated"],
        "position_modes": ["net", "long_short"],
        "demo": True,
    },
}


def capabilities_for(exchange: str, mode: str = "demo") -> dict:
    key = "binanceusdm" if exchange in ("binance", "binanceusdm") else exchange
    base = dict(CAPABILITIES.get(key, {}))
    if not base:
        return {"exchange": exchange, "supported": False}
    base["mode"] = mode
    base["read_only"] = mode not in ("demo", "testnet")
    if base["read_only"]:
        for field in ("rest_order", "edit_order", "cancel_all", "batch_order",
                      "native_trigger", "native_trailing"):
            base[field] = False
    base["supported"] = True
    return base
