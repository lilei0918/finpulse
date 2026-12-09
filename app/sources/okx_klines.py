"""OKX v5 公共行情备用源：只读 K 线，不参与实时订阅。

文档：https://www.okx.com/docs-v5/zh/
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

import httpx

log = logging.getLogger(__name__)

BASE = "https://www.okx.com"
MAX_BARS = 5000
BAR = {
    "1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m",
    "1h": "1H", "2h": "2H", "4h": "4H", "6h": "6H", "12h": "12H",
    "1d": "1D", "3d": "3D", "1w": "1W", "1M": "1M",
}
STEP_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000,
    "8h": 28_800_000, "12h": 43_200_000, "1d": 86_400_000,
    "3d": 259_200_000, "1w": 604_800_000,
}


def inst_id(symbol: str, swap: bool) -> str:
    base = symbol[:-4] if symbol.endswith("USDT") else symbol
    return f"{base}-USDT-SWAP" if swap else f"{base}-USDT"


def _bar_for(interval: str) -> tuple[str, int | None]:
    """返回 (OKX bar, 聚合目标毫秒)。8H 在 OKX 不支持，用 4H 聚合。"""
    if interval == "8h":
        return "4H", 8 * 3_600_000
    if interval == "1y":
        return "1M", None
    return BAR.get(interval, "1m"), None


def _num(value) -> Optional[float]:
    try:
        number = float(value)
        return number if number == number else None
    except (TypeError, ValueError):
        return None


def _row(ts: int, open_, high, low, close, volume) -> list:
    """构造与币安原始数组同序的 12 列 K 线行。

    OKX 只提供 OHLCV：closeTime / quote_volume / trades / 主动买入量
    都不可得，一律写 None，禁止用 0 占位（AGENTS §3.2）。
    volume 缺失同样写 None，由上层标 insufficient。
    """
    return [ts, open_, high, low, close, volume,
            None, None, None, None, None, None]


def _parse_rows(raw: list, interval: str, swap: bool) -> list:
    rows: list = []
    for item in raw:
        if len(item) < 6:
            continue
        try:
            ts = int(item[0])
            open_, high, low, close = (float(x) for x in item[1:5])
        except (TypeError, ValueError):
            continue
        # 合约用 volCcy（基础币数量）更接近 Binance 的 base volume；
        # 缺失/非法时写 None，不混用其它口径、也不补 0。
        volume = _num(item[6] if swap and len(item) > 6 else item[5])
        rows.append(_row(ts, open_, high, low, close, volume))
    return rows


def _group(rows: list, target_ms: int) -> list:
    out: list = []
    for row in sorted(rows, key=lambda r: r[0]):
        start = row[0] // target_ms * target_ms
        if not out or out[-1][0] != start:
            out.append(_row(start, row[1], row[2], row[3], row[4], row[5]))
        else:
            bar = out[-1]
            bar[2] = max(bar[2], row[2])
            bar[3] = min(bar[3], row[3])
            bar[4] = row[4]
            # 任一分根成交量缺失时，聚合成交量不可知，保持 None 而不是部分和。
            bar[5] = None if bar[5] is None or row[5] is None else bar[5] + row[5]
    return out


async def _get(client: httpx.AsyncClient, path: str, params: dict) -> list:
    try:
        response = await client.get(f"{BASE}{path}", params=params, timeout=10)
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, OSError, ValueError) as exc:
        log.debug("OKX K线请求失败 %s %s: %s", path, params, exc)
        return []
    if str(payload.get("code")) != "0":
        log.debug("OKX K线返回错误 %s: %s", payload.get("code"), payload.get("msg"))
        return []
    data = payload.get("data")
    return data if isinstance(data, list) else []


async def fetch(client: httpx.AsyncClient, symbol: str, interval: str,
                limit: int, *, swap: bool = True) -> list:
    """抓取最多 5000 根 OKX K 线；失败或标的不存在时返回空列表。

    日线及以上**直接拒绝**：实测 OKX 的 1D/1W 起点是 UTC+8 零点
    （2026-11-27 16:00:00 UTC = 香港时间 11-28 00:00），而全项目按 UTC 分桶
    （`kline_integrity.period_start`）。两套边界混用会让「同一根日线」跨所错位，
    且日线无法被无损拆成两根 UTC 日线（OHLC/成交量都拆不开），所以只能在源头拦住。
    分钟级（1m–12h）在 UTC 与 UTC+8 下起点一致，可以正常使用。
    """
    if interval in {"1d", "3d", "1w", "1M", "1y"}:
        log.debug("OKX K 线不支持 %s：日线及以上按 UTC+8 分桶，与项目的 UTC 口径冲突",
                  interval)
        return []
    if interval == "1y":
        bar, group_ms = "1M", None
        target = min(max(int(limit) * 12, 12), MAX_BARS)
    else:
        bar, group_ms = _bar_for(interval)
        target = min(max(int(limit), 1), MAX_BARS)
    inst = inst_id(symbol, swap)

    raw = await _get(client, "/api/v5/market/candles", {
        "instId": inst, "bar": bar, "limit": min(300, target),
    })
    seen = {int(row[0]) for row in raw if row and str(row[0]).isdigit()}
    while raw and len(seen) < target:
        oldest = min(seen)
        batch = await _get(client, "/api/v5/market/history-candles", {
            "instId": inst, "bar": bar, "limit": min(100, target - len(seen)),
            "after": str(oldest),
        })
        fresh = [row for row in batch if row and str(row[0]).isdigit()
                 and int(row[0]) < oldest and int(row[0]) not in seen]
        if not fresh:
            break
        for row in fresh:
            seen.add(int(row[0]))
        raw.extend(fresh)
        # OKX 公共行情有限频；分页时稍微让出时间，避免触发 429。
        await asyncio.sleep(0.04)

    rows = _parse_rows(raw, "1M" if interval == "1y" else interval, swap)
    if interval == "8h":
        rows = _group(rows, 8 * 3_600_000)
    rows.sort(key=lambda row: row[0])
    return rows[-target:]


async def timed_fetch(client: httpx.AsyncClient, symbol: str, interval: str,
                      limit: int, *, swap: bool = True) -> tuple[list, float]:
    started = time.perf_counter()
    rows = await fetch(client, symbol, interval, limit, swap=swap)
    return rows, time.perf_counter() - started
