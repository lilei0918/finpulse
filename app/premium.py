"""TradFi 永续相对正股的溢价计算。

正股与汇率来自 Yahoo Finance（yfinance），合约价格/指数价格来自现有快照。
yfinance 本身有延迟，界面只把它作为参考指标，不直接作为交易信号。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

log = logging.getLogger(__name__)

STOCK_TTL = 60.0
FX_TTL = 300.0
USDT_USD = 1.0

# Binance 合约 -> (Yahoo ticker, 备用币种)
EXPLICIT: dict[str, tuple[str, str]] = {
    "SKHYNIXUSDT": ("000660.KS", "KRW"),
    "SKHYUSDT": ("000660.KS", "KRW"),
    "SAMSUNGUSDT": ("005930.KS", "KRW"),
    "SAMSUNGEMUSDT": ("009150.KS", "KRW"),
    "HANMIUSDT": ("042700.KS", "KRW"),
    "NAVERUSDT": ("035420.KS", "KRW"),
    "HYUNDAIUSDT": ("005380.KS", "KRW"),
    "LGELECTRONICSUSDT": ("066570.KS", "KRW"),
    "KODEX200USDT": ("069500.KS", "KRW"),
    "MEITUANUSDT": ("3690.HK", "HKD"),
    "TENCENTUSDT": ("0700.HK", "HKD"),
    "KUAISHOUUSDT": ("1024.HK", "HKD"),
    "BYDUSDT": ("1211.HK", "HKD"),
    "HK0700USDT": ("0700.HK", "HKD"),
    "HK0992USDT": ("0992.HK", "HKD"),
    "HK1810USDT": ("1810.HK", "HKD"),
    "BRKBUSDT": ("BRK-B", "USD"),
    "ANTUSDT": ("ANT", "USD"),
    "ANTHROPICUSDT": ("ANT", "USD"),
    "ZHONGJIUSDT": ("300308.SZ", "CNY"),
}

# 没有可直接对应的上市正股，或不是股票/ETF。
NO_YAHOO = {
    "OPENAIUSDT", "MINIMAXUSDT", "ZHIPUUSDT",
    "MOONSHOTUSDT", "UNITREEUSDT", "BOTUSDT", "SPCXUSDT", "SPCXUSD1",
    "AGPUUSDT", "SHAZUSDT", "HK0625USDT",
    "XAUUSDT", "XAGUSDT", "XPTUSDT", "XPDUSDT", "COPPERUSDT",
    "CLUSDT", "BZUSDT", "NATGASUSDT", "USDBRLUSDT",
}

DIRECT_FX = {"KRW", "HKD", "TWD", "JPY", "CNY"}
INVERT_FX = {"EUR", "GBP"}

_stock_cache: dict[str, tuple[float, float, str, float]] = {}
_fx_cache: dict[str, tuple[float, float, str]] = {}
_lock = asyncio.Lock()


def yahoo_for(symbol: str) -> tuple[str, str] | None:
    symbol = str(symbol or "").upper()
    if symbol in NO_YAHOO:
        return None
    if symbol in EXPLICIT:
        return EXPLICIT[symbol]
    base = symbol[:-4] if symbol.endswith("USDT") else symbol
    if base.startswith("HK") and base[2:].isdigit():
        return f"{base[2:].zfill(4)}.HK", "HKD"
    if not base or base in {"USDT", "USDC"}:
        return None
    # 大多数 Binance TradFi 合约直接使用美股 ticker，Yahoo 也是同一代码。
    return base, "USD"


def _fast_info(ticker: str):
    import yfinance as yf

    return yf.Ticker(ticker).fast_info


def _fetch_stock_sync(yahoo: str, fallback_currency: str) -> tuple[float, str]:
    info = _fast_info(yahoo)
    price = info.last_price
    if price is None:
        price = info.get("lastPrice")
    currency = str(info.get("currency") or fallback_currency)
    if currency == "GBp":
        price = float(price) / 100.0
        currency = "GBP"
    return float(price), currency


def _fetch_fx_sync(currency: str) -> tuple[float, str]:
    import yfinance as yf

    if currency in DIRECT_FX:
        pair = f"{currency}=X"
        rate = float(yf.Ticker(pair).fast_info.last_price)
        return rate, pair
    if currency in INVERT_FX:
        pair = f"{currency}USD=X"
        rate = float(yf.Ticker(pair).fast_info.last_price)
        return rate, pair
    return 1.0, ""


async def _stock_quote(yahoo: str, fallback_currency: str) -> tuple[float, str, float, float]:
    now = time.time()
    cached = _stock_cache.get(yahoo)
    if cached and now - cached[0] < STOCK_TTL:
        return cached[1], cached[2], cached[0], cached[3]
    async with _lock:
        now = time.time()
        cached = _stock_cache.get(yahoo)
        if cached and now - cached[0] < STOCK_TTL:
            return cached[1], cached[2], cached[0], cached[3]
        started = time.perf_counter()
        price, currency = await asyncio.to_thread(_fetch_stock_sync, yahoo, fallback_currency)
        elapsed = time.perf_counter() - started
        _stock_cache[yahoo] = (now, float(price), currency, elapsed)
        return float(price), currency, now, elapsed


async def _fx_quote(currency: str) -> tuple[float, str]:
    now = time.time()
    cached = _fx_cache.get(currency)
    if cached and now - cached[0] < FX_TTL:
        return cached[1], cached[2]
    async with _lock:
        now = time.time()
        cached = _fx_cache.get(currency)
        if cached and now - cached[0] < FX_TTL:
            return cached[1], cached[2]
        rate, pair = await asyncio.to_thread(_fetch_fx_sync, currency)
        _fx_cache[currency] = (now, float(rate), pair)
        return float(rate), pair


def _number(value: Any) -> float | None:
    try:
        number = float(value)
        return number if number > 0 else None
    except (TypeError, ValueError):
        return None


async def premium_for(item, tick) -> dict[str, Any]:
    mapping = yahoo_for(item.symbol)
    if mapping is None:
        return {"available": False, "reason": "no_yahoo_mapping", "symbol": item.symbol}
    yahoo, fallback_currency = mapping
    contract = _number(getattr(tick, "price", None)) if tick is not None else None
    extra = getattr(tick, "extra", None) or {}
    mark = _number(extra.get("mark_price"))
    index = _number(extra.get("index_price"))
    contract = contract or mark
    if contract is None:
        return {"available": False, "reason": "no_contract_price", "symbol": item.symbol}

    try:
        stock, currency, fetched_at, fetch_s = await _stock_quote(yahoo, fallback_currency)
        fx_rate, fx_pair = await _fx_quote(currency)
        if stock <= 0 or fx_rate <= 0:
            raise ValueError("invalid quote")
    except Exception as exc:  # noqa: BLE001
        log.debug("Yahoo 正股行情失败 %s/%s: %s", item.symbol, yahoo, exc)
        return {
            "available": False,
            "reason": f"yahoo_error:{type(exc).__name__}",
            "symbol": item.symbol,
            "yahoo": yahoo,
        }

    # HK0700/HK0992/HK1810 这类 HKxxxx 合约直接以港币价格报价（quanto）；
    # TENCENT/MEITUAN/KUAISHOU/BYD 等则以 USDT 换算价报价。
    local_priced = item.symbol.startswith("HK") and item.symbol[2:-4].isdigit()
    if local_priced:
        stock_equiv = stock
        price_mode = "local"
    else:
        if currency in DIRECT_FX:
            stock_usd = stock / fx_rate
        elif currency in INVERT_FX:
            stock_usd = stock * fx_rate
        else:
            stock_usd = stock
        stock_equiv = stock_usd / USDT_USD
        price_mode = "usd"
    premium = (contract / stock_equiv - 1.0) * 100 if stock_equiv > 0 else None
    index_premium = (index / stock_equiv - 1.0) * 100 if index and stock_equiv > 0 else None
    basis = (contract / index - 1.0) * 100 if index and contract else None
    return {
        "available": True,
        "key": item.key,
        "symbol": item.symbol,
        "yahoo": yahoo,
        "currency": currency,
        "price_mode": price_mode,
        "stock_price": stock,
        "fx_rate": fx_rate,
        "fx_pair": fx_pair,
        "usdt_usd": USDT_USD,
        "stock_usdt": stock_equiv,
        "contract_price": contract,
        "mark_price": mark,
        "index_price": index,
        "premium_pct": premium,
        "index_premium_pct": index_premium,
        "basis_pct": basis,
        "funding_rate": extra.get("funding_rate"),
        "fetched_at": fetched_at,
        "fetch_ms": round(fetch_s * 1000, 1),
        "delay_note": "Yahoo Finance 正股行情可能延迟，韩股/台股通常约 20 分钟",
    }
