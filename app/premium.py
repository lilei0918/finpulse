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
    "CXMTUSDT", "GIGADEVUSDT", "POPMARTUSDT", "OURAUSDT",
    "QNTXUSDT", "CSOPSAMSUNG2LUSDT", "CSOPSKHYNIX2LUSDT",
    "BBXUSDT", "USDEXUSDT",
    "XAUUSDT", "XAGUSDT", "XPTUSDT", "XPDUSDT", "COPPERUSDT",
    "CLUSDT", "BZUSDT", "NATGASUSDT", "USDBRLUSDT",
}

DIRECT_FX = {"KRW", "HKD", "TWD", "JPY", "CNY"}
INVERT_FX = {"EUR", "GBP"}

_stock_cache: dict[str, tuple[float, float, str, float]] = {}
_fx_cache: dict[str, tuple[float, float, str]] = {}
_batch_cache: dict[str, tuple[float, float | None, str, int | None]] = {}
_batch_task: asyncio.Task | None = None
_BATCH_TTL = 120.0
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


def _compose(item, tick, yahoo: str, currency: str, stock: float,
             fx_rate: float, fx_pair: str, fetched_at: float,
             fetch_s: float = 0.0, stock_quote_time: int | None = None) -> dict[str, Any]:
    raw_contract = _number(getattr(tick, "price", None)) if tick is not None else None
    extra = getattr(tick, "extra", None) or {}
    mark = _number(extra.get("mark_price"))
    index = _number(extra.get("index_price"))
    contract = raw_contract or mark
    contract_price_type = "last" if raw_contract is not None else ("mark" if mark is not None else None)
    contract_time: int | None = None
    contract_time_kind: str | None = None
    contract_recv_time: int | None = None
    if tick is not None:
        try:
            recv = int(getattr(tick, "ts_recv", None) or 0)
            contract_recv_time = recv if recv > 0 else None
        except (TypeError, ValueError):
            contract_recv_time = None
        if raw_contract is not None:
            try:
                exchange = int(getattr(tick, "ts_exchange", None) or 0)
            except (TypeError, ValueError):
                exchange = 0
            if exchange > 0:
                contract_time, contract_time_kind = exchange, "exchange"
        else:
            raw_mark_ts = extra.get("mark_ts")
            try:
                mark_ts = int(raw_mark_ts or 0)
            except (TypeError, ValueError):
                mark_ts = 0
            if mark_ts > 0:
                contract_time, contract_time_kind = mark_ts, "mark"
    if contract is None:
        return {"available": False, "reason": "no_contract_price", "symbol": item.symbol}
    if stock <= 0 or fx_rate <= 0:
        return {"available": False, "reason": "invalid_stock_quote", "symbol": item.symbol}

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
    if price_mode == "local":
        fx_direction = "none"
    elif currency in DIRECT_FX:
        fx_direction = "direct"
    elif currency in INVERT_FX:
        fx_direction = "invert"
    else:
        fx_direction = "none"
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
        "fx_direction": fx_direction,
        "usdt_usd": USDT_USD,
        "stock_usdt": stock_equiv,
        "contract_price": contract,
        "contract_price_type": contract_price_type,
        "contract_source": str(getattr(item, "source", "") or "binance_tradifi"),
        "contract_quote_time": contract_time,
        "contract_time_kind": contract_time_kind,
        "contract_recv_time": contract_recv_time,
        "stock_source": "Yahoo Finance",
        "stock_quote_time": stock_quote_time if isinstance(stock_quote_time, int) and stock_quote_time > 0 else None,
        "stock_quote_time_kind": "yahoo_close" if isinstance(stock_quote_time, int) and stock_quote_time > 0 else None,
        "quote_time_unit": "ms",
        "mark_price": mark,
        "index_price": index,
        "premium_pct": premium,
        "index_premium_pct": index_premium,
        "basis_pct": basis,
        "funding_rate": extra.get("funding_rate"),
        # fetched_at 是本机取数时间（秒）；行情时间单独走 *_quote_time（毫秒）。
        "fetched_at": fetched_at,
        "fetched_at_ms": int(fetched_at * 1000),
        "fetch_ms": round(fetch_s * 1000, 1),
        "delay_note": "Yahoo Finance 正股行情可能延迟，韩股/台股通常约 20 分钟",
    }


async def premium_for(item, tick) -> dict[str, Any]:
    mapping = yahoo_for(item.symbol)
    if mapping is None:
        return {"available": False, "reason": "no_yahoo_mapping", "symbol": item.symbol}
    yahoo, fallback_currency = mapping
    contract = _number(getattr(tick, "price", None)) if tick is not None else None
    extra = getattr(tick, "extra", None) or {}
    if contract is None:
        contract = _number(extra.get("mark_price"))
    if contract is None:
        return {"available": False, "reason": "no_contract_price", "symbol": item.symbol}

    local_priced = item.symbol.startswith("HK") and item.symbol[2:-4].isdigit()
    try:
        stock, currency, fetched_at, fetch_s = await _stock_quote(yahoo, fallback_currency)
        if local_priced:
            fx_rate, fx_pair = 1.0, ""
        else:
            fx_rate, fx_pair = await _fx_quote(currency)
    except Exception as exc:  # noqa: BLE001
        log.debug("Yahoo 正股行情失败 %s/%s: %s", item.symbol, yahoo, exc)
        return {
            "available": False,
            "reason": f"yahoo_error:{type(exc).__name__}",
            "symbol": item.symbol,
            "yahoo": yahoo,
        }
    return _compose(item, tick, yahoo, currency, stock, fx_rate, fx_pair, fetched_at, fetch_s)


