"""生成 app/market_data/data/instruments_snapshot.json（三家公共接口，只读）。

用法：.venv313/bin/python scripts/fetch_instruments_snapshot.py
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx

TARGETS = ["BTC", "ETH", "SOL", "HYPE"]
OUT = Path(__file__).resolve().parents[1] / "app/market_data/data/instruments_snapshot.json"


async def binance(c: httpx.AsyncClient) -> dict:
    r = await c.get("https://fapi.binance.com/fapi/v1/exchangeInfo", timeout=30)
    r.raise_for_status()
    out = {}
    for s in r.json()["symbols"]:
        if s.get("contractType") != "PERPETUAL":
            continue
        if s.get("baseAsset") not in TARGETS or s.get("quoteAsset") != "USDT":
            continue
        filt = {f["filterType"]: f for f in s["filters"]}
        out[s["symbol"]] = {
            "base": s["baseAsset"], "quote": s["quoteAsset"],
            "settle": s.get("marginAsset") or s["quoteAsset"],
            "tick": filt.get("PRICE_FILTER", {}).get("tickSize"),
            "lot": filt.get("LOT_SIZE", {}).get("stepSize"),
            "contract_size": 1.0,      # USDⓈ-M 永续：1 张 = 1 base
            "status": s.get("status"),
        }
    return out


async def okx(c: httpx.AsyncClient) -> dict:
    r = await c.get("https://www.okx.com/api/v5/public/instruments",
                    params={"instType": "SWAP"}, timeout=30)
    r.raise_for_status()
    out = {}
    for s in r.json()["data"]:
        if not s["instId"].endswith("-USDT-SWAP"):
            continue
        base = s["instId"].split("-")[0]
        if base not in TARGETS:
            continue
        out[s["instId"]] = {
            "base": base, "quote": "USDT", "settle": s.get("settleCcy"),
            "tick": s.get("tickSz"), "lot": s.get("lotSz"),
            "contract_size": float(s.get("ctVal") or 0),   # 1 张 = ctVal 个 base
            "ct_val_ccy": s.get("ctValCcy"),
            "status": s.get("state"),
        }
    return out


async def hyperliquid(c: httpx.AsyncClient) -> dict:
    r = await c.post("https://api.hyperliquid.xyz/info", json={"type": "meta"}, timeout=30)
    r.raise_for_status()
    out = {}
    for u in r.json().get("universe", []):
        if u["name"] not in TARGETS:
            continue
        out[u["name"]] = {
            "base": u["name"], "quote": "USD", "settle": "USDC",
            "sz_decimals": u.get("szDecimals"), "max_leverage": u.get("maxLeverage"),
            "contract_size": 1.0,
            "status": "delisted" if u.get("isDelisted") else "trading",
        }
    return out


async def main() -> None:
    async with httpx.AsyncClient(follow_redirects=True) as c:
        venues = {}
        for name, fn in (("binance_usdm", binance), ("okx_swap", okx),
                         ("hyperliquid", hyperliquid)):
            venues[name] = await fn(c)
    payload = {
        "fetched_at": int(time.time() * 1000),
        "targets": TARGETS,
        "venues": venues,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已写入 {OUT}")
    for name, rows in venues.items():
        print(f"  {name}: {', '.join(sorted(rows))}")


asyncio.run(main())
