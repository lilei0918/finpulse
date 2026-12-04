"""美股 / 港股行情源：腾讯实时报价 + Yahoo K 线。

规则参考 simonlin1212/global-stock-data（Apache-2.0）的腾讯 / Yahoo 端点。
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timezone
from typing import Optional

import httpx

from ..models import QUALITY_REALTIME, SourceStatus, Tick
from .base import DataSource, EmitFn, now_ms

log = logging.getLogger(__name__)

QUOTE_URL = "https://qt.gtimg.cn/q="
YAHOO_CHART = "https://query2.finance.yahoo.com/v8/finance/chart"
MINUTE_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000,
    "6h": 21_600_000, "8h": 28_800_000, "12h": 43_200_000,
}


def _num(value) -> Optional[float]:
    try:
        number = float(value)
        return number if number == number else None
    except (TypeError, ValueError):
        return None


def _stock_row(ts: int, open_, high, low, close, volume) -> list:
    """构造与币安原始数组同序的 12 列 K 线行。

    Yahoo chart 只提供 OHLCV：closeTime / quote_volume / trades /
    主动买入量都不可得，一律写 None，禁止用 0 占位（AGENTS §3.2）。
    volume 缺失同样写 None，由上层标 insufficient。
    """
    return [ts, open_, high, low, close, volume,
            None, None, None, None, None, None]


def yahoo_symbol(item) -> str:
    symbol = str(item.symbol or "").upper()
    if item.market == "hk":
        code = re.sub(r"\D", "", symbol).lstrip("0").zfill(4)
        return f"{code}.HK"
    return symbol


def _query_symbol(item) -> str:
    symbol = str(item.symbol or "").upper()
    if item.market == "hk":
        return "r_hk" + re.sub(r"\D", "", symbol).zfill(5)
    return "us" + symbol


def _quote_key(item) -> str:
    if item.market == "hk":
        return "hk:" + re.sub(r"\D", "", str(item.symbol or "")).zfill(5)
    return "us:" + str(item.symbol or "").upper()


def parse_quotes(text: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for line in text.strip().split(";"):
        if "=" not in line or '"' not in line:
            continue
        key = line.split("=")[0].split("_")[-1]
        fields = line.split('"')[1].split("~")
        if len(fields) < 53:
            continue
        price = _num(fields[3])
        if price is None:
            continue
        market = "hk" if key.startswith("hk") else "us"
        code = key[2:] if market == "us" else key[2:].zfill(5)
        volume = _num(fields[6]) or 0.0
        amount = _num(fields[37]) or 0.0
        out[f"{market}:{code}"] = {
            "name": fields[1],
            "currency": fields[35] or ("HKD" if market == "hk" else "USD"),
            "price": price,
            "prev_close": _num(fields[4]),
            "open": _num(fields[5]),
            "change_pct": _num(fields[32]),
            "high": _num(fields[33]),
            "low": _num(fields[34]),
            "volume": volume,
            "amount": amount if market == "hk" else volume * price,
            "turnover_pct": _num(fields[38]),
            "amplitude": _num(fields[43]),
            "float_mcap": (_num(fields[44]) or 0) * 100_000_000 if market == "us" else None,
            "mcap": (_num(fields[45]) or 0) * 100_000_000,
            "pe": _num(fields[39]),
            "pb": _num(fields[58] if market == "hk" else fields[51]),
            "high_52w": _num(fields[48]),
            "low_52w": _num(fields[49]),
        }
    return out


async def fetch_quotes(client: httpx.AsyncClient, items: list) -> dict[str, dict]:
    if not items:
        return {}
    url = QUOTE_URL + ",".join(_query_symbol(it) for it in items)
    response = await client.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
    response.raise_for_status()
    return parse_quotes(response.content.decode("gbk", errors="replace"))


def _interval(interval: str) -> tuple[str, str, int | None]:
    if interval in ("1m", "5m", "15m", "30m", "1h", "1d", "1w", "1M"):
        y = {"1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m",
             "1h": "60m", "1d": "1d", "1w": "1wk", "1M": "1mo"}[interval]
        range_ = {
            "1m": "5d", "5m": "1mo", "15m": "3mo", "30m": "3mo",
            "1h": "2y", "1d": "max", "1w": "max", "1M": "max",
        }[interval]
        return y, range_, None
    if interval == "3m":
        return "1m", "5d", 3 * 60_000
    mapping = {"2h": "60m", "4h": "60m", "6h": "60m", "8h": "60m", "12h": "60m"}
    if interval in mapping:
        return mapping[interval], "2y", MINUTE_MS[interval]
    if interval == "3d":
        return "1d", "max", 3 * 86_400_000
    if interval == "1y":
        return "1mo", "max", 365 * 86_400_000
    return "1d", "max", None


def _group(rows: list, target_ms: int) -> list:
    out: list = []
    for row in sorted(rows, key=lambda x: x[0]):
        start = row[0] // target_ms * target_ms
        if not out or out[-1][0] != start:
            out.append(_stock_row(start, row[1], row[2], row[3], row[4], row[5]))
        else:
            bar = out[-1]
            bar[2] = max(bar[2], row[2])
            bar[3] = min(bar[3], row[3])
            bar[4] = row[4]
            # 任一分根成交量缺失时，聚合成交量不可知，保持 None 而不是部分和。
            bar[5] = None if bar[5] is None or row[5] is None else bar[5] + row[5]
    return out


TENCENT_FQ = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
_TENCENT_PERIOD = {"1d": "day", "3d": "day", "1w": "week", "1M": "month"}
# 美股历史 K 线要求带交易所后缀（AAPL.OQ / SOXL.AM），后缀先从实时报价解析。
_TENCENT_HISTORY_CODE: dict[str, tuple[float, str]] = {}
_TENCENT_CODE_TTL = 86_400.0


async def _tencent_history_code(client: httpx.AsyncClient, item) -> str:
    symbol = str(item.symbol or "").upper()
    if item.market == "hk":
        return "hk" + re.sub(r"\D", "", symbol).zfill(5)
    cached = _TENCENT_HISTORY_CODE.get(symbol)
    now = time.time()
    if cached and now - cached[0] < _TENCENT_CODE_TTL:
        return "us" + cached[1]
    try:
        response = await client.get(
            QUOTE_URL + f"us{symbol}",
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=6,
        )
        response.raise_for_status()
        text = response.content.decode("gbk", errors="replace")
        match = re.search(r'v_us\w+="([^"]+)"', text)
        if match:
            fields = match.group(1).split("~")
            code = fields[2].strip() if len(fields) > 2 else ""
            if code and "." in code:
                _TENCENT_HISTORY_CODE[symbol] = (now, code)
                return "us" + code
    except (httpx.HTTPError, OSError, ValueError) as exc:
        log.debug("腾讯美股代码解析失败 %s: %s", symbol, exc)
    return "us" + symbol


async def _tencent_klines(client: httpx.AsyncClient, item, interval: str,
                          limit: int) -> list:
    """腾讯日/周/月 K 线；美股历史只有少数点、盘中周期不支持，交给 Yahoo。"""
    period = _TENCENT_PERIOD.get(interval)
    if period is None:
        return []
    code = await _tencent_history_code(client, item)
    count = min(320, max(1, int(limit)))
    try:
        response = await client.get(
            TENCENT_FQ,
            params={"param": f"{code},{period},,,{count},qfq"},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=8,
        )
        response.raise_for_status()
        payload = response.json()
        block = ((payload.get("data") or {}).get(code) or {})
        rows = block.get(period) or []
        out = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 6:
                continue
            try:
                stamp = datetime.strptime(str(row[0])[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
                ts = int(stamp.timestamp() * 1000)
                open_, close_, high, low = (float(x) for x in row[1:5])
                volume = _num(row[5])
            except (TypeError, ValueError):
                continue
            out.append(_stock_row(ts, open_, high, low, close_, volume))
        if interval == "3d":
            out = _group(out, 3 * 86_400_000)
        return out
    except (httpx.HTTPError, OSError, ValueError, KeyError) as exc:
        log.debug("腾讯 K线失败 %s %s: %s", code, interval, exc)
        return []


async def fetch_klines_with_source(client: httpx.AsyncClient, item, interval: str,
                                   limit: int) -> tuple[list, str]:
    """腾讯优先；历史不足（美股仅 2 个点）或盘中周期回退 Yahoo。"""
    if interval in _TENCENT_PERIOD:
        rows = await _tencent_klines(client, item, interval, limit)
        # 腾讯返回 10+ 根就认为有效（新股/次新股可能只有十几天）；
        # 1-2 个点视为接口降级，交给 Yahoo 的完整序列。
        if len(rows) >= min(10, max(1, int(limit))):
            return rows[-int(limit):], "global-tencent"
    rows = await fetch_klines(client, item, interval, limit)
    return rows, "global-yahoo"


async def fetch_klines(client: httpx.AsyncClient, item, interval: str, limit: int) -> list:
    y_interval, range_, target_ms = _interval(interval)
    symbol = yahoo_symbol(item)
    try:
        response = await client.get(
            f"{YAHOO_CHART}/{symbol}",
            params={"interval": y_interval, "range": range_},
            headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"},
            timeout=20,
        )
        response.raise_for_status()
        chart = ((response.json().get("chart") or {}).get("result") or [None])[0] or {}
        timestamps = chart.get("timestamp") or []
        quote = (((chart.get("indicators") or {}).get("quote") or [{}])[0])
        rows = []
        for i, ts in enumerate(timestamps):
            close = _num((quote.get("close") or [None] * len(timestamps))[i])
            if close is None:
                continue
            open_ = _num((quote.get("open") or [None] * len(timestamps))[i])
            high = _num((quote.get("high") or [None] * len(timestamps))[i])
            low = _num((quote.get("low") or [None] * len(timestamps))[i])
            volume = _num((quote.get("volume") or [None] * len(timestamps))[i])
            if None in (open_, high, low):
                continue
            ms = int(ts) * 1000
            rows.append(_stock_row(ms, open_, high, low, close, volume))
        if target_ms:
            rows = _group(rows, target_ms)
        return rows[-int(limit):]
    except (httpx.HTTPError, OSError, ValueError) as exc:
        log.debug("Yahoo K线失败 %s %s: %s", symbol, interval, exc)
        return []


class GlobalStockSource(DataSource):
    name = "global_stock"

    def __init__(self, items, status_cb):
        self.items = [it for it in items if it.source == "global_stock"]
        self.status_cb = status_cb
        self._emit: Optional[EmitFn] = None
        self._client: Optional[httpx.AsyncClient] = None
        self._task: Optional[asyncio.Task] = None
        self._connected = False
        self._last_msg: Optional[int] = None
        self._errors = 0

    def status(self) -> SourceStatus:
        return SourceStatus(
            name=self.name, connected=self._connected, last_msg_ts=self._last_msg,
            error_count=self._errors, detail=f"symbols:{len(self.items)}",
        )

    def _push(self) -> None:
        self.status_cb(self.status())

    async def add_item(self, item) -> bool:
        """动态自选：追加到轮询列表，下一轮报价自动带上，不阻塞请求。"""
        if any(it.key == item.key for it in self.items):
            return False
        self.items.append(item)
        return True

    async def remove_item(self, key: str) -> bool:
        before = len(self.items)
        self.items = [it for it in self.items if it.key != key]
        return len(self.items) != before

    async def start(self, emit: EmitFn) -> None:
        if not self.items:
            return
        self._emit = emit
        self._client = httpx.AsyncClient(timeout=12)
        self._task = asyncio.create_task(self._run(), name="global-stock")
        log.info("[global_stock] 启动：%d 个美股/港股", len(self.items))

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._client:
            await self._client.aclose()
            self._client = None
        self._connected = False
        self._push()

    async def _run(self) -> None:
        while True:
            try:
                assert self._client is not None
                quotes = await fetch_quotes(self._client, self.items)
                now = now_ms()
                emitted = 0
                for item in self.items:
                    quote = quotes.get(_quote_key(item))
                    if quote is None or self._emit is None:
                        continue
                    self._emit(Tick(
                        key=item.key, source=self.name, symbol=item.symbol,
                        market=item.market, price=quote["price"],
                        change_pct=quote.get("change_pct"),
                        volume=quote.get("volume"),
                        quality=QUALITY_REALTIME, session="regular",
                        ts_exchange=now,
                        extra={
                            "currency": quote.get("currency"),
                            "prev_close": quote.get("prev_close"),
                            "open": quote.get("open"),
                            "high": quote.get("high"), "low": quote.get("low"),
                            "volume": quote.get("volume"),
                            "turnover": quote.get("amount"),
                            "turnover_pct": quote.get("turnover_pct"),
                            "amplitude": quote.get("amplitude"),
                            "market_cap": quote.get("mcap"),
                            "float_mcap": quote.get("float_mcap"),
                            "pe_ttm": quote.get("pe"), "pb": quote.get("pb"),
                            "high_52w": quote.get("high_52w"),
                            "low_52w": quote.get("low_52w"),
                        },
                    ))
                    emitted += 1
                self._connected = emitted > 0
                self._last_msg = now
                self._push()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self._connected = False
                self._errors += 1
                self._push()
                log.warning("[global_stock] 行情失败: %s", exc)
            await asyncio.sleep(3)
