"""Independent Binance Vision OHLCV validation.

Daily Vision ZIPs are read-only references; they never overwrite local data.  A
mismatch is reported so the operator can distinguish exchange/archive issues from
CCXT or realtime problems.
"""
from __future__ import annotations

import asyncio
import csv
import io
import zipfile
from datetime import date, datetime, timezone
from typing import Optional

import httpx

from .model import Bar
from .normalize import binance_bar

VISION_BASE = "https://data.binance.vision/data/futures/um/daily/klines"
VISION_INTERVALS = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d"}


def vision_url(symbol: str, interval: str, day: date) -> str:
    return f"{VISION_BASE}/{symbol.upper()}/{interval}/{symbol.upper()}-{interval}-{day.isoformat()}.zip"


async def fetch_vision_bars(client: httpx.AsyncClient, symbol: str, interval: str,
                            day: date) -> Optional[list[Bar]]:
    if interval not in VISION_INTERVALS:
        raise ValueError(f"unsupported Vision interval: {interval}")
    # 必须显式跟随重定向：共享的 app.state.http 是 httpx.AsyncClient(timeout=15)，
    # 默认不跟随 3xx。data.binance.vision 会 302 到 CDN，不跟随就会拿到一个空响应体，
    # 接着 BadZipFile 被兜成 quality=error —— 表现为"每日对账全部失败"的假警报。
    response = await client.get(vision_url(symbol, interval, day), timeout=30,
                                follow_redirects=True)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    rows: list[list] = []
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        name = archive.namelist()[0]
        text = io.TextIOWrapper(archive.open(name), encoding="utf-8")
        for row in csv.reader(text):
            if not row or not row[0].strip().isdigit():
                continue
            rows.append(row)
    return [binance_bar(row, interval, source="binance-vision") for row in rows]


def compare_local_to_vision(local: dict[int, list], vision: list[Bar], *,
                            tolerance: float = 1e-9) -> dict:
    local_ts = set(int(ts) for ts in local)
    vision_ts = {bar.ts for bar in vision}
    common = local_ts & vision_ts
    mismatches = []
    for bar in vision:
        if bar.ts not in common:
            continue
        row = local[bar.ts]
        checks = {
            "open": (bar.open, row[1]), "high": (bar.high, row[2]),
            "low": (bar.low, row[3]), "close": (bar.close, row[4]),
            "volume": (bar.volume, row[5]),
            "quote_volume": (bar.quote_volume, row[7] if len(row) > 7 else None),
        }
        for name, (left, right) in checks.items():
            if left is None and right is None:
                continue
            if left is None or right is None:
                mismatches.append({"ts": bar.ts, "field": name, "vision": left,
                                   "local": right})
            elif abs(float(left) - float(right)) > max(tolerance, abs(float(left)) * 1e-10):
                mismatches.append({"ts": bar.ts, "field": name, "vision": left,
                                   "local": right})
    return {
        "quality": ("insufficient" if not common else
                    "ok" if not mismatches and local_ts == vision_ts else "partial"),
        "local_count": len(local_ts), "vision_count": len(vision_ts),
        "compared": len(common), "only_local": len(local_ts - vision_ts),
        "only_vision": len(vision_ts - local_ts),
        "mismatch_count": len(mismatches), "mismatches": mismatches[:20],
    }


async def validate_day(client: httpx.AsyncClient, db, symbol: str, interval: str,
                       day: date, market: str = "futures") -> dict:
    day_start = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)
    day_end = day_start + 86_400_000
    local_day = await asyncio.to_thread(db.load_bars, symbol, interval,
                                        start_ts=day_start, end_ts=day_end - 1, market=market)
    vision = await fetch_vision_bars(client, symbol, interval, day)
    if vision is None:
        return {"quality": "insufficient", "reason": "Vision archive not published",
                "symbol": symbol, "interval": interval, "date": day.isoformat(),
                "source": "binance-vision"}
    result = compare_local_to_vision(local_day, vision)
    result.update({"symbol": symbol, "interval": interval, "date": day.isoformat(),
                   "source": "binance-vision",
                   "url": vision_url(symbol, interval, day)})
    return result
