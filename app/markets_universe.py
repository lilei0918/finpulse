"""全市场热力图数据源。

热力图要的是"整个市场"，不是用户自选列表。这里按市场各接一个**单次请求拿全量**
的公开接口，并在内存里做 TTL 缓存——不新增轮询、不逐标的发请求。

数据源与实测（2026-12-12）：

| 市场 | 接口 | 实测规模 | 备注 |
|---|---|---|---|
| 美股 | api.nasdaq.com screener | 7324 个标的，5732 个带行业+市值 | 官方站点接口，单次 2.3MB；行情延迟 |
| 加密 | api.binance.com ticker/24hr | 798 个 USDT 对 | 实时，已属 FP 主源 |
| A 股 | push2.eastmoney.com clist | 5935 | **该 IP 被限流**，失败即降级 |
| 港股 | push2.eastmoney.com clist | 4765 | 同上 |

口径必须写清楚：这里是**交易所/站点公开快照**，不是 FP 逐笔校验过的行情；
美股为延迟数据，页面上要给用户标明。
"""
from __future__ import annotations

import asyncio
import io
import math
import struct
import time
import zipfile
from datetime import date, timedelta
from typing import Any, Awaitable, Callable

import httpx

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"

# 行业名归一化：美股是英文 GICS 大类，前端按中文展示
SECTOR_LABEL = {
    "Technology": "信息技术",
    "Finance": "金融",
    "Health Care": "医疗保健",
    "Consumer Discretionary": "可选消费",
    "Consumer Staples": "必需消费",
    "Industrials": "工业",
    "Energy": "能源",
    "Basic Materials": "原材料",
    "Utilities": "公用事业",
    "Real Estate": "房地产",
    "Telecommunications": "通信服务",
    "Miscellaneous": "其他",
}

CACHE_TTL = {"us": 300.0, "crypto": 60.0, "cn": 300.0, "hk": 300.0}
_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_locks: dict[str, asyncio.Lock] = {}


def _num(value: Any) -> float:
    try:
        if isinstance(value, str):
            value = value.replace("$", "").replace(",", "").replace("%", "").strip()
        out = float(value)
        return out if out == out else 0.0  # NaN 过滤
    except (TypeError, ValueError):
        return 0.0


async def _fetch_us(client: httpx.AsyncClient) -> dict[str, Any]:
    """Nasdaq 官方 screener：一次返回全部美股（含行业/市值）。"""
    url = ("https://api.nasdaq.com/api/screener/stocks"
           "?tableonly=true&limit=10000&offset=0&download=true")
    r = await client.get(url, headers={"User-Agent": UA, "Accept": "application/json"}, timeout=40)
    r.raise_for_status()
    payload = r.json()
    rows = ((payload or {}).get("data") or {}).get("rows") or []

    out = []
    for row in rows:
        symbol = str(row.get("symbol") or "").strip()
        cap = _num(row.get("marketCap"))
        sector = str(row.get("sector") or "").strip()
        if not symbol or cap <= 0:
            continue
        price = _num(row.get("lastsale"))
        out.append({
            "symbol": symbol,
            "name": str(row.get("name") or symbol).strip(),
            "sector": SECTOR_LABEL.get(sector, sector or "其他"),
            "industry": str(row.get("industry") or "").strip(),
            "price": price or None,
            "changePct": _num(row.get("pctchange")),
            # 面积权重用市值：全市场里"谁重要"就是市值
            "weight": cap,
        })
    return {"source": "nasdaq", "delayed": True, "rows": out}


async def _fetch_crypto(client: httpx.AsyncClient) -> dict[str, Any]:
    """Binance 24h：一次返回全部交易对，按 USDT 计价筛选。"""
    r = await client.get("https://api.binance.com/api/v3/ticker/24hr",
                         headers={"User-Agent": UA}, timeout=30)
    r.raise_for_status()
    data = r.json()
    out = []
    for row in data if isinstance(data, list) else []:
        symbol = str(row.get("symbol") or "")
        if not symbol.endswith("USDT"):
            continue
        volume = _num(row.get("quoteVolume"))
        change = _num(row.get("priceChangePercent"))
        price = _num(row.get("lastPrice"))
        if volume <= 0 or price <= 0:
            continue
        out.append({
            "symbol": symbol[:-4],
            "name": symbol,
            "sector": "加密货币",
            "industry": "加密",
            "price": price,
            "changePct": change,
            # 加密没有市值口径，用成交额
            "weight": volume,
        })
    return {"source": "binance", "delayed": False, "rows": out}


TDX_PACKAGE_URL = "https://www.tdx.com.cn/products/data/data/g4day/{ymd}.zip"

# 板块判定只看代码段：这是交易所规则，不是猜的
def _cn_board(code: str) -> str:
    if code.startswith("688") or code.startswith("689"):
        return "科创板"
    if code.startswith("300") or code.startswith("301"):
        return "创业板"
    if code.startswith(("8", "4", "920")):
        return "北交所"
    if code.startswith("6"):
        return "沪市主板"
    return "深市主板"


