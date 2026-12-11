"""OKX 永续 K 线（REST 历史 + 收盘判定），落 v2 库的独立命名空间。

## 命名空间

`bars.market = "okx_swap"`、`source = "okx"`。**绝不写进 `market="futures"`**：
那是 Binance 的原始时间序列，混进去就等于把两家交易所的 OHLCV 拼成一条，
之后再也分不清哪根是谁的（架构文档第 10 节明确禁止）。

## 单位（容易踩的坑）

OKX `/market/candles` 返回 9 列：

```
[ts, o, h, l, c, vol, volCcy, volCcyQuote, confirm]
```

- `vol`      = **合约张数**（BTC 1 张 = 0.01 BTC，不能当成交量用）
- `volCcy`   = 基础币数量  ← 这个才对应 Binance 的 `volume`
- `volCcyQuote` = 计价币成交额 ← 对应 `quote_volume`

## 收盘判定

`confirm == "1"` 才是已收盘。未收盘的根以 `closed=0` 写入，
后续 WS/轮询可以继续更新；写死 `closed=1` 会让它再也更新不了。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Iterable, Optional

import httpx

log = logging.getLogger(__name__)

REST_BASE = "https://www.okx.com"
HISTORY_PATH = "/api/v5/market/history-candles"
CANDLES_PATH = "/api/v5/market/candles"

#: FinPulse 周期 → OKX bar 参数（注意 OKX 的小时/天是大写 H/D）
BAR_MAP = {
    "1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m",
    "1h": "1H", "2h": "2H", "4h": "4H", "6h": "6H", "12h": "12H", "1d": "1D",
}

#: 两个端点的单页上限不同：candles 300，history-candles 100。
PAGE_LIMIT = {"candles": 300, "history": 100}

MARKET = "okx_swap"
SOURCE = "okx"


def bar_param(interval: str) -> Optional[str]:
    return BAR_MAP.get(interval)


def parse_rows(rows: Iterable[list]) -> list[dict]:
    """把 OKX 原始行解析成统一结构，单位换算在这里一次做对。"""
    out: list[dict] = []
    for row in rows or []:
        if len(row) < 6:
            continue
        try:
            ts = int(row[0])
            o, h, l, c = (float(row[i]) for i in range(1, 5))
        except (TypeError, ValueError):
            continue
        def num(idx: int) -> Optional[float]:
            try:
                return float(row[idx])
            except (IndexError, TypeError, ValueError):
                return None
        out.append({
            "ts": ts, "o": o, "h": h, "l": l, "c": c,
            # vol=张数（不用）；volCcy=基础币数量；volCcyQuote=计价成交额
            "v": num(6) if len(row) > 6 else None,
            "quote_volume": num(7) if len(row) > 7 else None,
            "closed": str(row[8]) == "1" if len(row) > 8 else False,
        })
    out.sort(key=lambda r: r["ts"])
    return out


def to_stage_rows(parsed: Iterable[dict]) -> list[list]:
    """转成 KlineStore.stage_bars 需要的 12 列格式（缺失列留 None）。"""
    return [
        [r["ts"], r["o"], r["h"], r["l"], r["c"], r["v"], r["quote_volume"],
         None, None, None]
        for r in parsed
    ]


async def _get(client: httpx.AsyncClient, path: str, params: dict) -> list[list]:
    response = await client.get(REST_BASE + path, params=params, timeout=20,
                                follow_redirects=True)
    response.raise_for_status()
    payload = response.json()
    if str(payload.get("code")) != "0":
        raise RuntimeError(f"OKX {path} 返回错误：{payload.get('code')} {payload.get('msg')}")
    return payload.get("data") or []


async def fetch_latest(client: httpx.AsyncClient, inst_id: str, interval: str,
                       limit: int = 300) -> list[dict]:
    """最近 N 根（含未收盘）。用于首次填充与实时刷新。"""
    bar = bar_param(interval)
    if bar is None:
        raise ValueError(f"OKX 不支持该周期：{interval}")
    rows = await _get(client, CANDLES_PATH,
                      {"instId": inst_id, "bar": bar, "limit": str(min(limit, 300))})
    return parse_rows(rows)


async def fetch_history(client: httpx.AsyncClient, inst_id: str, interval: str,
                        pages: int = 3) -> list[dict]:
    """向更早方向翻页（`after` = 已取到的最早 ts）。"""
    bar = bar_param(interval)
    if bar is None:
        raise ValueError(f"OKX 不支持该周期：{interval}")
    collected: dict[int, dict] = {}
    cursor: Optional[int] = None
    for _ in range(max(1, pages)):
        params = {"instId": inst_id, "bar": bar, "limit": str(PAGE_LIMIT["history"])}
        if cursor is not None:
            params["after"] = str(cursor)
        rows = await _get(client, HISTORY_PATH, params)
        parsed = parse_rows(rows)
        if not parsed:
            break
        for item in parsed:
            collected[item["ts"]] = item
        oldest = min(item["ts"] for item in parsed)
        if cursor is not None and oldest >= cursor:
            break           # 没有更早的数据了，避免死循环
        cursor = oldest
        await asyncio.sleep(0.12)    # 温和限频，别把公共接口打急
    return sorted(collected.values(), key=lambda r: r["ts"])


class OkxKlineService:
    """OKX K 线维护：历史补齐 + 实时刷新 + 落库（独立命名空间）。"""

    def __init__(self, store: Any, mapping: Any, *, http: Any = None) -> None:
        self.store = store
        self.mapping = mapping
        self._http = http
        self._last_fill: dict[tuple[str, str], float] = {}

    def inst_id(self, base: str) -> Optional[str]:
        ref = self.mapping.get(base, "okx_swap") if self.mapping is not None else None
        return ref.native_symbol if ref is not None else None

    def _persist(self, inst_id: str, interval: str, bars: list[dict]) -> int:
        if not bars:
            return 0
        stage = self.store.stage_bars  # type: ignore[attr-defined]
        total = 0
        # 按收盘状态分组写：未收盘的根必须 closed=False，否则后续更新会被拒
        for closed in (True, False):
            chunk = [b for b in bars if b["closed"] is closed]
            if not chunk:
                continue
            total += stage(inst_id, interval, to_stage_rows(chunk),
                           source=SOURCE, closed=closed, market=MARKET)
        return total

    async def refresh(self, client: httpx.AsyncClient, base: str, interval: str,
                      *, pages: int = 2, min_gap_s: float = 30.0) -> int:
        """补齐历史 + 刷新最新，返回写入条数。带最小间隔，避免重复拉取。"""
        inst = self.inst_id(base)
        if inst is None:
            return 0
        key = (base, interval)
        now = time.monotonic()
        if now - self._last_fill.get(key, 0.0) < min_gap_s:
            return 0
        self._last_fill[key] = now

        bars = await fetch_latest(client, inst, interval)
        if pages > 0:
            try:
                older = await fetch_history(client, inst, interval, pages=pages)
                known = {b["ts"] for b in bars}
                bars = sorted(list(bars) + [b for b in older if b["ts"] not in known],
                              key=lambda r: r["ts"])
            except Exception as exc:  # noqa: BLE001 - 历史补齐失败不影响最新价
                log.warning("[okx-klines] %s %s 历史补齐失败: %r", base, interval, exc)
        # 落库键用交易所原始 instId（BTC-USDT-SWAP），不压缩成 base：
        # 保留完整身份，未来若要区分 USDT/USDC 保证金合约才不会混。
        written = self._persist(inst, interval, bars)
        log.info("[okx-klines] %s %s 写入 %d 根（最新收盘=%s）",
                 inst, interval, written, bars[-1]["closed"] if bars else "—")
        return written
