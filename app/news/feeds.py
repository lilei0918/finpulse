"""新闻抓取：财联社电报 + RSS（与 newsboard / trading-news-hub 相同的源）。

只用标准库解析 XML，不引入 feedparser；CLS 使用其网页端的签名接口。
所有抓取都是只读 GET。
"""
from __future__ import annotations

import asyncio
import hashlib
import html
import logging
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 FINPULSE/2.0"
)
TIMEOUT = 12.0

# 被上游限流时进入冷却：429/403/503 继续每轮重试只会延长对方的封禁，
# 也会把日志刷满。冷却时长优先取 Retry-After，其次用默认值，并加抖动。
COOLDOWN_CODES = (403, 429, 503)
DEFAULT_COOLDOWN_S = 600.0
MAX_COOLDOWN_S = 3_600.0


def _retry_after_seconds(response: httpx.Response) -> float | None:
    """解析 Retry-After（秒数或 HTTP 日期）。解析失败返回 None。"""
    raw = (response.headers.get("Retry-After") or "").strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


@dataclass(slots=True)
class Feed:
    id: str
    name: str
    category: str
    lang: str
    url: str = ""
    kind: str = "rss"  # rss | cls


# 与 newsboard 默认启用的 7 个源一致（去掉了重复/失效/离题源）。
FEEDS: tuple[Feed, ...] = (
    Feed("cls", "财联社电报", "cn", "zh", kind="cls"),
    Feed("bloomberg-mkts", "Bloomberg Markets", "markets", "en",
         "https://feeds.bloomberg.com/markets/news.rss"),
    Feed("cnbc-finance", "CNBC Finance", "markets", "en",
         "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"),
    Feed("seekingalpha", "Seeking Alpha", "markets", "en",
         "https://seekingalpha.com/market_currents.xml"),
    Feed("benzinga", "Benzinga", "markets", "en",
         "https://www.benzinga.com/feed"),
    Feed("coindesk", "CoinDesk", "crypto", "en",
         "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    Feed("cointelegraph", "CoinTelegraph", "crypto", "en",
         "https://cointelegraph.com/rss"),
)


@dataclass(slots=True)
class NewsItem:
    id: str
    title: str
    summary: str
    url: str
    source: str
    source_id: str
    category: str
    lang: str
    published_at: int
    tier: str = "normal"


def strip_html(value: str) -> str:
    s = re.sub(r"<[^>]*>", "", value or "")
    s = html.unescape(s)
    return re.sub(r"\s+", " ", s).strip()


