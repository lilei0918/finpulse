"""官方标的搜索：Binance USDⓈ-M 合约 + 腾讯美股/港股/A股现货。"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path

import httpx
import yaml

from .watchlist import load as load_watchlist

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
BINANCE_FAPI = "https://fapi.binance.com"

_binance_lock = asyncio.Lock()
_binance_cache: tuple[float, list[dict]] = (0.0, [])
_binance_ban_until = 0.0

CRYPTO_NAMES: dict[str, str] = {
    "BTC": "比特币", "ETH": "以太坊", "SOL": "Solana", "XRP": "XRP（瑞波）",
    "BNB": "BNB（币安币）", "TRX": "TRON（波场）", "HYPE": "Hyperliquid", "USDC": "USDC（稳定币）",
    "1000PEPE": "PEPE青蛙", "1000BONK": "BONK狗币", "DOGE": "狗狗币",
    "WIF": "帽子狗WIF", "FARTCOIN": "放屁币", "PENGU": "冰企鹅",
    "1000FLOKI": "Floki", "SPX": "SPX6900", "PUMP": "Pump.fun",
    "BRETT": "BRETT Base", "MEW": "猫币MEW", "1000SHIB": "SHIB柴犬币",
}
UNDERLYING_TAG: dict[str, str] = {
    "EQUITY": "美股", "HK_EQUITY": "港股", "CN_EQUITY": "A股",
    "KR_EQUITY": "韩股", "COMMODITY": "商品", "PREMARKET": "盘前",
    "COIN": "加密",
}


def _binance_name_map() -> dict[str, str]:
    names: dict[str, str] = dict(CRYPTO_NAMES)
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


async def binance_universe(client: httpx.AsyncClient, ttl: float = 3600,
                           gateway=None) -> list[dict]:
    """Binance 官方 exchangeInfo 的美股/商品/港股/A股/盘前 + 加密永续（缓存 1 小时）。"""
    global _binance_cache, _binance_ban_until
    now = time.time()
    async with _binance_lock:
        ts, cached = _binance_cache
        if cached and now - ts < ttl:
            return cached
        if _binance_ban_until > now:
            raise RuntimeError("binance rate limited")
        if gateway is not None:
            r = await gateway.get(f"{BINANCE_FAPI}/fapi/v1/exchangeInfo", scope="futures")
        else:
            r = await client.get(f"{BINANCE_FAPI}/fapi/v1/exchangeInfo")
        if r.status_code in (418, 429, 451):
            match = re.search(r"banned until (\d{10,})", r.text or "", re.IGNORECASE)
            if match:
                _binance_ban_until = int(match.group(1)) / 1000.0
        r.raise_for_status()
        rows = []
        for s in r.json().get("symbols") or []:
            if s.get("status") != "TRADING" or s.get("quoteAsset") != "USDT":
                continue
            ctype = s.get("contractType")
            utype = s.get("underlyingType")
            if ctype == "TRADIFI_PERPETUAL":
                pass
            elif ctype == "PERPETUAL" and utype == "COIN":
                pass
            else:
                continue
            rows.append({
                "ticker": str(s.get("baseAsset") or "").upper(),
                "symbol": str(s.get("symbol") or "").upper(),
                "contract_type": ctype,
                "underlying_type": utype,
                "is_crypto": ctype == "PERPETUAL",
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


async def search_binance(client: httpx.AsyncClient, query: str, limit: int = 12,
                         gateway=None) -> list[dict]:
    q = query.strip()
    if not q:
        return []
    universe = await binance_universe(client, gateway=gateway)
    names = _binance_name_map()
    hits = []
    for row in universe:
        ticker = row["ticker"]
        is_crypto = bool(row.get("is_crypto"))
        name = names.get(ticker, "")
        if q.lower() not in ticker.lower() and q.lower() not in name.lower() \
                and q.lower() not in row["symbol"].lower():
            continue
        tag = "加密" if is_crypto else UNDERLYING_TAG.get(row.get("underlying_type") or "", "永续")
        hits.append((_score(q, ticker, name), {
            "source": "binance",
            "provider": "binance_futures" if is_crypto else "binance_tradifi",
            "ticker": ticker,
            "symbol": row["symbol"],
            "name": name or ticker,
            "label": name or ticker,
            "sec_type": "CRYPTO" if is_crypto else "PERP",
            "market": "crypto" if is_crypto else "us_perp",
            "tag": tag + "永续",
            "contract_type": row.get("contract_type"),
            "underlying_type": row.get("underlying_type"),
        }))
    hits.sort(key=lambda x: (x[0], x[1]["ticker"]))
    return [h[1] for h in hits[:limit]]


# ---------------------------------------------------------------- 腾讯正股搜索

TENCENT_SMARTBOX = "https://smartbox.gtimg.cn/s3/"


def _decode_unicode(value: str) -> str:
    """腾讯返回 \\uXXXX 转义；逐段解码，避免整段 unicode_escape 破坏中文。"""
    try:
        return json.loads(f'"{value}"')
    except Exception:  # noqa: BLE001
        return value


async def search_tencent(client: httpx.AsyncClient, query: str,
                         limit: int = 12) -> list[dict]:
    """腾讯 smartbox：搜索美股/港股/A股现货（GP/ETF）。"""
    q = query.strip()
    if not q:
        return []
    response = await client.get(
        TENCENT_SMARTBOX,
        params={"v": "2", "q": q, "t": "all"},
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=8,
    )
    response.raise_for_status()
    text = response.content.decode("utf-8", errors="ignore")
    match = re.search(r'v_hint="(.*)"', text)
    if not match:
        return []
    hits: list[tuple[int, dict]] = []
    seen: set[str] = set()
    for entry in match.group(1).split("^"):
        fields = entry.split("~")
        if len(fields) < 5:
            continue
        market, code, name, pinyin, kind = fields[:5]
        if kind not in ("GP", "ETF") and not kind.startswith("GP-"):
            continue
        name = _decode_unicode(name)
        market = market.lower()
        if market == "us":
            ticker = code.split(".")[0].upper()
            if not re.fullmatch(r"[A-Z0-9-]{1,10}", ticker):
                continue
            key, symbol, source, label = f"{ticker}.US", ticker, "global_stock", "美股"
            exchange = "us"
        elif market == "hk":
            ticker = code
            digits = re.sub(r"\D", "", code)
            if len(digits) < 4:
                continue
            key, symbol, source, label = f"{digits.zfill(4)}.HK", digits.zfill(5), "global_stock", "港股"
            exchange = "hk"
        elif market in ("sh", "sz"):
            ticker = code
            digits = re.sub(r"\D", "", code)
            if len(digits) != 6:
                continue
            key = f"{digits}.{market.upper()}"
            symbol, source, label, exchange = digits, "cn_stock", "A股", market
            market = "cn"
        else:
            continue
        if key in seen:
            continue
        seen.add(key)
        hits.append((_score(q, ticker, name), {
            "source": "stock",
            "provider": source,
            "ticker": symbol,
            "symbol": symbol,
            "code": code,
            "key": key,
            "market": market,
            "exchange": exchange,
            "name": name,
            "label": name,
            "tag": label,
            "sec_type": "STOCK" if kind.startswith("GP") else "ETF",
        }))
    hits.sort(key=lambda item: (item[0], item[1]["key"]))
    return [item[1] for item in hits[:limit]]
