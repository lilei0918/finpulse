"""个股历史资讯：Google News RSS + 本地 SQLite + 动态日期分片。

设计约束：
- 只使用 Google News RSS Search（无需 API Key），美国英文版与中国大陆简体版分别记录；
- 时间以 RSS ``pubDate`` 为唯一主排序，数据库查询固定
  ``ORDER BY published_at DESC, id DESC``；
- 首次回补 30 天，按 7 天窗口从新到旧查询；单窗 >= 90 条继续二分到 1 天；
- 本地优先：API 立即返回已有数据，网络回补在后台任务执行；
- 历史永久保留，不随现有 400 天清理删除。
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Iterable
from urllib.parse import urlencode
from xml.etree import ElementTree as ET

import httpx

from .symbols import normalize_symbol, symbol_aliases

log = logging.getLogger(__name__)

GOOGLE_NEWS = "https://news.google.com/rss/search"
REGIONS = {
    "en": {"hl": "en-US", "gl": "US", "ceid": "US:en"},
    "zh": {"hl": "zh-CN", "gl": "CN", "ceid": "CN:zh-Hans"},
}
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 FINPULSE/2.0"

# 只允许以下核心媒体进入历史库。Google News RSS 的 source 字段并不保证
# source: 查询严格生效，因此服务端再做一次 canonical 过滤。
EN_SOURCES: tuple[str, ...] = (
    "Reuters", "Bloomberg", "WSJ", "Financial Times", "CNBC", "Yahoo Finance",
    "MarketWatch", "Barron's", "Benzinga", "Seeking Alpha", "Investing.com",
    "Nikkei Asia", "The Information", "DigiTimes", "SemiAnalysis",
)
ZH_SOURCES: tuple[str, ...] = (
    "财联社", "华尔街见闻", "财新网", "第一财经", "证券时报", "东方财富",
    "新浪财经", "界面新闻", "每日经济新闻", "智通财经", "格隆汇",
    "富途资讯", "集微网", "科创板日报",
)
ALLOWED_SOURCES: tuple[str, ...] = EN_SOURCES + ZH_SOURCES

SOURCE_HOMES: dict[str, str] = {
    "Reuters": "https://www.reuters.com/",
    "Bloomberg": "https://www.bloomberg.com/",
    "WSJ": "https://www.wsj.com/",
    "Financial Times": "https://www.ft.com/",
    "CNBC": "https://www.cnbc.com/",
    "Yahoo Finance": "https://finance.yahoo.com/",
    "MarketWatch": "https://www.marketwatch.com/",
    "Barron's": "https://www.barrons.com/",
    "Benzinga": "https://www.benzinga.com/",
    "Seeking Alpha": "https://seekingalpha.com/",
    "Investing.com": "https://www.investing.com/",
    "Nikkei Asia": "https://asia.nikkei.com/",
    "The Information": "https://www.theinformation.com/",
    "DigiTimes": "https://www.digitimes.com/",
    "SemiAnalysis": "https://www.semianalysis.com/",
    "财联社": "https://www.cls.cn/",
    "华尔街见闻": "https://wallstreetcn.com/",
    "财新网": "https://www.caixin.com/",
    "第一财经": "https://www.yicai.com/",
    "证券时报": "https://www.stcn.com/",
    "东方财富": "https://www.eastmoney.com/",
    "新浪财经": "https://finance.sina.com.cn/",
    "界面新闻": "https://www.jiemian.com/",
    "每日经济新闻": "https://www.nbd.com.cn/",
    "智通财经": "https://www.zhitongcaijing.com/",
    "格隆汇": "https://www.gelonghui.com/",
    "富途资讯": "https://news.futunn.com/",
    "集微网": "https://www.laoyaoba.com/",
    "科创板日报": "https://www.chinastarmarket.cn/",
}


def source_home(source: str) -> str:
    return SOURCE_HOMES.get(source, "")


def _source_key(value: str) -> str:
    value = (value or "").strip().lower()
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", value)

_EN_SOURCE_KEYS = {
    "reuters": "Reuters",
    "bloomberg": "Bloomberg", "bloombergcom": "Bloomberg", "bloombergnews": "Bloomberg",
    "wsj": "WSJ", "wallstreetjournal": "WSJ", "thewallstreetjournal": "WSJ",
    "financialtimes": "Financial Times", "ft": "Financial Times",
    "cnbc": "CNBC", "cnbccom": "CNBC",
    "yahoofinance": "Yahoo Finance", "yahoofinancecanada": "Yahoo Finance",
    "marketwatch": "MarketWatch", "marketwatchcom": "MarketWatch",
    "barrons": "Barron's",
    "benzinga": "Benzinga",
    "seekingalpha": "Seeking Alpha", "seekingalphacom": "Seeking Alpha",
    "investingcom": "Investing.com", "investing": "Investing.com",
    "nikkeiasia": "Nikkei Asia", "nikkei": "Nikkei Asia",
    "theinformation": "The Information",
    "digitimes": "DigiTimes", "digitimesasia": "DigiTimes",
    "semianalysis": "SemiAnalysis",
}
_ZH_SOURCE_KEYS = {
    "财联社": "财联社", "华尔街见闻": "华尔街见闻", "财新网": "财新网", "财新": "财新网",
    "第一财经": "第一财经", "证券时报": "证券时报", "东方财富": "东方财富",
    "东方财富网": "东方财富", "新浪财经": "新浪财经", "界面新闻": "界面新闻",
    "界面": "界面新闻", "每日经济新闻": "每日经济新闻", "每经": "每日经济新闻",
    "智通财经": "智通财经", "格隆汇": "格隆汇",
    "富途资讯": "富途资讯", "富途": "富途资讯", "集微网": "集微网",
    "科创板日报": "科创板日报",
}

def canonical_source(value: str) -> str | None:
    key = _source_key(value)
    if not key:
        return None
    if key in _EN_SOURCE_KEYS:
        return _EN_SOURCE_KEYS[key]
    if key in _ZH_SOURCE_KEYS:
        return _ZH_SOURCE_KEYS[key]
    # 媒体名常带后缀（CNBC.com、Bloomberg News 等）；只接受明确前缀。
    for prefix, canonical in _EN_SOURCE_KEYS.items():
        if len(prefix) >= 4 and key.startswith(prefix):
            return canonical
    for alias, canonical in _ZH_SOURCE_KEYS.items():
        if alias in key:
            return canonical
    return None

USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 FINPULSE/2.0"
MAX_ITEMS_PER_QUERY = 100
SPLIT_THRESHOLD = 90
WINDOW_DAYS = 7
HISTORY_DAYS = 30
INCREMENTAL_DAYS = 3
SYNC_TTL = 15 * 60


@dataclass(slots=True)
class HistoryItem:
    id: str
    symbol: str
    title: str
    summary: str
    url: str
    source: str
    lang: str
    region: str
    published_at: int
    relevance: str
    dedupe_key: str
    event_key: str
    source_url: str = ""


def _norm_title(value: str) -> str:
    value = re.sub(r"<[^>]*>", "", html.unescape(value or ""))
    value = re.sub(r"\s+", " ", value).strip().lower()
    return re.sub(r"[^\w\u4e00-\u9fff ]+", " ", value).strip()


def _event_key(title: str) -> str:
    words = [word for word in _norm_title(title).split() if len(word) >= 2]
    return hashlib.sha1(" ".join(words[:12]).encode("utf-8")).hexdigest()[:20]


def _parse_pub(raw: str) -> int:
    raw = (raw or "").strip()
    if not raw:
        return 0
    try:
        parsed = parsedate_to_datetime(raw)
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return int(parsed.timestamp())
    except (TypeError, ValueError, OverflowError):
        pass
    return 0


def _strip(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", "", html.unescape(value or ""))).strip()


def _sha(seed: str) -> str:
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()[:24]


def parse_rss_with_count(text: str, symbol: str, lang: str, region: str,
                         aliases: tuple[str, ...] = ()) -> tuple[list[HistoryItem], int]:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError("rss_parse_error") from exc
    items: list[HistoryItem] = []
    raw_count = 0
    for node in root.findall(".//item"):
        title = _strip(node.findtext("title") or "")
        link = (node.findtext("link") or "").strip()
        guid = (node.findtext("guid") or "").strip()
        if not title or not link:
            continue
        published = _parse_pub(node.findtext("pubDate") or "")
        if not published:
            continue
        raw_count += 1
        summary = _strip(node.findtext("description") or "")
        source_node = node.find("source")
        source_raw = _strip(node.findtext("source") or "")
        source_url = (source_node.attrib.get("url") if source_node is not None else "") or ""
        source = canonical_source(source_raw)
        if not source:
            continue
        if source_raw and title.endswith(f" - {source_raw}"):
            title = title[: -len(f" - {source_raw}")].rstrip()
        # 地区版本与实际文章语言分开记录：中文版也可能收录英文原文。
        actual_lang = "zh" if re.search(r"[\u4e00-\u9fff]", f"{title} {summary}") else "en"
        haystack = f"{title} {summary}".lower()
        hit = any(alias and alias.lower() in haystack for alias in aliases) or symbol.lower() in haystack
        if not hit:
            continue
        title_norm = _norm_title(title)
        source_key = source.lower().strip()
        dedupe_key = _sha(f"{title_norm}|{source_key}")
        article_id = _sha(guid or link or f"{title}|{source}|{published}")
        items.append(HistoryItem(
            id=article_id,
            symbol=symbol,
            title=title[:500],
            summary=summary[:2000],
            url=link,
            source=source[:160],
            lang=actual_lang,
            region=region,
            published_at=published,
            relevance="direct",
            dedupe_key=dedupe_key,
            event_key=_event_key(title),
            source_url=source_url[:500],
        ))
    return items, raw_count


def parse_rss(text: str, symbol: str, lang: str, region: str,
              aliases: tuple[str, ...] = ()) -> list[HistoryItem]:
    return parse_rss_with_count(text, symbol, lang, region, aliases)[0]


def query_terms(ticker: str, lang: str, aliases: tuple[str, ...],
                display_name: str = "", market: str = "") -> list[str]:
    """构造 Google News 关键词；US 用代码/英文名，A/HK 用中文名+代码。"""
    out: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> None:
        term = term.strip()
        key = term.lower()
        if term and key not in seen:
            seen.add(key)
            out.append(term)

    if market in ("cn", "hk"):
        if display_name:
            add(display_name)
        add(ticker)
        if lang == "en":
            for alias in aliases:
                if alias.isascii() and len(alias) >= 3:
                    add(alias)
    elif lang == "en":
        add(ticker)
        for alias in aliases:
            if alias.isascii() and len(alias) >= 3:
                add(alias)
    else:
        for alias in aliases:
            if not alias.isascii() and len(alias) >= 2:
                add(alias)
        add(ticker)
    return out[:4]


class HistoryNewsStore:
    """与现有资讯库共用 SQLite 文件，但独立表和连接，避免污染实时资讯表。"""

    def __init__(self, db_path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.Lock()
        self.conn = sqlite3.connect(self.db_path, timeout=15, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.execute("PRAGMA busy_timeout=15000")
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS stock_news (
                    id           TEXT PRIMARY KEY,
                    title        TEXT NOT NULL,
                    summary      TEXT NOT NULL DEFAULT '',
                    url          TEXT NOT NULL,
                    source       TEXT NOT NULL DEFAULT '',
                    lang         TEXT NOT NULL,
                    region       TEXT NOT NULL,
                    published_at INTEGER NOT NULL,
                    fetched_at   INTEGER NOT NULL,
                    relevance    TEXT NOT NULL DEFAULT 'direct',
                    dedupe_key   TEXT NOT NULL DEFAULT '',
                    event_key    TEXT NOT NULL DEFAULT '',
                    source_url   TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_stock_news_published
                    ON stock_news(published_at DESC, id DESC);
                CREATE INDEX IF NOT EXISTS idx_stock_news_dedupe
                    ON stock_news(dedupe_key);
                CREATE TABLE IF NOT EXISTS stock_news_symbols (
                    news_id TEXT NOT NULL,
                    symbol  TEXT NOT NULL,
                    PRIMARY KEY (news_id, symbol)
                );
                CREATE INDEX IF NOT EXISTS idx_stock_news_symbols_symbol
                    ON stock_news_symbols(symbol, news_id);
                CREATE TABLE IF NOT EXISTS stock_news_windows (
                    symbol      TEXT NOT NULL,
                    region      TEXT NOT NULL,
                    start_day   TEXT NOT NULL,
                    end_day     TEXT NOT NULL,
                    fetched_at  INTEGER NOT NULL,
                    count       INTEGER NOT NULL DEFAULT 0,
                    capped      INTEGER NOT NULL DEFAULT 0,
                    error       TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (symbol, region, start_day, end_day)
                );
                CREATE TABLE IF NOT EXISTS stock_news_meta (
                    symbol         TEXT PRIMARY KEY,
                    last_sync_at   INTEGER NOT NULL DEFAULT 0,
                    last_error     TEXT NOT NULL DEFAULT '',
                    coverage_start INTEGER
                );
                """
            )
            cols = [row[1] for row in self.conn.execute("PRAGMA table_info(stock_news)")]
            if "source_url" not in cols:
                self.conn.execute(
                    "ALTER TABLE stock_news ADD COLUMN source_url TEXT NOT NULL DEFAULT ''")
            self.conn.commit()

    def upsert(self, items: Iterable[HistoryItem]) -> int:
        rows = list(items)
        if not rows:
            return 0
        now = int(time.time())
        inserted = 0
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                for item in rows:
                    # 历史永久保留；本表不参与实时资讯的 400 天清理。
                    # 同一媒体/同一标题只保留一条；不同媒体的相似报道保留。
                    existing = None
                    if item.dedupe_key:
                        existing = self.conn.execute(
                            "SELECT id FROM stock_news WHERE dedupe_key=? LIMIT 1",
                            (item.dedupe_key,),
                        ).fetchone()
                    if existing:
                        # 同一媒体重复稿只存一条，但允许关联到多个股票。
                        self.conn.execute(
                            "INSERT OR IGNORE INTO stock_news_symbols (news_id, symbol) VALUES (?, ?)",
                            (existing["id"], item.symbol),
                        )
                        continue
                    cur = self.conn.execute(
                        """INSERT OR IGNORE INTO stock_news
                           (id, title, summary, url, source, lang, region,
                            published_at, fetched_at, relevance, dedupe_key, event_key, source_url)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (item.id, item.title, item.summary, item.url, item.source,
                         item.lang, item.region, item.published_at, now,
                         item.relevance, item.dedupe_key, item.event_key,
                         item.source_url or source_home(item.source)),
                    )
                    inserted += max(0, cur.rowcount)
                    self.conn.execute(
                        "INSERT OR IGNORE INTO stock_news_symbols (news_id, symbol) VALUES (?, ?)",
                        (item.id, item.symbol),
                    )
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
        return inserted

    def record_window(self, symbol: str, region: str, start_day: str, end_day: str,
                      count: int, capped: bool, error: str = "") -> None:
        with self._lock:
            self.conn.execute(
                """INSERT INTO stock_news_windows
                   (symbol, region, start_day, end_day, fetched_at, count, capped, error)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(symbol, region, start_day, end_day) DO UPDATE SET
                     fetched_at=excluded.fetched_at, count=excluded.count,
                     capped=excluded.capped, error=excluded.error""",
                (symbol, region, start_day, end_day, int(time.time()), count,
                 1 if capped else 0, error),
            )
            self.conn.commit()

    def window_done(self, symbol: str, region: str, start_day: str, end_day: str,
                    max_age: int) -> bool:
        with self._lock:
            row = self.conn.execute(
                "SELECT fetched_at, error FROM stock_news_windows "
                "WHERE symbol=? AND region=? AND start_day=? AND end_day=?",
                (symbol, region, start_day, end_day),
            ).fetchone()
        return bool(row and row["fetched_at"] >= int(time.time()) - max_age and not row["error"])

    def meta(self, symbol: str) -> dict[str, Any]:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM stock_news_meta WHERE symbol=?", (symbol,)
            ).fetchone()
            count = self.conn.execute(
                "SELECT COUNT(*) FROM stock_news_symbols WHERE symbol=?", (symbol,)
            ).fetchone()[0]
        return {**dict(row), "total": int(count)} if row else {
            "symbol": symbol, "last_sync_at": 0, "last_error": "", "coverage_start": None,
            "total": int(count),
        }

    def set_meta(self, symbol: str, last_error: str = "",
                 coverage_start: int | None = None,
                 last_sync_at: int | None = None) -> None:
        with self._lock:
            self.conn.execute(
                """INSERT INTO stock_news_meta (symbol, last_sync_at, last_error, coverage_start)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(symbol) DO UPDATE SET
                     last_sync_at=excluded.last_sync_at, last_error=excluded.last_error,
                     coverage_start=CASE
                       WHEN stock_news_meta.coverage_start IS NULL THEN excluded.coverage_start
                       WHEN excluded.coverage_start IS NULL THEN stock_news_meta.coverage_start
                       ELSE MIN(stock_news_meta.coverage_start, excluded.coverage_start)
                     END""",
                (symbol, int(time.time()) if last_sync_at is None else last_sync_at,
                 last_error[:300], coverage_start),
            )
            self.conn.commit()

    def query(self, symbol: str, days: int = 30, limit: int = 100, offset: int = 0,
              lang: str = "all", keyword: str = "", direct: bool = False,
              hide_similar: bool = False) -> dict[str, Any]:
        days = max(1, min(30, int(days)))
        limit = max(1, min(200, int(limit)))
        offset = max(0, int(offset))
        cutoff = int(time.time()) - days * 86400
        base_where = "s.symbol=? AND n.published_at >= ?"
        base_params: list[Any] = [symbol, cutoff]
        if direct:
            base_where += " AND n.relevance='direct'"
        keyword = keyword.strip()
        if keyword:
            base_where += " AND (n.title LIKE ? OR n.summary LIKE ?)"
            base_params.extend([f"%{keyword}%", f"%{keyword}%"])
        where = base_where
        params = list(base_params)
        if lang in ("en", "zh"):
            where += " AND n.lang=?"
            params.append(lang)
        with self._lock:
            total = self.conn.execute(
                f"SELECT COUNT(*) FROM stock_news n JOIN stock_news_symbols s ON n.id=s.news_id WHERE {where}",
                params,
            ).fetchone()[0]
            rows = self.conn.execute(
                f"""SELECT n.* FROM stock_news n
                    JOIN stock_news_symbols s ON n.id=s.news_id
                    WHERE {where}
                    ORDER BY n.published_at DESC, n.id DESC
                    LIMIT ? OFFSET ?""",
                params + [limit, offset],
            ).fetchall()
            en = self.conn.execute(
                f"SELECT COUNT(*) FROM stock_news n JOIN stock_news_symbols s ON n.id=s.news_id "
                f"WHERE {base_where} AND n.lang='en'", base_params,
            ).fetchone()[0]
            zh = self.conn.execute(
                f"SELECT COUNT(*) FROM stock_news n JOIN stock_news_symbols s ON n.id=s.news_id "
                f"WHERE {base_where} AND n.lang='zh'", base_params,
            ).fetchone()[0]
            last = self.conn.execute(
                f"SELECT MAX(n.published_at) FROM stock_news n JOIN stock_news_symbols s ON n.id=s.news_id WHERE {where}",
                params,
            ).fetchone()[0]
        items = [dict(row) for row in rows]
        for item in items:
            item["source_url"] = item.get("source_url") or source_home(item.get("source") or "")
        if hide_similar:
            seen: set[str] = set()
            deduped = []
            for item in items:
                key = item.get("event_key") or item["id"]
                if key in seen:
                    continue
                seen.add(key)
                deduped.append(item)
            items = deduped
        meta = self.meta(symbol)
        return {
            "symbol": symbol,
            "days": days,
            "total": int(total),
            "en_count": int(en),
            "zh_count": int(zh),
            "offset": offset,
            "limit": limit,
            "last_published_at": last,
            "last_sync_at": meta.get("last_sync_at") or 0,
            "coverage_start": meta.get("coverage_start"),
            "last_error": meta.get("last_error") or "",
            "items": items,
        }

    def close(self) -> None:
        with self._lock:
            self.conn.close()


def history_symbol(value: str) -> str | None:
    """US 合约/US 股票走现有别名；A/HK 数字代码保留原代码。"""
    ticker = normalize_symbol(value)
    if ticker:
        return ticker
    raw = re.sub(r"[^A-Z0-9.]", "", str(value or "").upper())
    raw = raw.removesuffix(".PERP").removesuffix("USDT").removesuffix(".US")
    return raw if 1 <= len(raw) <= 12 else None


class HistoryNewsService:
    def __init__(self, store: HistoryNewsStore, client: httpx.AsyncClient) -> None:
        self.store = store
        self.client = client
        self._tasks: dict[str, asyncio.Task] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._errors: dict[str, str] = {}
        self._sem = asyncio.Semaphore(4)
        self._closed = False

    def is_refreshing(self, symbol: str) -> bool:
        task = self._tasks.get(symbol)
        return bool(task and not task.done())

    def ensure(self, symbol: str, force: bool = False,
               display_name: str = "", market: str = "") -> str | None:
        ticker = history_symbol(symbol)
        if not ticker or self._closed:
            return None
        if not force:
            meta = self.store.meta(ticker)
            if meta.get("last_sync_at", 0) > time.time() - SYNC_TTL:
                return ticker
        task = self._tasks.get(ticker)
        if task and not task.done():
            return ticker
        self._tasks[ticker] = asyncio.create_task(
            self._run(ticker, force, display_name, market))
        return ticker

    async def _run(self, ticker: str, force: bool, display_name: str, market: str) -> None:
        lock = self._locks.setdefault(ticker, asyncio.Lock())
        async with lock:
            self._errors.pop(ticker, None)
            try:
                await self._sync(ticker, force, display_name, market)
            except Exception as exc:  # noqa: BLE001 - 后台任务不能拖垮主服务
                self._errors[ticker] = f"{type(exc).__name__}"
                log.warning("历史资讯同步失败 %s: %s", ticker, type(exc).__name__)

    async def _fetch(self, ticker: str, lang: str, query: str,
                     after: str, before: str,
                     display_name: str = "", market: str = "") -> tuple[list[HistoryItem], int]:
        params = {
            "q": f"{query} after:{after} before:{before}",
            **REGIONS[lang],
        }
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                async with self._sem:
                    response = await self.client.get(
                        GOOGLE_NEWS, params=params,
                        headers={"User-Agent": USER_AGENT}, timeout=20,
                    )
                if response.status_code in (429, 403):
                    raise RuntimeError(f"google_news_{response.status_code}")
                response.raise_for_status()
                aliases = symbol_aliases().get(ticker, ())
                if market in ("cn", "hk") and display_name:
                    aliases = (display_name, ticker)
                # XML 解析是 CPU 工作，放到线程池，避免阻塞行情/WS 事件循环。
                return await asyncio.to_thread(
                    parse_rss_with_count, response.text, ticker, lang, lang, aliases)
            except (httpx.HTTPError, OSError, ValueError, RuntimeError) as exc:
                last_exc = exc
                await asyncio.sleep(min(4, 2 ** attempt))
        raise last_exc or RuntimeError("google_news_failed")

    async def _sync_window(self, ticker: str, lang: str, start, end, force: bool,
                           display_name: str = "", market: str = "") -> list[HistoryItem]:
        if start >= end:
            return []
        key_start, key_end = start.date().isoformat(), end.date().isoformat()
        if not force and self.store.window_done(ticker, lang, key_start, key_end, SYNC_TTL):
            return []
        aliases = symbol_aliases().get(ticker, ())
        if market in ("cn", "hk") and display_name:
            aliases = (display_name, ticker)
        terms = query_terms(ticker, lang, aliases, display_name, market)
        if not terms:
            return []
        query = " OR ".join(f'"{term}"' for term in terms)
        try:
            items, raw_count = await self._fetch(
                ticker, lang, query, key_start, key_end, display_name, market)
        except Exception as exc:  # noqa: BLE001
            self.store.record_window(ticker, lang, key_start, key_end, 0, False,
                                     type(exc).__name__)
            raise
        self.store.record_window(ticker, lang, key_start, key_end, raw_count,
                                 raw_count >= SPLIT_THRESHOLD and (end - start).days <= 1)
        # 每个窗口落库一次：首次回补尚未全部结束时，前端也能本地优先看到数据。
        if items:
            await asyncio.to_thread(self.store.upsert, items)
        collected = list(items)
        if raw_count >= SPLIT_THRESHOLD and (end - start).days > 1:
            mid = start + (end - start) / 2
            mid = mid.replace(hour=0, minute=0, second=0, microsecond=0)
            if mid <= start:
                mid = start + timedelta(days=1)
            # 新的一半先查；再补旧的一半。
            collected.extend(await self._sync_window(ticker, lang, mid, end, force, display_name, market))
            collected.extend(await self._sync_window(ticker, lang, start, mid, force, display_name, market))
        return collected

    async def _sync(self, ticker: str, force: bool,
                     display_name: str = "", market: str = "") -> None:
        now = datetime.now(timezone.utc)
        end = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        meta = self.store.meta(ticker)
        # 首次回补 30 天；之后只增量重查最近 3 天，历史窗口永久保留。
        days = HISTORY_DAYS if (force or not meta.get("last_sync_at")) else INCREMENTAL_DAYS
        start = (end - timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
        all_items: list[HistoryItem] = []
        errors: list[str] = []
        cursor = end
        while cursor > start:
            begin = max(start, cursor - timedelta(days=WINDOW_DAYS))
            for lang in ("en", "zh"):
                try:
                    all_items.extend(await self._sync_window(
                        ticker, lang, begin, cursor, force, display_name, market))
                except Exception as exc:  # noqa: BLE001 - 单个时间窗失败不丢弃其它窗口
                    errors.append(type(exc).__name__)
                    log.warning("历史资讯窗口失败 %s %s %s: %s", ticker, lang, begin.date(), exc)
            cursor = begin
        inserted = await asyncio.to_thread(self.store.upsert, all_items)
        coverage = min((item.published_at for item in all_items), default=None)
        error_text = ",".join(sorted(set(errors)))[:300]
        # 首次回补若部分窗口失败，不把 last_sync_at 设成现在，否则 15 分钟内
        # 不会重试缺失的 30 天窗口；下一次进入会重新回补。
        if error_text and not meta.get("last_sync_at"):
            await asyncio.to_thread(self.store.set_meta, ticker, error_text, coverage, 0)
        else:
            await asyncio.to_thread(self.store.set_meta, ticker, error_text, coverage)
        if error_text:
            self._errors[ticker] = error_text
        log.info("历史资讯 %s: 抓取 %d 条，新增 %d 条，窗口错误 %s",
                 ticker, len(all_items), inserted, error_text or "无")

    async def stop(self) -> None:
        self._closed = True
        for task in self._tasks.values():
            task.cancel()
        for task in self._tasks.values():
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
