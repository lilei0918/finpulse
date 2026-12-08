#!/usr/bin/env python3
"""Read-only-ish smoke checks for the local trading API.

Does not place or cancel exchange orders. Creates/cancels one local paper
conditional order to exercise the conditional API.
"""
from __future__ import annotations

import json
import sys
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"


def call(method: str, path: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode())


def main() -> int:
    status = call("GET", "/api/trading/v1/status")
    assert status["quality"] == "ok", status
    accounts = status.get("accounts") or []
    assert accounts, "no trading accounts configured"
    account_ids = {a["account_id"] for a in accounts}
    print("accounts", sorted(account_ids))

    portfolio = call("GET", "/api/trading/v1/portfolio")
    assert portfolio.get("totals", {}).get("total_equity") is not None
    print("portfolio", portfolio["totals"])

    preview = call("POST", "/api/trading/v1/risk-preview", {
        "account_id": "paper", "symbol": "BTC/USDT:USDT", "side": "buy",
        "type": "limit", "qty": "0.001", "price": "1", "leverage": "1"})
    assert preview.get("decision", {}).get("allowed") is True, preview
    print("preview ok", preview["decision"]["notional"])

    conditional = call("POST", "/api/trading/v1/conditional", {
        "account_id": "paper", "symbol": "BTC/USDT:USDT", "side": "buy",
        "type": "market", "qty": "0.001", "trigger_price": "999999",
        "direction": "above"})
    cid = conditional["conditional"]["id"]
    canceled = call("DELETE", f"/api/trading/v1/conditional/{cid}")
    assert canceled["conditional"]["status"] == "CANCELED", canceled
    print("conditional create/cancel ok", cid)

    depth = call("GET", "/api/trading/v1/market/okx-demo/depth?symbol=BTC%2FUSDT%3AUSDT&limit=5")
    print("depth", depth.get("quality"))
    chart = call("GET", "/api/trading/v1/chart?symbol=BTC%2FUSDT%3AUSDT")
    assert "positions" in chart and "orders" in chart
    print("chart snapshot ok")
    audit = call("GET", "/api/trading/v1/audit?limit=5")
    assert isinstance(audit.get("audit"), list)
    print("audit ok")
    print("TRADING SMOKE PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
