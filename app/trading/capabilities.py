"""Explicit exchange capability registry.

Features are advertised only after adapter/version validation; the UI must not
assume parity across exchanges.
"""
from __future__ import annotations

CAPABILITIES: dict[str, dict] = {
    "paper": {
        "exchange": "paper",
        "rest_order": True,
        "private_ws": False,
        "market": True,
        "limit": True,
        "edit_order": False,
        "cancel_all": True,
        "batch_order": False,
        "reduce_only": True,
        "post_only": False,
        "time_in_force": ["GTC"],
        "stop_loss": True,
        "take_profit": True,
        "trailing_stop": False,
        "native_trigger": False,
        "native_trailing": False,
        "margin_modes": ["cross", "isolated"],
        "position_modes": ["net"],
        "demo": True,
    },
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
        read_only = mode not in ("demo", "testnet", "paper")
        return {"exchange": exchange, "mode": mode, "supported": False,
                "read_only": read_only, "native_trigger": False,
                "rest_order": False, "edit_order": False,
                "cancel_all": False, "batch_order": False}
    base["mode"] = mode
    base["read_only"] = mode not in ("demo", "testnet", "paper")
    if base["read_only"]:
        for field in ("rest_order", "edit_order", "cancel_all", "batch_order",
                      "native_trigger", "native_trailing"):
            base[field] = False
    base["supported"] = True
    return base