def _parse_tdx_package(content: bytes, ymd: str) -> list[dict[str, Any]]:
    """解析通达信每日增量包：每个市场一对 .cod（150B/条）+ .md1（512B/块）。

    布局来自 a-stock-data（Apache-2.0）里对 jing2uo/tdx2db 的对拍实现：
    code=rec[0:6]，行情块序号=rec[32:34]；块内 昨收[4:12]、开高低收[12:44]、成交额[72:80]。
    """
    archive = zipfile.ZipFile(io.BytesIO(content))
    names = set(archive.namelist())
    out: list[dict[str, Any]] = []
    yy = ymd[2:]
    for market in ("sh", "sz", "bj"):
        cod_name, md1_name = f"{market}{yy}.cod", f"{market}{yy}.md1"
        if cod_name not in names or md1_name not in names:
            continue  # 北交所在 2022-05-06 之前没有文件
        cod, md1 = archive.read(cod_name), archive.read(md1_name)
        if len(cod) % 150 or len(md1) % 512:
            continue
        for offset in range(0, len(cod), 150):
            record = cod[offset:offset + 150]
            code = record[0:6].rstrip(b"\x00 ").decode("ascii", "replace")
            if len(code) != 6 or not code.isdigit():
                continue
            # 只留股票：同一份包里混着指数（999999/000001 是上证指数，
            # 成交额是**全市场合计**，不滤掉会把热力图面积撑爆）。
            if market == "sh" and not code.startswith("6"):
                continue
            if market == "sz" and not code.startswith(("000", "001", "002", "003", "300", "301")):
                continue
            if market == "bj" and not code.startswith(("4", "8", "920")):
                continue
            seq = struct.unpack("<H", record[32:34])[0]
            block = md1[seq * 512:(seq + 1) * 512]
            if len(block) != 512:
                continue
            prev_close = struct.unpack("<d", block[4:12])[0]
            _open, _high, _low, close = struct.unpack("<4d", block[12:44])
            amount = struct.unpack("<d", block[72:80])[0]
            if not all(math.isfinite(v) for v in (prev_close, close, amount)):
                continue
            # 停牌/无价（880/881 自编指数）整块为 0，不是证券
            if close <= 0 or prev_close <= 0 or amount <= 0:
                continue
            out.append({
                "symbol": code,
                "name": code,
                "sector": _cn_board(code),
                "industry": _cn_board(code),
                "price": close,
                "changePct": (close / prev_close - 1) * 100,
                # 面积权重用成交额（A 股没有统一市值口径）
                "weight": amount,
            })
    if not out:
        raise RuntimeError("empty_package")
    return out


async def _fetch_cn_tdx(client: httpx.AsyncClient) -> dict[str, Any]:
    """A 股全市场：通达信官网盘后包（期货/周末无包时向前找最近交易日）。"""
    day = date.today()
    for _ in range(7):
        if day.weekday() < 5:
            ymd = day.strftime("%Y%m%d")
            try:
                r = await client.get(TDX_PACKAGE_URL.format(ymd=ymd),
                                     headers={"User-Agent": UA}, timeout=60)
                if r.status_code == 200 and len(r.content) > 200_000:
                    rows = _parse_tdx_package(r.content, ymd)
                    # 盘后包是收盘定盘数据，不是盘中实时
                    return {"source": f"tdx-{ymd}", "delayed": True, "rows": rows}
            except Exception:  # noqa: BLE001 - 当天没包就往前找
                pass
        day -= timedelta(days=1)
    raise RuntimeError("no_package")


async def _fetch_hk(client: httpx.AsyncClient) -> dict[str, Any]:
    """港股：暂无稳定的全市场单请求源（东财对该 IP 限流），由调用方降级。"""
    raise RuntimeError("no_source_available")


ADAPTERS: dict[str, Callable[[httpx.AsyncClient], Awaitable[dict[str, Any]]]] = {
    "us": _fetch_us,
    "crypto": _fetch_crypto,
    "cn": _fetch_cn_tdx,
    "hk": _fetch_hk,
}


async def snapshot(client: httpx.AsyncClient, market: str) -> dict[str, Any]:
    """取某个市场的全量快照（带 TTL 缓存）。

    失败时**不抛异常**：返回 available=False 与原因，前端据此回退到自选列表，
    不能因为第三方站点抽风就让页面挂掉。
    """
    adapter = ADAPTERS.get(market)
    if adapter is None:
        return {"available": False, "reason": "unsupported_market", "rows": []}

    now = time.monotonic()
    cached = _cache.get(market)
    if cached and now - cached[0] < CACHE_TTL.get(market, 300.0):
        return cached[1]

    lock = _locks.setdefault(market, asyncio.Lock())
    async with lock:
        cached = _cache.get(market)
        if cached and time.monotonic() - cached[0] < CACHE_TTL.get(market, 300.0):
            return cached[1]
        try:
            payload = await adapter(client)
            payload["available"] = True
            payload["asOf"] = int(time.time() * 1000)
            payload["total"] = len(payload["rows"])
            _cache[market] = (time.monotonic(), payload)
            return payload
        except Exception as exc:  # noqa: BLE001 - 第三方站点的任何异常都只降级
            if cached:
                payload = dict(cached[1])
                payload["stale"] = True
                return payload
            return {"available": False, "reason": type(exc).__name__, "rows": []}


def clear_cache() -> None:
    _cache.clear()