def _parse_date(raw: str) -> int:
    if not raw:
        return 0
    raw = raw.strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except ValueError:
        pass
    # RFC 822 / RFC 2822（RSS 常见）：
    # "Wed, 25 Nov 2026 21:55:27 +0000"、"Wed, 25 Nov 2026 18:23:07 -0500"
    try:
        dt = parsedate_to_datetime(raw)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
    except (TypeError, ValueError):
        pass
    for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%a, %d %b %Y %H:%M:%S",
                "%a, %d %b %Y %H:%M %Z"):
        try:
            return int(datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            continue
    return 0


def _make_id(feed_id: str, guid_or_link: str, title: str) -> str:
    seed = guid_or_link or title
    h = hashlib.md5(seed.encode("utf-8")).hexdigest()[:16]
    return f"{feed_id}:{h}"


_BREAKING_WORDS = (
    "breaking", "plunge", "plunges", "crash", "crashes", "halt", "halted",
    "circuit breaker", "default", "bankrupt", "bankruptcy", "margin call",
    "flash crash", "bank run", "contagion",
)
_IMPORTANT_WORDS = (
    "fed", "fomc", "rate cut", "rate hike", "inflation", "cpi", "ppi",
    "payrolls", "jobs report", "tariff", "tariffs", "guidance", "earnings",
    "revenue", "acquisition", "acquire", "merger", "buyback", "downgrade",
    "upgrade", "lawsuit", "probe", "investigation", "antitrust",
    "export control", "export ban", "shortage", "recall", "layoffs", "stake",
    "ipo", "record high", "record low", "all-time high", "surge", "soar",
    "slump", "tumble", "sanction", "sanctions", "ceasefire",
)


def _contains_word(lower: str, word: str) -> bool:
    idx = lower.find(word)
    while idx >= 0:
        left_ok = idx == 0 or not lower[idx - 1].isalpha()
        end = idx + len(word)
        right_ok = end >= len(lower) or not lower[end].isalpha()
        if left_ok and right_ok:
            return True
        idx = lower.find(word, idx + 1)
    return False


def _tier(title: str) -> str:
    lower = title.lower()
    for w in _BREAKING_WORDS:
        if _contains_word(lower, w):
            return "breaking"
    for w in _IMPORTANT_WORDS:
        if _contains_word(lower, w):
            return "important"
    return "normal"


def parse_rss(xml: bytes, feed: Feed) -> list[NewsItem]:
    out: list[NewsItem] = []
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        log.warning("RSS 解析失败 %s: %s", feed.id, exc)
        return out

    nodes = []
    for node in root.iter():
        tag = node.tag.split("}")[-1].lower()
        if tag in ("item", "entry"):
            nodes.append(node)

    for item in nodes:
        fields: dict[str, str] = {}
        for child in item.iter():
            tag = child.tag.split("}")[-1].lower()
            if tag == "link":
                href = child.attrib.get("href")
                if href and not fields.get("link"):
                    fields["link"] = href
                elif (child.text or "").strip() and not fields.get("link"):
                    fields["link"] = (child.text or "").strip()
            elif tag in ("pubdate", "published", "updated", "date"):
                if not fields.get("pub_date"):
                    fields["pub_date"] = (child.text or "").strip()
            elif tag in ("description", "summary", "content"):
                if not fields.get("summary"):
                    fields["summary"] = child.text or ""
            elif tag == "guid":
                fields["guid"] = (child.text or "").strip()
            elif tag == "title":
                if not fields.get("title"):
                    fields["title"] = child.text or ""

        title = strip_html(fields.get("title", ""))[:300]
        summary = strip_html(fields.get("summary", ""))[:900]
        link = fields.get("link", "").strip()
        guid = fields.get("guid", "").strip()
        ts = _parse_date(fields.get("pub_date", "")) or int(time.time())
        if not title:
            continue
        out.append(NewsItem(
            id=_make_id(feed.id, guid or link, title), title=title, summary=summary,
            url=link, source=feed.name, source_id=feed.id, category=feed.category,
            lang=feed.lang, published_at=ts, tier=_tier(title),
        ))
    return out


def _url_encode_sorted(params: list[tuple[str, str]]) -> str:
    return "&".join(
        f"{urllib.parse.quote(k, safe='')}={urllib.parse.quote(v, safe='')}"
        for k, v in sorted(params, key=lambda p: p[0])
    )


def _cls_sign(params: list[tuple[str, str]]) -> str:
    text = _url_encode_sorted(params)
    sha1 = hashlib.sha1(text.encode("utf-8")).hexdigest()
    return hashlib.md5(sha1.encode("utf-8")).hexdigest()


def parse_cls(payload: dict, feed: Feed) -> list[NewsItem]:
    out: list[NewsItem] = []
    for o in (payload.get("data") or {}).get("roll_data") or []:
        if o.get("is_ad") == 1:
            continue
        title = strip_html(o.get("title") or "")
        summary = strip_html(o.get("brief") or o.get("content") or "")[:900]
        if not title:
            cut = min([x for x in (summary.find("。"), summary.find("；"),
                                   summary.find(";"), summary.find("\n")) if x > 8]
                      or [len(summary)])
            title = summary[: min(cut + 1, 160)]
        if not title:
            continue
        ts = int(float(o.get("ctime") or o.get("modified_time") or 0))
        if ts <= 0:
            continue
        url = o.get("shareurl") or f"https://www.cls.cn/detail/{o.get('id')}"
        tier = "normal"
        level = str(o.get("level") or "").upper()
        if level == "A":
            tier = "breaking"
        elif level == "B":
            tier = "important"
        out.append(NewsItem(
            id=f"cls:{o.get('id')}", title=title[:300], summary=summary,
            url=url, source=feed.name, source_id=feed.id, category="cn",
            lang="zh", published_at=ts, tier=tier,
        ))
    return out


class Fetcher:
    """并发抓取所有源；失败只记录健康状态，不影响其他源。"""

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._cls_last_time = 0
        # feed.id -> 冷却到期时刻（time.monotonic）。Fetcher 在整个采集循环里复用，
        # 所以冷却状态能跨轮生效。
        self._cooldown: dict[str, float] = {}

    async def __aenter__(self) -> "Fetcher":
        self._client = httpx.AsyncClient(
            # 必须校验 TLS：资讯正文会被渲染进前端，关掉校验等于允许中间人
            # 注入内容。实测 6 个源在系统 CA / certifi 下均可正常握手。
            timeout=TIMEOUT, follow_redirects=True,
            headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
        )
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def fetch_one(self, feed: Feed) -> list[NewsItem]:
        assert self._client is not None
        # 冷却期在入口处拦住：无论调用方是 fetch_all 还是单独抓某个源，
        # 都不会在限流窗口里继续发请求。
        if self.cooling_down(feed.id) > 0:
            return []
        try:
            if feed.kind == "cls":
                return await self._fetch_cls(feed)
            return await self._fetch_rss(feed)
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status in COOLDOWN_CODES:
                wait = _retry_after_seconds(exc.response) or DEFAULT_COOLDOWN_S
                wait = min(MAX_COOLDOWN_S, wait)
                # ±20% 抖动，避免多个源在同一个时刻一起回来继续撞限流。
                wait *= 1 + (hash(feed.id) % 40 - 20) / 100.0
                self._cooldown[feed.id] = time.monotonic() + wait
                log.warning("资讯源 %s 被限流 HTTP %s，冷却 %.0fs", feed.id, status, wait)
            else:
                log.warning("资讯源 %s 抓取失败: HTTP %s", feed.id, status)
            return []
        except Exception as exc:  # noqa: BLE001 - 单源失败不影响整体
            log.warning("资讯源 %s 抓取失败: %s", feed.id, exc)
            return []

    def cooling_down(self, feed_id: str) -> float:
        """返回剩余冷却秒数（0 表示可以请求）。"""
        until = self._cooldown.get(feed_id, 0.0)
        return max(0.0, until - time.monotonic())

    def cooldowns(self) -> dict[str, float]:
        return {k: round(v, 1) for k, v in
                ((k, self.cooling_down(k)) for k in self._cooldown) if v > 0}

    async def _fetch_rss(self, feed: Feed) -> list[NewsItem]:
        r = await self._client.get(feed.url)
        r.raise_for_status()
        head = r.content[:32].lower()
        if b"<html" in head or b"<!doctype" in head:
            log.warning("资讯源 %s 返回 HTML（可能被拦截）", feed.id)
            return []
        return parse_rss(r.content, feed)

    async def _fetch_cls(self, feed: Feed) -> list[NewsItem]:
        params = [
            ("app", "CailianpressWeb"), ("category", ""),
            ("last_time", str(self._cls_last_time) if self._cls_last_time else ""),
            ("os", "web"), ("refresh_type", "1"), ("rn", "30"), ("sv", "7.7.5"),
        ]
        query = _url_encode_sorted(params) + "&sign=" + _cls_sign(params)
        r = await self._client.get(
            "https://www.cls.cn/v1/roll/get_roll_list?" + query,
            headers={"Referer": "https://www.cls.cn/telegraph",
                     "x-app-ver": "7.7.5", "x-os": "web"},
        )
        r.raise_for_status()
        items = parse_cls(r.json(), feed)
        for it in items:
            self._cls_last_time = max(self._cls_last_time, it.published_at)
        return items

    async def fetch_all(self) -> dict[str, list[NewsItem]]:
        async def one(feed: Feed):
            return feed.id, await self.fetch_one(feed)

        results = await asyncio.gather(*(one(f) for f in FEEDS))
        return dict(results)