def _download_batch_sync(tickers: list[str]) -> dict[str, tuple[float | None, int | None]]:
    import yfinance as yf

    out: dict[str, tuple[float | None, int | None]] = {ticker: (None, None) for ticker in tickers}
    if not tickers:
        return out
    try:
        frame = yf.download(
            tickers, period="1d", interval="1m", group_by="ticker",
            threads=True, progress=False, auto_adjust=False,
        )
    except Exception as exc:  # noqa: BLE001
        log.debug("Yahoo 批量行情失败: %s", exc)
        return out
    multi = getattr(getattr(frame, "columns", None), "nlevels", 1) > 1
    for ticker in tickers:
        try:
            sub = frame[ticker] if multi else frame
            close = sub["Close"].dropna()
            if len(close):
                stamp = close.index[-1]
                try:
                    quote_time = int(stamp.timestamp() * 1000)
                except (AttributeError, TypeError, ValueError, OSError):
                    quote_time = None
                out[ticker] = (float(close.iloc[-1]), quote_time)
        except (KeyError, TypeError, ValueError, IndexError):
            continue
    return out


async def _batch_worker(tickers: dict[str, str]) -> None:
    global _batch_task
    try:
        prices = await asyncio.to_thread(_download_batch_sync, list(tickers))
        now = time.time()
        for ticker, currency in tickers.items():
            price, quote_time = prices.get(ticker, (None, None))
            _batch_cache[ticker] = (now, price, currency, quote_time)
    except Exception as exc:  # noqa: BLE001
        log.debug("Yahoo 批量行情任务失败: %s", exc)
    finally:
        _batch_task = None


def _ensure_batch(tickers: dict[str, str]) -> None:
    global _batch_task
    if _batch_task is not None and not _batch_task.done():
        return
    now = time.time()
    stale = {
        ticker: currency for ticker, currency in tickers.items()
        if ticker not in _batch_cache or now - _batch_cache[ticker][0] >= _BATCH_TTL
    }
    if stale:
        _batch_task = asyncio.create_task(_batch_worker(stale))


async def premium_batch(items: list, ticks: dict) -> dict[str, dict[str, Any]]:
    """批量返回 TradFi 溢价；缺失的正股会在后台批量预热。"""
    mappings: dict[str, str] = {}
    item_map: list[tuple[object, str, str]] = []
    for item in items:
        mapping = yahoo_for(item.symbol)
        if mapping is None:
            continue
        yahoo, currency = mapping
        mappings[yahoo] = currency
        item_map.append((item, yahoo, currency))
    _ensure_batch(mappings)

    out: dict[str, dict[str, Any]] = {}
    now = time.time()
    fx_needed: dict[str, str] = {}
    rows: list[tuple[object, str, str, float, float, int | None]] = []
    for item, yahoo, fallback_currency in item_map:
        cached = _batch_cache.get(yahoo)
        if cached is None or cached[1] is None:
            out[item.key] = {"available": False, "reason": "warming", "symbol": item.symbol}
            continue
        fetched_at, stock, currency, quote_time = (cached + (None,))[:4] if len(cached) == 3 else cached
        if now - fetched_at >= _BATCH_TTL:
            out[item.key] = {"available": False, "reason": "warming", "symbol": item.symbol}
            continue
        # HK0700/HK0992/HK1810 直接以港币计价，不需要汇率；缺汇率也能算。
        local_priced = item.symbol.startswith("HK") and item.symbol[2:-4].isdigit()
        if not local_priced:
            fx_needed[currency] = currency
        rows.append((item, yahoo, currency, float(stock), fetched_at, quote_time))

    fx: dict[str, tuple[float, str]] = {}
    for currency in fx_needed:
        try:
            fx[currency] = await _fx_quote(currency)
        except Exception as exc:  # noqa: BLE001
            log.debug("批量汇率失败 %s: %s", currency, exc)
    for item, yahoo, currency, stock, fetched_at, quote_time in rows:
        local_priced = item.symbol.startswith("HK") and item.symbol[2:-4].isdigit()
        pair = fx.get(currency)
        if pair is None:
            if not local_priced:
                out[item.key] = {"available": False, "reason": "fx_unavailable", "symbol": item.symbol}
                continue
            pair = (1.0, "")
        out[item.key] = _compose(
            item, ticks.get(item.key), yahoo, currency, stock, pair[0], pair[1],
            fetched_at, stock_quote_time=quote_time,
        )
    return out
