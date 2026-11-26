"""股票代码识别：把新闻标题/摘要映射到美股 ticker。

规则（按精度优先）：
- 中文别名：子串匹配（如「英伟达」）。
- 英文公司名：ASCII 单词边界、忽略大小写（如 ``nvidia`` 不会命中 ``nvidiax``）。
- ticker：**区分大小写**的完整大写单词（如 ``NVDA``、``$NVDA``），
  避免 ``V`` / ``ARM`` / ``COIN`` 这类短代码在普通英文里误报。

别名来源：``config/us_perps.yaml`` 的中文名 + 下面的人工英文名表。
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable

import yaml

ROOT = Path(__file__).resolve().parents[2]
US_PERPS_PATH = ROOT / "config" / "us_perps.yaml"

# 英文公司名 / 常用简称 -> ticker。只收录确定属于该公司的名字。
ENGLISH_NAMES: dict[str, tuple[str, ...]] = {    "NVDA": ("nvidia",),
    "AAPL": ("apple",),
    "MSFT": ("microsoft",),
    "GOOGL": ("alphabet", "google"),
    "AMZN": ("amazon",),
    "META": ("meta platforms", "facebook"),
    "TSLA": ("tesla",),
    "AVGO": ("broadcom",),
    "TSM": ("tsmc", "taiwan semiconductor"),
    "AMD": ("advanced micro devices",),
    "MU": ("micron",),
    "SMCI": ("super micro", "supermicro", "super micro computer"),
    "ARM": ("arm holdings",),
    "ASML": ("asml",),
    "QCOM": ("qualcomm",),
    "TXN": ("texas instruments",),
    "AMAT": ("applied materials",),
    "LRCX": ("lam research",),
    "KLAC": ("kla",),
    "MRVL": ("marvell",),
    "INTC": ("intel",),
    "ALAB": ("astera labs",),
    "CRWV": ("coreweave",),
    "NFLX": ("netflix",),
    "ORCL": ("oracle",),
    "CRM": ("salesforce",),
    "ADBE": ("adobe",),
    "NOW": ("servicenow", "service now"),
    "PLTR": ("palantir",),
    "SNOW": ("snowflake",),
    "CRWD": ("crowdstrike",),
    "PANW": ("palo alto networks",),
    "DDOG": ("datadog",),
    "NET": ("cloudflare",),
    "SHOP": ("shopify",),
    "BABA": ("alibaba",),
    "PDD": ("pdd holdings", "pinduoduo"),
    "UBER": ("uber",),
    "COIN": ("coinbase",),
    "HOOD": ("robinhood",),
    "RDDT": ("reddit",),
    "MELI": ("mercadolibre", "mercado libre"),
    "NU": ("nu holdings", "nubank"),
    "JPM": ("jpmorgan", "jpmorgan chase", "jp morgan"),
    "GS": ("goldman sachs",),
    "BAC": ("bank of america",),
    "V": ("visa inc", "visa stock", "visa shares", "visa earnings",
          "visa payments", "visa payment"),
    "IBKR": ("interactive brokers",),
    "PYPL": ("paypal",),
    "LLY": ("eli lilly", "lilly"),
    "UNH": ("unitedhealth", "united health"),
    "JNJ": ("johnson & johnson", "johnson and johnson"),
    "ABBV": ("abbvie",),
    "MRK": ("merck",),
    "PFE": ("pfizer",),
    "AMGN": ("amgen",),
    "MRNA": ("moderna",),
    "WMT": ("walmart",),
    "COST": ("costco",),
    "HD": ("home depot",),
    "MCD": ("mcdonald's", "mcdonalds"),
    "NKE": ("nike",),
    "KO": ("coca-cola", "coca cola"),
    "DIS": ("disney", "walt disney"),
    "CAT": ("caterpillar",),
    "ETN": ("eaton",),
    "GEV": ("ge vernova",),
    "XOM": ("exxon", "exxon mobil", "exxonmobil"),
    "OXY": ("occidental petroleum", "occidental"),
    "CCJ": ("cameco",),
    "OKLO": ("oklo",),
    "SMR": ("nuscale", "nuscale power"),
    "CEG": ("constellation energy",),
    "VRT": ("vertiv",),
    "VST": ("vistra",),
    "MSTR": ("microstrategy", "strategy inc", "micro strategy"),
    "MARA": ("marathon digital", "mara holdings"),
    "IREN": ("iren", "iris energy"),
    "CRCL": ("circle internet", "circle stock", "circle shares", "circle ipo"),
    "APP": ("applovin",),
    "CVNA": ("carvana",),
    "SOFI": ("sofi",),
    "RKLB": ("rocket lab",),
    "IONQ": ("ionq",),
    "ASTS": ("ast spacemobile", "spacemobile"),
    "TEM": ("tempus ai", "tempus"),
    "GME": ("gamestop", "game stop"),
    "AMC": ("amc entertainment",),
    "RIVN": ("rivian",),
    "NIO": ("nio",),
    "IBM": ("international business machines",),
    "CSCO": ("cisco",),
    "DELL": ("dell",),
    "NVO": ("novo nordisk",),
    "SONY": ("sony",),
    "BX": ("blackstone",),
}

_EXTRA_ALIASES: dict[str, tuple[str, ...]] = {}

TICKER_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,6})(?![A-Za-z0-9])")
_ASCII_RE = re.compile(r"[a-z0-9]")


@lru_cache(maxsize=1)
def _matchers():
    aliases = symbol_aliases()
    tickers = tuple(aliases)
    ticker_re = None
    if tickers:
        ticker_re = re.compile(
            r"(?<![A-Za-z0-9])(" + "|".join(sorted(tickers, key=len, reverse=True))
            + r")(?![A-Za-z0-9])"
        )

    en_map: dict[str, str] = {}
    zh_map: dict[str, str] = {}
    for ticker, names in aliases.items():
        for alias in names:
            target = en_map if alias.isascii() else zh_map
            target.setdefault(alias, ticker)
    en_re = None
    if en_map:
        ordered = sorted(en_map, key=len, reverse=True)
        en_re = re.compile(r"\b(" + "|".join(re.escape(a) for a in ordered) + r")\b",
                           re.IGNORECASE)
    zh_re = None
    if zh_map:
        ordered = sorted(zh_map, key=len, reverse=True)
        zh_re = re.compile("|".join(re.escape(a) for a in ordered))
    return ticker_re, en_re, zh_re, en_map, zh_map


def _ascii_word_hit(lower: str, kw: str) -> bool:
    """ASCII 关键字单词边界匹配（``arm`` 不命中 ``army``）。"""
    idx = lower.find(kw)
    while idx >= 0:
        left_ok = idx == 0 or not _ASCII_RE.match(lower[idx - 1])
        end = idx + len(kw)
        right_ok = end >= len(lower) or not _ASCII_RE.match(lower[end])
        if left_ok and right_ok:
            return True
        idx = lower.find(kw, idx + 1)
    return False


@lru_cache(maxsize=1)
def symbol_aliases() -> dict[str, tuple[str, ...]]:
    """返回 {ticker: (中文别名..., 英文别名...)}；含内置美股 + 用户自选。"""
    tickers: list[str] = []
    names: dict[str, str] = {}

    def add(ticker: str, name: str = "") -> None:
        ticker = str(ticker or "").upper().strip()
        if not ticker:
            return
        if ticker not in tickers:
            tickers.append(ticker)
        name = str(name or "").strip()
        if name and ticker not in names:
            names[ticker] = name

    try:
        raw = yaml.safe_load(US_PERPS_PATH.read_text(encoding="utf-8")) or []
        for entry in raw:
            if isinstance(entry, dict) and entry.get("ticker"):
                add(str(entry["ticker"]), str(entry.get("name") or ""))
    except Exception:  # noqa: BLE001 - 配置缺失时退化为空，不影响主服务
        pass

    try:
        from ..watchlist import load as load_watchlist
        data = load_watchlist()
        for row in data.get("binance", []):
            add(str(row.get("ticker") or ""), str(row.get("name") or ""))
        for row in data.get("futu", []):
            code = str(row.get("code") or "").upper()
            if code.startswith("US."):
                add(code[3:], str(row.get("name") or ""))
    except Exception:  # noqa: BLE001
        pass

    out: dict[str, tuple[str, ...]] = {}
    for ticker in tickers:
        aliases: list[str] = []
        name = names.get(ticker, "")
        # 中文/非 ASCII 显示名作为子串别名
        if name and any(ord(ch) > 0x2FFF for ch in name):
            aliases.append(name)
        # 已经是英文名的显示名也作为别名（如 Salesforce / Palantir）。
        # ARM 的显示名 "Arm"、V 的 "Visa" 是普通英文单词，跳过以免误报。
        if (name and name.isascii() and len(name) >= 3 and name.upper() != ticker
                and ticker not in {"ARM", "V"}):
            aliases.append(name.lower())
        for alias in ENGLISH_NAMES.get(ticker, ()):
            if alias and len(alias) >= 3:
                aliases.append(alias.lower())
        for alias in _EXTRA_ALIASES.get(ticker, ()):
            if alias:
                aliases.append(alias.lower() if alias.isascii() else alias)
        seen = set()
        uniq = []
        for a in aliases:
            if a not in seen:
                seen.add(a)
                uniq.append(a)
        out[ticker] = tuple(uniq)
    return out


def register_alias(ticker: str, *aliases: str) -> None:
    """运行时新增自选后，把名称加入新闻代码识别表。"""
    ticker = str(ticker or "").upper().strip()
    if not ticker:
        return
    cleaned = []
    for alias in aliases:
        a = str(alias or "").strip()
        if len(a) >= 2 and a.lower() != ticker.lower():
            cleaned.append(a.lower() if a.isascii() else a)
    old = list(_EXTRA_ALIASES.get(ticker, ()))
    for a in cleaned:
        if a not in old:
            old.append(a)
    _EXTRA_ALIASES[ticker] = tuple(old)
    symbol_aliases.cache_clear()
    _matchers.cache_clear()


def known_tickers() -> set[str]:
    return set(symbol_aliases())


def match(text: str, symbols: Iterable[str] | None = None) -> list[str]:
    """返回文本命中的 ticker（ticker 原始顺序）。"""
    if not text:
        return []
    ticker_re, en_re, zh_re, en_map, zh_map = _matchers()
    found: set[str] = set()
    if ticker_re is not None:
        found.update(ticker_re.findall(text))
    if en_re is not None:
        for m in en_re.finditer(text):
            found.add(en_map[m.group(0).lower()])
    if zh_re is not None:
        for m in zh_re.finditer(text):
            found.add(zh_map[m.group(0)])
    aliases = symbol_aliases()
    wanted = list(symbols) if symbols is not None else list(aliases)
    return [t for t in wanted if t in found]


def normalize_symbol(value: str) -> str | None:
    """把 ``US.NVDA`` / ``NVDA.US`` / ``NVDAUSDT.PERP`` / ``NVDA`` 归一为 ticker。"""
    if not value:
        return None
    s = value.strip().upper()
    if s.startswith("US."):
        s = s[3:]
    if s.endswith(".US"):
        s = s[:-3]
    if s.endswith(".PERP"):
        s = s[:-5]
    if s.endswith("USDT"):
        s = s[:-4]
    s = s.strip(". ")
    known = known_tickers()
    return s if s in known else None
