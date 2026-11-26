"""官方标的搜索：Binance USDⓈ-M + 富途 search-quote。"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx
import yaml

from .futu_auth import API_HOST, FutuCredentials
from .watchlist import load as load_watchlist

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
BINANCE_FAPI = "https://fapi.binance.com"

_binance_lock = asyncio.Lock()
_binance_cache: tuple[float, list[dict]] = (0.0, [])

_futu_lock = asyncio.Lock()
_futu_cache: dict[str, tuple[float, list[dict]]] = {}
_futu_last_call = 0.0
FUTU_CACHE_TTL = 60.0
FUTU_MIN_INTERVAL = 3.0


def _binance_name_map() -> dict[str, str]:
    names: dict[str, str] = {}
    try:
        rows = yaml.safe_load((ROOT / "config" / "us_perps.yaml").read_text(encoding="utf-8")) or []
        for row in rows:
            if isinstance(row, dict) and row.get("ticker"):
                names[str(row["ticker"]).upper()] = str(row.get("name") or "")
    except Exception:  # noqa: BLE001
        pass
    for row in load_watchlist().get("binance", []):
        ticker = str(row.get("ticker") or "").upper()
        if ticker:
            names[ticker] = str(row.get("name") or names.get(ticker) or "")
    return names


async def binance_universe(client: httpx.AsyncClient, ttl: float = 3600) -> list[dict]:
    """Binance 官方 exchangeInfo 中的美股永续（缓存 1 小时）。"""
    global _binance_cache
    now = time.time()
    async with _binance_lock:
        ts, cached = _binance_cache
        if cached and now - ts < ttl:
            return cached
        r = await client.get(f"{BINANCE_FAPI}/fapi/v1/exchangeInfo")
        r.raise_for_status()
        rows = []
        for s in r.json().get("symbols") or []:
            if (s.get("contractType") != "TRADIFI_PERPETUAL"
                    or s.get("underlyingType") != "EQUITY"
                    or s.get("status") != "TRADING"
                    or s.get("quoteAsset") != "USDT"):
                continue
            rows.append({
                "ticker": str(s.get("baseAsset") or "").upper(),
                "symbol": str(s.get("symbol") or "").upper(),
                "contract_type": s.get("contractType"),
                "underlying_type": s.get("underlyingType"),
            })
        _binance_cache = (now, rows)
        return rows


def _score(query: str, ticker: str, name: str) -> int:
    q = query.lower()
    t = ticker.lower()
    n = name.lower()
    if t == q:
        return 0
    if t.startswith(q):
        return 1
    if q in t:
        return 2
    if n == q:
        return 3
    if n.startswith(q):
        return 4
    if q in n:
        return 5
    return 9


async def search_binance(client: httpx.AsyncClient, query: str, limit: int = 12) -> list[dict]:
    q = query.strip()
    if not q:
        return []
    universe = await binance_universe(client)
    names = _binance_name_map()
    hits = []
    for row in universe:
        ticker = row["ticker"]
        name = names.get(ticker, "")
        if q.lower() not in ticker.lower() and q.lower() not in name.lower() \
                and q.lower() not in row["symbol"].lower():
            continue
        hits.append((_score(q, ticker, name), {
            "source": "binance",
            "provider": "binance_tradifi",
            "ticker": ticker,
            "symbol": row["symbol"],
            "name": name or ticker,
            "label": name or ticker,
            "sec_type": "PERP",
            "market": "us_perp",
        }))
    hits.sort(key=lambda x: (x[0], x[1]["ticker"]))
    return [h[1] for h in hits[:limit]]


async def search_futu(client: httpx.AsyncClient, creds: FutuCredentials,
                      query: str, limit: int = 12) -> list[dict]:
    global _futu_last_call
    q = query.strip()
    if not q:
        return []
    key = q.lower()
    now = time.monotonic()
    cached = _futu_cache.get(key)
    if cached and now - cached[0] < FUTU_CACHE_TTL:
        return cached[1][:limit]

    async with _futu_lock:
        now = time.monotonic()
        cached = _futu_cache.get(key)
        if cached and now - cached[0] < FUTU_CACHE_TTL:
            return cached[1][:limit]
        wait = FUTU_MIN_INTERVAL - (now - _futu_last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        path = "/api/v1.0/quote/search-quote"
        params = {"keyword": q, "num": "30", "max_count": "30"}
        query_s = urlencode(params)
        headers = await creds.headers("GET", path, query=query_s)
        r = await client.get(API_HOST + path + "?" + query_s, headers=headers)
        _futu_last_call = time.monotonic()
        r.raise_for_status()
        d = r.json()
        if d.get("ret_code") not in (0, None):
            raise RuntimeError(f"futu ret_code={d.get('ret_code')} {d.get('ret_msg')}")
        rows = []
        for it in (d.get("data") or {}).get("items") or []:
            if it.get("market") != "US":
                continue
            sec_type = str(it.get("sec_type") or "")
            if sec_type not in ("STOCK", "ETF"):
                continue
            code = str(it.get("code") or "").upper()
            if not code:
                continue
            name = str(it.get("name") or code)
            label = str(it.get("sc_name") or name)
            rows.append({
                "source": "futu",
                "provider": "futu",
                "code": code,
                "symbol": code,
                "name": name,
                "label": label,
                "sec_type": sec_type,
                "market": "us",
            })
            if len(rows) >= limit:
                break
        if len(_futu_cache) > 300:
            _futu_cache.clear()
        _futu_cache[key] = (time.monotonic(), rows)
        return rows
