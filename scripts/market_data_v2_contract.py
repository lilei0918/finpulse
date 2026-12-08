#!/usr/bin/env python3
"""Real-market contract audit for Market Data V2.

Compares, for BTCUSDT/ETHUSDT/SOLUSDT:
1. V2 CCXT-captured closed 5m OHLCV vs Binance official REST;
2. V2 native OI samples vs Binance official futures/data REST;
3. V2 closed bars vs the independent Binance Vision daily archive.

The current open candle is intentionally excluded: exchanges legitimately
return evolving values for it and a mismatch there is expected, not a defect.
Run from the repository root:
    PYTHONPATH=. .venv/bin/python scripts/market_data_v2_contract.py --out docs/market_data/contract_report.json
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import datetime as dt
import io
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from app.market_data.ccxt_adapter import CcxtAdapter  # noqa: E402
from app.market_data.instruments import binance_instrument  # noqa: E402

FAPI = "https://fapi.binance.com"
VISION = "https://data.binance.vision/data/futures/um/daily/klines"
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
FIELDS = (("open", 1), ("high", 2), ("low", 3), ("close", 4), ("volume", 5),
          ("quote_volume", 7), ("trades", 8), ("taker_buy_base", 9),
          ("taker_buy_quote", 10))


def close_enough(left, right) -> bool:
    if left is None or right is None:
        return left is right
    a, b = float(left), float(right)
    return abs(a - b) <= max(1e-9, abs(b) * 1e-10)


async def compare_symbol(client: httpx.AsyncClient, adapter: CcxtAdapter, symbol: str,
                         *, check_vision: bool = True) -> dict:
    inst = binance_instrument(symbol)
    bars = [b for b in await adapter.fetch_bars(inst, "5m", limit=150) if b.closed]
    official_rows = (await client.get(f"{FAPI}/fapi/v1/klines", params={
        "symbol": symbol, "interval": "5m", "limit": 200})).json()
    official = {int(row[0]): row for row in official_rows}
    mismatches = []
    compared = 0
    for bar in bars:
        row = official.get(bar.ts)
        if row is None:
            continue
        compared += 1
        for name, index in FIELDS:
            if not close_enough(getattr(bar, name), row[index]):
                mismatches.append({"ts": bar.ts, "field": name,
                                   "v2": getattr(bar, name), "official": row[index]})
    oi = await adapter.fetch_oi_history(inst, "5m", limit=20)
    official_oi = (await client.get(f"{FAPI}/futures/data/openInterestHist", params={
        "symbol": symbol, "period": "5m", "limit": 100})).json()
    oi_map = {int(row["timestamp"]): row for row in official_oi}
    oi_mismatches = []
    oi_compared = 0
    for point in oi:
        row = oi_map.get(point.ts)
        if row is None:
            continue
        oi_compared += 1
        if not close_enough(point.amount, row["sumOpenInterest"]):
            oi_mismatches.append({"ts": point.ts, "v2": point.amount,
                                  "official": row["sumOpenInterest"]})
        if point.value is not None and not close_enough(point.value,
                                                        row["sumOpenInterestValue"]):
            oi_mismatches.append({"ts": point.ts, "field": "value", "v2": point.value,
                                  "official": row["sumOpenInterestValue"]})
    vision = {"status": "skipped" if not check_vision else "not_found",
              "date": None, "compared": 0, "mismatches": 0}
    vision_bars = []
    if check_vision:
        vision_bars = [b for b in await adapter.fetch_bars(inst, "5m", limit=700)
                       if b.closed]
    for days_back in range(1, 4) if check_vision else ():
        day = dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=days_back)
        url = f"{VISION}/{symbol}/5m/{symbol}-5m-{day.isoformat()}.zip"
        response = await client.get(url)
        if response.status_code != 200:
            continue
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            name = archive.namelist()[0]
            text = io.TextIOWrapper(archive.open(name), encoding="utf-8")
            rows = [row for row in csv.reader(text) if row and row[0].strip().isdigit()]
        official_vision = {int(row[0]): row for row in rows}
        vcompared = vmis = 0
        for bar in vision_bars:
            row = official_vision.get(bar.ts)
            if row is None:
                continue
            vcompared += 1
            for fname, index in FIELDS:
                if not close_enough(getattr(bar, fname), row[index]):
                    vmis += 1
        vision = {"status": "compared", "date": day.isoformat(),
                  "compared": vcompared, "mismatches": vmis,
                  "url": url, "archive_rows": len(rows)}
        break
    return {
        "symbol": symbol,
        "ohlcv": {"closed_bars": len(bars), "compared": compared,
                  "mismatch_count": len(mismatches), "mismatches": mismatches[:10]},
        "oi": {"samples": len(oi), "compared": oi_compared,
               "mismatch_count": len(oi_mismatches), "mismatches": oi_mismatches[:10],
               "amount_unit": "contracts", "value_currency": "quote"},
        "vision_archive": vision,
        "pass": compared > 0 and not mismatches and oi_compared > 0
                and not oi_mismatches and (
                    not check_vision or (vision["status"] == "compared"
                                         and vision["compared"] > 0
                                         and vision["mismatches"] == 0)),
    }


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    parser.add_argument("--all", action="store_true",
                        help="audit every configured Binance futures symbol (REST/OI only)")
    args = parser.parse_args()
    symbols = list(SYMBOLS)
    check_vision = True
    if args.all:
        from app.config import load_config
        cfg = load_config()
        symbols = sorted({it.symbol for it in cfg.items.values()
                          if it.source == "binance_futures"})
        check_vision = False
    adapter = CcxtAdapter()
    async with httpx.AsyncClient(timeout=40) as client:
        results = []
        for symbol in symbols:
            try:
                result = await compare_symbol(client, adapter, symbol,
                                              check_vision=check_vision)
            except Exception as exc:  # noqa: BLE001 - audit must continue on one failure
                result = {"symbol": symbol, "pass": False,
                          "error": f"{type(exc).__name__}: {exc}"}
            results.append(result)
            print(f"{symbol}: {'PASS' if result.get('pass') else 'FAIL'}")
    await adapter.close()
    report = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "symbols": results,
        "pass": all(item.get("pass") for item in results),
        "excluded": ["unclosed current candle", "OI values not interpolated"],
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
