"""配置加载：.env + config/*.yaml → 展示项注册表 / 分组 / 数据源参数。"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml

from .paths import config_dir, data_dir, resource_dir
from .watchlist import load as load_user_watchlist
try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

log = logging.getLogger(__name__)

ROOT = resource_dir()
CONFIG_DIR = config_dir()

# 各市场"新鲜度"阈值(ms)与配色
MARKET_FRESHNESS_MS = {
    "crypto": 3000,
    "macro": 5000,
    "us": 5000,
    "us_perp": 30_000,
    "cn": 5000,
    "hk": 5000,
}
MARKET_UP_COLOR = {
    "crypto": "red",     # 红涨绿跌（用户偏好）
    "us": "red",
    "us_perp": "red",
    "macro": "red",
    "cn": "red",
    "hk": "red",
}
MARKET_TAG = {
    "crypto": "加密", "us": "美股", "us_perp": "美股",
    "macro": "宏观", "cn": "A股", "hk": "港股", "watchlist": "自选",
}
SECTION_TITLES = {
    "crypto": "加密永续",
    "macro": "宏观（代理）",
    "cn": "A股自选",
}
SECTION_ORDER = ["crypto", "macro", "us", "cn"]

# ---------------------------------------------------------------------------
# 市场交易时段（`GET /api/market-sessions`）
#
# 这里只放**数据**：每个市场的时区 / 判定口径 / 依据来源，以及「本地时间的开收盘
# 区间表」。换算逻辑集中在 `app/market_sessions.py`（纯函数、无 IO、无 await），
# 端点只做一层 JSON 包装——与 `/api/market-mode`、`/api/health` 的写法一致。
#
# 规则表**不含节假日日历**，因此每行返回 `quality="derived"` 并在 `detail` 里写明；
# 时区数据缺失或市场未知时返回 `session="unknown"` + `next_change_ts=None`。
#
# 注意：不要改动 `MARKET_FRESHNESS_MS`——它被 `store._threshold_ms` 用于行情新鲜度，
# 与交易时段是两件不同的事。
# ---------------------------------------------------------------------------

# 规则表覆盖起点（模块常量，非运行时数据）：2025-12-01T00:00:00Z。
MARKET_SESSION_RULES_COVERAGE_START_MS = 1_764_547_200_000

# 2026-12-06 21:00 ET 起，美股进入 23/5 交易：周日 21:00 至周五 20:00，
# 每天只留 20:00–21:00（ET）维护窗口。此时间之后的判定走新规则表。
US_23H_START_MS = 1_796_608_800_000

# market -> 时区 / 口径 / 判定依据 / 中文名。顺序即 `/api/market-sessions` 的返回顺序。
MARKET_SESSION_SPECS: dict[str, dict[str, str]] = {
    "crypto": {
        "label": "加密",
        "timezone": "UTC",
        "mode": "24x7",
        "source": "binance",
    },
    "us": {
        "label": "美股",
        "timezone": "America/New_York",
        "mode": "rules",
        "source": "rules:us_equity",
    },
    "cn": {
        "label": "A股",
        "timezone": "Asia/Shanghai",
        "mode": "rules",
        "source": "rules:a_share",
    },
    "hk": {
        "label": "港股",
        "timezone": "Asia/Hong_Kong",
        "mode": "rules",
        "source": "rules:hk_equity",
    },
}

# market -> 有序区间表（本地时间，含午休）。区间之间的空档即休市/午休，
# 相邻区间的结束/开始就是「下一个时段边界」。周六周日一律休市。
MARKET_SESSION_RULES: dict[str, list[dict[str, str]]] = {
    # 美股：盘前 04:00–09:30 / 连续 09:30–16:00 / 盘后 16:00–20:00（ET）
    "us": [
        {"start": "04:00", "end": "09:30", "session": "pre"},
        {"start": "09:30", "end": "16:00", "session": "regular"},
        {"start": "16:00", "end": "20:00", "session": "post"},
    ],
    # A股：集合竞价 09:15–09:30 / 上午 09:30–11:30 / 午休 11:30–13:00 / 下午 13:00–15:00
    "cn": [
        {"start": "09:15", "end": "09:30", "session": "pre"},
        {"start": "09:30", "end": "11:30", "session": "regular"},
        {"start": "13:00", "end": "15:00", "session": "regular"},
    ],
    # 港股：开市前 09:00–09:30 / 上午 09:30–12:00 / 午休 12:00–13:00 /
    #       下午 13:00–16:00 / 收市竞价 16:00–16:10
    "hk": [
        {"start": "09:00", "end": "09:30", "session": "pre"},
        {"start": "09:30", "end": "12:00", "session": "regular"},
        {"start": "13:00", "end": "16:00", "session": "regular"},
        {"start": "16:00", "end": "16:10", "session": "post"},
    ],
    # 加密 24x7 恒真，没有区间表（mode="24x7"，next_change_ts 恒为 None）。
    "crypto": [],
}


# 附加指标的过期阈值(ms)
METRIC_FRESHNESS_MS = {
    "funding": 15_000,
    "oi": 90_000,
    "ratio": 90_000,
    "basis": 15_000,
    "liq": 60_000,
}


@dataclass
class DisplayItem:
    key: str
    label: str
    market: str
    source: str
    symbol: str
    quality: str = "realtime"
    hidden: bool = False
    proxy_of: Optional[str] = None
    prominent: bool = False
    scale: float = 1.0
    suffix: str = ""
    tag: str = ""


@dataclass
class DisplayGroup:
    id: str
    title: str
    market: str
    keys: list[str] = field(default_factory=list)
    up_color: str = "green"
    prominent: bool = False


@dataclass
class AppConfig:
    items: dict[str, DisplayItem] = field(default_factory=dict)
    groups: list[DisplayGroup] = field(default_factory=list)
    raw_watchlist: dict[str, Any] = field(default_factory=dict)
    raw_sources: dict[str, Any] = field(default_factory=dict)
    binance_api_key: str = ""
    binance_api_secret: str = ""


def _load_yaml(path: Path) -> dict:
    if not path.exists():
        log.warning("配置文件不存在: %s", path)
        return {}
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _flatten_sources(raw: dict) -> dict[str, dict]:
    """把 sources.yaml 的分节结构拍平成 key -> spec。"""
    mapping: dict[str, dict] = {}
    for section, entries in raw.items():
        if not isinstance(entries, dict):
            continue
        for key, spec in entries.items():
            if not isinstance(spec, dict):
                continue
            spec = dict(spec)
            spec.setdefault("source", section)
            mapping[key] = spec
    return mapping


def _build_registry(watchlist: dict, sources: dict) -> tuple[dict[str, DisplayItem], list[DisplayGroup]]:
    items: dict[str, DisplayItem] = {}
    groups: list[DisplayGroup] = []

    def register(key: str, label: str, market: str, prominent: bool = False) -> None:
        if key in items:
            return
        spec = sources.get(key, {})
        if not spec:
            log.warning("展示项 %s 未在 sources.yaml 中找到数据源映射", key)
        src = spec.get("source", "")
        items[key] = DisplayItem(
            key=key,
            label=label,
            market=market,
            source=src,
            symbol=spec.get("symbol", key),
            quality=spec.get("quality", "realtime"),
            hidden=bool(spec.get("hidden", False)),
            proxy_of=spec.get("proxy_of"),
            prominent=prominent,
            scale=float(spec.get("scale", 1.0) or 1.0),
            suffix=str(spec.get("suffix", "") or ""),
            tag=MARKET_TAG.get(market, ""),
        )

    # crypto / macro 是扁平列表；us 是分组列表；cn 是 {items: [...]}
    for section in ("crypto", "macro"):
        for entry in watchlist.get(section, []) or []:
            if not isinstance(entry, dict):
                continue
            key = entry["key"]
            prom = bool(entry.get("prominent", False))
            register(key, entry.get("label", key), entry.get("market", section), prom)
            groups.append(DisplayGroup(
                id=f"{section}:{key}",
                title=entry.get("label", key),
                market=entry.get("market", section),
                keys=[key],
                up_color=MARKET_UP_COLOR.get(entry.get("market", section), "green"),
                prominent=prom,
            ))

    for entry in watchlist.get("us", []) or []:
        if not isinstance(entry, dict):
            continue
        group_items = entry.get("items", []) or []
        keys = []
        for it in group_items:
            key = it["key"]
            register(key, it.get("label", key), it.get("market", "us"))
            keys.append(key)
        groups.append(DisplayGroup(
            id=f"us:{entry.get('group', 'group')}",
            title=entry.get("group", "美股"),
            market="us",
            keys=keys,
            up_color=MARKET_UP_COLOR["us"],
        ))

    cn = watchlist.get("cn", {}) or {}
    cn_keys = []
    for it in cn.get("items", []) or []:
        if not isinstance(it, dict):
            continue
        key = it["key"]
        register(key, it.get("label", key), it.get("market", "cn"))
        cn_keys.append(key)
    if cn_keys:
        groups.append(DisplayGroup(
            id="cn:watchlist",
            title=SECTION_TITLES["cn"],
            market="cn",
            keys=cn_keys,
            up_color=MARKET_UP_COLOR["cn"],
        ))

    # 隐藏项（如现货，仅供计算基差）：只注册，不显示
    for key, spec in sources.items():
        if spec.get("hidden"):
            register(key, key, "crypto")

    return items, groups


def _load_user_watchlist(
    existing_items: dict[str, DisplayItem] | None = None,
) -> tuple[dict[str, DisplayItem], DisplayGroup]:
    """把用户自选文件合并成展示项 + 单独的「自选」分组。

    - binance：新建 *.WATCH 展示项；
    - refs：只把内置 key 放进自选分组，不重复创建展示项/订阅。
    """
    existing_items = existing_items or {}
    data = load_user_watchlist()
    items: dict[str, DisplayItem] = {}
    custom_keys: list[str] = []

    for row in data.get("binance", []):
        ticker = str(row.get("ticker") or "").upper().strip()
        if not ticker:
            continue
        is_crypto = str(row.get("source") or "") == "crypto"
        key = f"{ticker}USDT.WATCH"
        items[key] = DisplayItem(
            key=key,
            label=str(row.get("name") or ticker),
            market="crypto" if is_crypto else "us_perp",
            source="binance_futures" if is_crypto else "binance_tradifi",
            symbol=f"{ticker}USDT",
            tag=str(row.get("tag") or ("加密" if is_crypto else "美股")),
        )
        custom_keys.append(key)

    # 搜索后动态加入的现货（美股/港股/A股），无需改 sources.yaml。
    for row in data.get("stocks", []) or []:
        if not isinstance(row, dict):
            continue
        key = str(row.get("key") or "").strip()
        symbol = str(row.get("symbol") or "").strip()
        source = str(row.get("source") or "")
        if not key or not symbol or source not in ("global_stock", "cn_stock"):
            continue
        if key in existing_items:
            continue
        market = str(row.get("market") or ("cn" if source == "cn_stock" else "us"))
        items[key] = DisplayItem(
            key=key,
            label=str(row.get("label") or key),
            market=market,
            source=source,
            symbol=symbol,
            tag={"us": "美股", "hk": "港股", "cn": "A股"}.get(market, "美股"),
        )
        custom_keys.append(key)

    valid_refs = [
        str(k) for k in data.get("refs", [])
        if str(k) in existing_items
    ]
    keys: list[str] = []
    for key in data.get("order", []):
        if key in items or key in valid_refs:
            if key not in keys:
                keys.append(key)
    for key in custom_keys:
        if key not in keys:
            keys.append(key)
    for key in valid_refs:
        if key not in keys:
            keys.append(key)

    group = DisplayGroup(
        id="user:watchlist", title="自选", market="watchlist",
        keys=keys, up_color="red",
    )
    return items, group


def _load_us_perps() -> tuple[dict[str, DisplayItem], Optional[DisplayGroup]]:
    """从 config/us_perps.yaml 生成 Binance 美股永续展示项。"""
    path = CONFIG_DIR / "us_perps.yaml"
    if not path.exists():
        return {}, None
    entries = _load_yaml(path)
    if not isinstance(entries, list):
        return {}, None
    items: dict[str, DisplayItem] = {}
    keys: list[str] = []
    for e in entries:
        if not isinstance(e, dict) or not e.get("ticker"):
            continue
        ticker = str(e["ticker"]).upper()
        # 个别合约不是 USDT 本位（如 SPCXUSD1），允许用 symbol 覆盖。
        symbol = str(e.get("symbol") or f"{ticker}USDT").upper()
        key = f"{symbol}.PERP"
        items[key] = DisplayItem(
            key=key,
            label=e.get("name", ticker),
            market="us_perp",
            source="binance_tradifi",
            symbol=symbol,
            tag="美股",
        )
        keys.append(key)
    if not keys:
        return {}, None
    return items, DisplayGroup(
        id="us_perp:all", title="美股永续", market="us_perp",
        keys=keys, up_color="green",
    )


def load_config() -> AppConfig:
    if load_dotenv is not None:
        # 用户数据目录优先，其次打包/源码根目录。
        load_dotenv(data_dir() / ".env", override=False)
        load_dotenv(ROOT / ".env", override=False)

    watchlist = _load_yaml(CONFIG_DIR / "watchlist.yaml")
    raw_sources = _load_yaml(CONFIG_DIR / "sources.yaml")
    sources = _flatten_sources(raw_sources)
    items, groups = _build_registry(watchlist, sources)

    us_perp_items, us_perp_group = _load_us_perps()
    items.update(us_perp_items)
    if us_perp_group is not None:
        # BTCUSDT 已由加密源提供，这里只把它的 key 放到美股永续页首位
        if "BTCUSDT.PERP" in items:
            us_perp_group.keys.insert(0, "BTCUSDT.PERP")
        groups.append(us_perp_group)

    user_items, user_group = _load_user_watchlist(items)
    items.update(user_items)
    groups.append(user_group)

    # Futu 功能已从系统移除：不再注册/订阅 Futu 展示项。
    items = {k: v for k, v in items.items() if v.source != "futu"}
    for group in groups:
        group.keys = [k for k in group.keys if k in items]
    groups = [g for g in groups if g.keys]

    return AppConfig(
        items=items,
        groups=groups,
        raw_watchlist=watchlist,
        raw_sources=raw_sources,
        binance_api_key=os.environ.get("BINANCE_API_KEY", ""),
        binance_api_secret=os.environ.get("BINANCE_API_SECRET", ""),
    )
