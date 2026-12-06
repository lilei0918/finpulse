"""美股 / 港股行情源：腾讯实时报价 + Yahoo K 线。

规则参考 simonlin1212/global-stock-data（Apache-2.0）的腾讯 / Yahoo 端点。
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Optional

import httpx

from ..market_sessions import session_for
from ..models import QUALITY_REALTIME, SourceStatus, Tick
from .base import DataSource, EmitFn, now_ms

log = logging.getLogger(__name__)

QUOTE_URL = "https://qt.gtimg.cn/q="
SINA_QUOTE = "https://hq.sinajs.cn/list="
CNBC_QUOTE = "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
_EXTENDED_CACHE: tuple[float, dict[str, dict]] = (0.0, {})
_EXTENDED_TTL = 10.0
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
            # 腾讯港股字段 35 实际是价格，不是币种；统一按市场标注币种。
            "currency": "HKD" if market == "hk" else "USD",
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


def _extended_fresh(text: str, now_et, session: str = "") -> bool:
    """新浪扩展时间形如 `Dec 03 07:17PM EST`；只接受当前时段附近的日期。

    盘前/盘后要求美东当天；23/5 夜盘跨午夜，允许前一天 21:00 之后的报价。
    """
    try:
        stamp = " ".join(str(text).split()[:-1])
        parsed = datetime.strptime(f"{now_et.year} {stamp}", "%Y %b %d %I:%M%p")
        today = now_et.date()
        if parsed.date() == today:
            return True
        if session == "overnight" and parsed.date() == today - timedelta(days=1):
            return True
        return False
    except (TypeError, ValueError):
        return False


async def _cnbc_extended(client: httpx.AsyncClient, symbols: list[str],
                       session: str, now: float) -> dict[str, dict]:
    """新浪不可用时的盘前/盘后兜底（CNBC ExtendedMktQuote）。"""
    want = {"pre": "PRE_MKT", "post": "POST_MKT", "overnight": "OVERNIGHT"}.get(session)
    if not want:
        return {}
    try:
        response = await client.get(
            CNBC_QUOTE,
            params={
                "symbols": ",".join(symbols[:40]), "requestMethod": "itv",
                "noform": "1", "partnerId": "2", "fund": "1",
                "exthrs": "1", "output": "json", "events": "1",
            },
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        response.raise_for_status()
        quotes = (((response.json().get("FormattedQuoteResult") or {})
                   .get("FormattedQuote")) or [])
        out: dict[str, dict] = {}
        for quote in quotes:
            ext = quote.get("ExtendedMktQuote") or {}
            if str(ext.get("type") or "").upper() != want:
                continue
            regular = _num(quote.get("last"))
            price = _num(ext.get("last"))
            if regular is None or price is None or regular <= 0 or price <= 0:
                continue
            symbol = str(quote.get("symbol") or "").upper()
            if not symbol:
                continue
            out[symbol] = {
                "session": session,
                "price": price,
                "change_pct": (price / regular - 1) * 100,
                "regular_price": regular,
                "ts": int(now * 1000),
            }
        return out
    except (httpx.HTTPError, OSError, ValueError, KeyError) as exc:
        log.debug("CNBC 盘前/盘后行情失败: %s", exc)
        return {}


async def fetch_extended_quotes(client: httpx.AsyncClient,
                                 items: list,
                                 *,
                                 use_cache: bool = True) -> dict[str, dict]:
    """美股盘前/盘后价（新浪 gb_ 接口）；仅在 pre/post 时段返回。

    腾讯 qt 只有常规时段价，盘前盘后会显示前收；新浪字段 21-23 是
    扩展时段最新价/涨跌额/涨跌幅，这里用「扩展价 / 常规收盘价」重算
    同一口径的涨跌幅。

    `use_cache=False` 时既不读也不写进程内缓存：批量端点按 ticker 分块调用时，
    全局缓存是「整批结果」语义，写入会让行情主循环拿到残缺集合。
    """
    global _EXTENDED_CACHE
    symbols = [str(it.symbol or "").upper() for it in items if it.market == "us"]
    symbols = [s for s in symbols if re.fullmatch(r"[A-Z0-9.-]{1,10}", s)]
    if not symbols:
        return {}
    now = time.time()
    try:
        now_et = datetime.now(ZoneInfo("America/New_York"))
        session = session_for("us", int(now * 1000)).get("session")
    except Exception as exc:  # noqa: BLE001 - 时区数据缺失不能拖垮整个行情循环
        log.warning("盘前/盘后时段判定失败: %s", exc)
        return {}
    if session not in ("pre", "post", "overnight"):
        return {}
    cached_at, cached = _EXTENDED_CACHE
    if use_cache and cached and now - cached_at < _EXTENDED_TTL:
        return cached
    try:
        response = await client.get(
            SINA_QUOTE + ",".join(f"gb_{s.lower()}" for s in symbols),
            headers={"Referer": "https://finance.sina.com.cn",
                     "User-Agent": "Mozilla/5.0"},
            timeout=8,
        )
        response.raise_for_status()
        text = response.content.decode("gbk", errors="replace")
        out: dict[str, dict] = {}
        for line in text.splitlines():
            match = re.match(r'var hq_str_gb_([a-z0-9.\-]+)="(.*)";', line.strip())
            if not match:
                continue
            fields = match.group(2).split(",")
            if len(fields) < 24:
                continue
            if not _extended_fresh(fields[24] if len(fields) > 24 else "", now_et, session):
                continue
            regular = _num(fields[1])
            extended = _num(fields[21])
            if regular is None or extended is None or extended <= 0 or regular <= 0:
                continue
            symbol = match.group(1).upper()
            out[symbol] = {
                "session": session,
                "price": extended,
                "change_pct": (extended / regular - 1) * 100,
                "regular_price": regular,
                "ts": int(now * 1000),
            }
        if out:
            if use_cache:
                _EXTENDED_CACHE = (now, out)
            return out
        fallback = await _cnbc_extended(client, symbols, session, now)
        if use_cache:
            _EXTENDED_CACHE = (now, fallback)
        return fallback
    except (httpx.HTTPError, OSError, ValueError) as exc:
        log.warning("新浪盘前/盘后行情失败: %s", exc)
        fallback = await _cnbc_extended(client, symbols, session, now)
        if use_cache:
            _EXTENDED_CACHE = (now, fallback)
        return fallback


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
            # Yahoo 限制：1m 最多 7d，5/15/30m 最多 60d；3mo 会 422。
            "1m": "5d", "5m": "60d", "15m": "60d", "30m": "60d",
            "1h": "2y",
            # range=max 会退化成 170 个季度点，1d/1w/1M 数据相同；
            # 用 period1=0 + period2=now 才能拿到全历史且保持周期粒度。
            "1d": "period", "1w": "period", "1M": "period",
        }[interval]
        return y, range_, None
    if interval == "3m":
        return "1m", "5d", 3 * 60_000
    mapping = {"2h": "60m", "4h": "60m", "6h": "60m", "8h": "60m", "12h": "60m"}
    if interval in mapping:
        return mapping[interval], "2y", MINUTE_MS[interval]
    if interval == "3d":
        return "1d", "period", 3 * 86_400_000
    if interval == "1y":
        return "1mo", "period", 365 * 86_400_000
    return "1d", "period", None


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


async def fetch_klines_with_source(client: httpx.AsyncClient, item, interval: str,
                                   limit: int) -> tuple[list, str]:
    """美股/港股 K 线统一走 Yahoo。

    腾讯只有美股/港股日/周/月线，盘中 K 线接口不可用；如果按周期混用
    腾讯/Yahoo，同一标的在 1d 和 4h 会显示不同来源。统一 Yahoo 后所有
    周期来源一致；腾讯负责实时行情/搜索，盘前盘后由新浪扩展行情提供。
    A股仍由 `stock_cn` 走腾讯。
    """
    rows = await fetch_klines(client, item, interval, limit)
    return rows, "global-yahoo"


async def fetch_klines(client: httpx.AsyncClient, item, interval: str, limit: int) -> list:
    y_interval, range_, target_ms = _interval(interval)
    symbol = yahoo_symbol(item)
    try:
        params: dict[str, object] = {"interval": y_interval}
        # 美股盘中 K 线包含盘前/盘后，才能画预/后标记并解释扩展时段价格。
        if interval in ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h"):
            params["includePrePost"] = "true"
        if range_ == "period":
            params["period1"] = 0
            params["period2"] = int(time.time())
        else:
            params["range"] = range_
        response = await client.get(
            f"{YAHOO_CHART}/{symbol}",
            params=params,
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
                quotes, extended = await asyncio.gather(
                    fetch_quotes(self._client, self.items),
                    fetch_extended_quotes(self._client, self.items),
                )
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
                            "extended": extended.get(str(item.symbol or "").upper()),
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


_YAHOO_EXT_CACHE: dict[str, tuple[float, Optional[dict]]] = {}
_YAHOO_EXT_TTL = 15.0


async def fetch_yahoo_extended(client: httpx.AsyncClient, item) -> Optional[dict]:
    """用 Yahoo 1m 盘前/盘后 K 线补出扩展时段最新价。

    腾讯/新浪在部分标的（如 MSTR）扩展行情缺失时，Yahoo 的
    includePrePost 分钟线仍能给出盘后成交；这里只读取真实最后一根
    K 线，并与同一交易日的常规收盘价计算涨跌幅。
    """
    symbol = yahoo_symbol(item)
    cached_at, cached = _YAHOO_EXT_CACHE.get(symbol, (0.0, None))
    now = time.time()
    if cached_at and now - cached_at < _YAHOO_EXT_TTL:
        return cached
    try:
        response = await client.get(
            f"{YAHOO_CHART}/{symbol}",
            params={"interval": "1m", "range": "1d", "includePrePost": "true"},
            headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"},
            timeout=12,
        )
        response.raise_for_status()
        chart = ((response.json().get("chart") or {}).get("result") or [None])[0] or {}
        meta = chart.get("meta") or {}
        periods = meta.get("currentTradingPeriod") or {}
        regular = periods.get("regular") or {}
        regular_start = _num(regular.get("start"))
        regular_end = _num(regular.get("end"))
        timestamps = chart.get("timestamp") or []
        quote = (((chart.get("indicators") or {}).get("quote") or [{}])[0])
        closes = quote.get("close") or []
        pairs = [(int(ts), _num(closes[i]) if i < len(closes) else None)
                 for i, ts in enumerate(timestamps)]
        pairs = [(ts, price) for ts, price in pairs if price is not None and ts > 0]
        if not pairs or regular_start is None or regular_end is None:
            _YAHOO_EXT_CACHE[symbol] = (now, None)
            return None
        last_ts, last_price = pairs[-1]
        if last_ts >= regular_end:
            session = "post"
            regular_price = _num(meta.get("regularMarketPrice")) or _num(meta.get("previousClose"))
        elif last_ts < regular_start:
            session = "pre"
            regular_price = _num(meta.get("previousClose"))
        else:
            _YAHOO_EXT_CACHE[symbol] = (now, None)
            return None
        if regular_price is None or regular_price <= 0 or last_price is None or last_price <= 0:
            _YAHOO_EXT_CACHE[symbol] = (now, None)
            return None
        out = {
            "session": session,
            "price": last_price,
            "change_pct": (last_price / regular_price - 1) * 100,
            "regular_price": regular_price,
            "ts": last_ts * 1000,
        }
        _YAHOO_EXT_CACHE[symbol] = (now, out)
        return out
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
        log.debug("Yahoo 扩展行情失败 %s: %s", symbol, exc)
        _YAHOO_EXT_CACHE[symbol] = (now, None)
        return None


def current_daily_row(bars: list, tick: Optional[dict], interval: str) -> list:
    """日线补上「今天尚未被 Yahoo 聚合」的真实当日常规时段 OHLC。

    Yahoo 日线在盘后通常仍只返回到前一交易日，图表会停在昨收，
    与实时报价（如 MSTR 64.40 vs 70.96）不一致。这里只使用当前快照里
    真实的今开/最高/最低/收盘/成交量，不合成任何字段；无字段则不补。
    """
    if interval != "1d" or not bars or not tick:
        return bars
    try:
        now_et = datetime.now(ZoneInfo("America/New_York"))
    except Exception:  # noqa: BLE001
        return bars
    if now_et.weekday() >= 5 or (now_et.hour, now_et.minute) < (9, 30):
        return bars
    try:
        last_date = datetime.fromtimestamp(int(bars[-1][0]) / 1000, ZoneInfo("America/New_York")).date()
    except (TypeError, ValueError, OSError):
        return bars
    if last_date >= now_et.date():
        return bars
    extra = tick.get("extra") or {}
    close = _num(tick.get("price"))
    open_ = _num(extra.get("open"))
    high = _num(extra.get("high"))
    low = _num(extra.get("low"))
    if close is None or close <= 0 or open_ is None or high is None or low is None:
        return bars
    volume = _num(extra.get("volume"))
    start = datetime(now_et.year, now_et.month, now_et.day, 9, 30, tzinfo=ZoneInfo("America/New_York"))
    return bars + [_stock_row(int(start.timestamp() * 1000), open_, high, low, close, volume)]


_PROFILE_CACHE: dict[str, tuple[float, Optional[dict]]] = {}
_PROFILE_TTL = 3_600.0
_EM_SURVEY = "https://emweb.securities.eastmoney.com/PC_HSF10/CompanySurvey/PageAjax"
_EM_CONCEPT = "https://emweb.securities.eastmoney.com/PC_HSF10/CoreConception/PageAjax"
_EM_HK_PROFILE = "https://emweb.securities.eastmoney.com/PC_HKF10/CompanyProfile/PageAjax"


def _clean_text(value) -> str:
    return " ".join(str(value or "").split())


async def fetch_stock_profile(client: httpx.AsyncClient, item) -> Optional[dict]:
    """A股/港股公司资料：东方财富 F10（腾讯报价只覆盖行情字段）。

    返回公司简介、行业、概念板块、上市日期、员工数等；只缓存真实返回，
    失败时返回 None，前端回退本地分类与静态简介。
    """
    market = str(getattr(item, "market", "") or "")
    symbol = str(getattr(item, "symbol", "") or "")
    if market not in ("cn", "hk") or not symbol:
        return None
    cache_key = f"{market}:{symbol}"
    cached_at, cached = _PROFILE_CACHE.get(cache_key, (0.0, None))
    now = time.time()
    if cached_at and now - cached_at < _PROFILE_TTL:
        return cached
    headers = {"Referer": "https://emweb.securities.eastmoney.com/", "User-Agent": "Mozilla/5.0"}
    try:
        if market == "cn":
            prefix = "SH" if symbol.startswith(("6", "5", "9")) else "SZ"
            code = f"{prefix}{symbol}"
            survey_r, concept_r = await asyncio.gather(
                client.get(_EM_SURVEY, params={"code": code}, headers=headers, timeout=12),
                client.get(_EM_CONCEPT, params={"code": code}, headers=headers, timeout=12),
            )
            survey_r.raise_for_status()
            concept_r.raise_for_status()
            survey = (survey_r.json().get("jbzl") or [{}])[0] or {}
            listing = (survey_r.json().get("fxxg") or [{}])[0] or {}
            boards = concept_r.json().get("ssbk") or []
            concepts = []
            for board in boards:
                name = _clean_text(board.get("BOARD_NAME"))
                if name and name not in concepts:
                    concepts.append(name)
            data = {
                "available": True,
                "source": "东方财富",
                "name": _clean_text(survey.get("ORG_NAME") or survey.get("SECURITY_NAME_ABBR")),
                "brief": _clean_text(survey.get("ORG_PROFILE")),
                "industry": _clean_text(survey.get("EM2016") or survey.get("INDUSTRYCSRC1")),
                "concepts": concepts[:10],
                "listing_date": _clean_text(listing.get("LISTING_DATE"))[:10],
                "employees": survey.get("EMP_NUM"),
                "website": _clean_text(survey.get("ORG_WEB")),
                "region": _clean_text(survey.get("PROVINCE")),
            }
        else:
            code = re.sub(r"\D", "", symbol).zfill(5)
            response = await client.get(_EM_HK_PROFILE, params={"code": code}, headers=headers, timeout=12)
            response.raise_for_status()
            payload = response.json()
            gszl = payload.get("gszl") or {}
            zqzl = payload.get("zqzl") or {}
            data = {
                "available": True,
                "source": "东方财富",
                "name": _clean_text(gszl.get("gsmc") or zqzl.get("zqjc")),
                "brief": _clean_text(gszl.get("gsjs")),
                "industry": _clean_text(gszl.get("sshy")),
                "concepts": [],
                "listing_date": _clean_text(zqzl.get("ssrq"))[:10],
                "employees": gszl.get("ygrs"),
                "website": _clean_text(gszl.get("gswz")),
                "region": _clean_text(gszl.get("zcd")),
            }
        _PROFILE_CACHE[cache_key] = (now, data)
        return data
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as exc:
        log.debug("东方财富公司资料失败 %s: %s", symbol, exc)
        _PROFILE_CACHE[cache_key] = (now, None)
        return None
