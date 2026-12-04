"""A 股行情源：腾讯财经实时报价 + 腾讯 K 线。

规则参考 simonlin1212/a-stock-data（Apache-2.0）的腾讯端点。
只读；不依赖鉴权。K 线为前复权日/周/月与分钟线。
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

import httpx

from ..models import QUALITY_REALTIME, SourceStatus, Tick
from .base import DataSource, EmitFn, now_ms

log = logging.getLogger(__name__)

QUOTE_URL = "https://qt.gtimg.cn/q="
KLINE_HOSTS = [
    "https://web.ifzq.gtimg.cn",
    "https://proxy.finance.qq.com/ifzqgtimg",
    "https://ifzq.gtimg.cn",
]
SH_INDEX = {"000300", "000905", "000016", "000688", "000852", "000010"}
CN_TZ = ZoneInfo("Asia/Shanghai")
MINUTE_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000,
    "6h": 21_600_000, "8h": 28_800_000, "12h": 43_200_000,
}
DAY_MS = 86_400_000


def prefix(code: str) -> str:
    low = str(code).lower()
    if low.startswith(("sh", "sz", "bj")):
        return low[:2]
    if code.startswith("92") or code.startswith(("4", "8")):
        return "bj"
    if code in SH_INDEX or code.startswith(("5", "6", "9")):
        return "sh"
    return "sz"


def symbol_for(code: str) -> str:
    return prefix(code) + str(code).lower().lstrip("shszbj")


def _num(value) -> Optional[float]:
    try:
        number = float(value)
        return number if number == number else None
    except (TypeError, ValueError):
        return None


def _stock_row(ts: int, open_, high, low, close, volume) -> list:
    """构造与币安原始数组同序的 12 列 K 线行。

    腾讯接口只提供 OHLCV：closeTime / quote_volume / trades /
    主动买入量都不可得，一律写 None，禁止用 0 占位（AGENTS §3.2）。
    volume 缺失同样写 None，由上层标 insufficient。
    """
    return [ts, open_, high, low, close, volume,
            None, None, None, None, None, None]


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
        prev = _num(fields[4])
        if price is None:
            continue
        amount_wan = _num(fields[37]) or 0.0
        out[key[2:] if key[:2] in ("sh", "sz", "bj") else key] = {
            "name": fields[1],
            "currency": "CNY",
            "price": price,
            "prev_close": prev,
            "open": _num(fields[5]),
            "change_pct": _num(fields[32]),
            "high": _num(fields[33]),
            "low": _num(fields[34]),
            # 腾讯 A股 volume 单位为手（100 股），统一换算成股。
            "volume": (_num(fields[6]) or 0.0) * 100,
            "amount": amount_wan * 10_000,
            "turnover_pct": _num(fields[38]),
            "amplitude": _num(fields[43]),
            "mcap": (_num(fields[45]) or 0) * 100_000_000,
            "float_mcap": (_num(fields[44]) or 0) * 100_000_000,
            "pe": _num(fields[39]),
            "pb": _num(fields[46]),
            "high_52w": _num(fields[47]),
            "low_52w": _num(fields[48]),
            "stale": amount_wan == 0 and price == prev and price > 0,
        }
    return out


async def fetch_quotes(client: httpx.AsyncClient, codes: list[str]) -> dict[str, dict]:
    if not codes:
        return {}
    url = QUOTE_URL + ",".join(symbol_for(code) for code in codes)
    response = await client.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
    response.raise_for_status()
    return parse_quotes(response.content.decode("gbk", errors="replace"))


def _interval(interval: str) -> tuple[str, int | None, bool]:
    exact_minutes = {"1m": "m1", "5m": "m5", "15m": "m15", "30m": "m30", "1h": "m60"}
    if interval in exact_minutes:
        return exact_minutes[interval], None, True
    if interval == "3m":
        return "m1", 3 * 60_000, True
    mapping = {"2h": "m60", "4h": "m60", "6h": "m60", "8h": "m60", "12h": "m60"}
    if interval in mapping:
        return mapping[interval], MINUTE_MS[interval], True
    if interval == "1d":
        return "day", None, False
    if interval == "3d":
        return "day", 3 * DAY_MS, False
    if interval == "1w":
        return "week", None, False
    if interval == "1M":
        return "month", None, False
    if interval == "1y":
        return "month", 365 * DAY_MS, False
    return "day", None, False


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


async def fetch_klines(client: httpx.AsyncClient, code: str, interval: str, limit: int) -> list:
    period, target_ms, minute = _interval(interval)
    count = min(int(limit), 320 if minute else 640)
    if target_ms and target_ms > (MINUTE_MS.get("1m", 60_000) if minute else DAY_MS):
        # 需要从更细粒度合成时多取一些原始 bar。
        ratio = max(1, target_ms // (MINUTE_MS.get("1m", 60_000) if minute else DAY_MS))
        count = min(320 if minute else 640, count * ratio)
    symbol = symbol_for(code)
    path = "/appstock/app/kline/mkline" if minute else "/appstock/app/fqkline/get"
    param = f"{symbol},{period},,,{count}" if minute else f"{symbol},{period},,,{count},qfq"
    last_error: Exception | None = None
    for host in KLINE_HOSTS:
        try:
            response = await client.get(
                host + path, params={"param": param},
                headers={"Referer": "https://gu.qq.com/", "User-Agent": "Mozilla/5.0"},
                timeout=15,
            )
            response.raise_for_status()
            payload = response.json()
            data = payload.get("data") or {}
            node = data.get(symbol) if isinstance(data, dict) else None
            if not isinstance(node, dict):
                continue
            key = period if minute else ("qfq" + period if "qfq" + period in node else period)
            items = node.get(key) or []
            rows = []
            for item in items:
                try:
                    raw = str(item[0])
                    if minute:
                        stamp = datetime.strptime(raw, "%Y%m%d%H%M").replace(tzinfo=CN_TZ)
                    else:
                        stamp = datetime.strptime(raw[:10], "%Y-%m-%d").replace(tzinfo=CN_TZ)
                    ts = int(stamp.timestamp() * 1000)
                    open_, close = _num(item[1]), _num(item[2])
                    high, low = _num(item[3]), _num(item[4])
                    volume = _num(item[5]) if len(item) > 5 else None
                    if None in (open_, close, high, low):
                        continue
                    rows.append(_stock_row(ts, open_, high, low, close, volume))
                except (TypeError, ValueError, IndexError):
                    continue
            if not rows:
                continue
            if target_ms:
                rows = _group(rows, target_ms)
            return rows[-int(limit):]
        except (httpx.HTTPError, OSError, ValueError) as exc:
            last_error = exc
            continue
    if last_error:
        log.debug("A股 K线失败 %s %s: %s", code, interval, last_error)
    return []


class CnStockSource(DataSource):
    name = "cn_stock"

    def __init__(self, items, status_cb):
        self.items = [it for it in items if it.source == "cn_stock"]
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
            error_count=self._errors, detail=f"codes:{len(self.items)}",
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
        self._task = asyncio.create_task(self._run(), name="cn-stock")
        log.info("[cn_stock] 启动：%d 个 A 股", len(self.items))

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
                codes = list(dict.fromkeys(it.symbol for it in self.items))
                quotes = await fetch_quotes(self._client, codes)
                now = now_ms()
                emitted = 0
                for item in self.items:
                    quote = quotes.get(item.symbol)
                    if quote is None or self._emit is None:
                        continue
                    self._emit(Tick(
                        key=item.key, source=self.name, symbol=item.symbol,
                        market=item.market, price=quote["price"],
                        change_pct=quote.get("change_pct"),
                        volume=quote.get("amount"),
                        quality=QUALITY_REALTIME, session="closed" if quote.get("stale") else "regular",
                        ts_exchange=now,
                        extra={
                            "currency": quote.get("currency"),
                            "prev_close": quote.get("prev_close"),
                            "open": quote.get("open"),
                            "high": quote.get("high"),
                            "low": quote.get("low"),
                            "volume": quote.get("volume"),
                            "turnover": quote.get("amount"),
                            "turnover_pct": quote.get("turnover_pct"),
                            "amplitude": quote.get("amplitude"),
                            "market_cap": quote.get("mcap"),
                            "float_mcap": quote.get("float_mcap"),
                            "pe_ttm": quote.get("pe"),
                            "pb": quote.get("pb"),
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
                log.warning("[cn_stock] 行情失败: %s", exc)
            await asyncio.sleep(3)
