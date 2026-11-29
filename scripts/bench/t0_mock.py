"""T0 模拟上游：Binance REST / WS / 合约归档 ZIP / 资讯空响应。

只用于基线测量。所有 URL 都由 t0_backend.py 在进程内改写到本服务，
生产代码和配置不包含这里的地址。

启动：
    .venv/bin/python -m scripts.bench.t0_mock --port 19001

控制：
    GET  /__stats
    POST /__control {"profile":"normal"|"burst","fapi_klines":"ok"|"451","reset":true}
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import io
import json
import math
import os
import random
import time
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

# websockets 在 import 时读取这个上限；必须在 uvicorn/websockets 之前设置。
os.environ.setdefault("WEBSOCKETS_MAX_LINE_LENGTH", str(256 * 1024))

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response

# websockets 的旧版服务端把 HTTP 请求行硬编码限制在 8 KiB，而 Binance
# 组合流 URL 约 12 KiB。只在 mock 进程内放宽这个安全上限。
try:
    import websockets.legacy.http as _ws_http
    _ws_http.MAX_LINE_LENGTH = 256 * 1024
    _ws_http.MAX_HEADERS = 256
except Exception:  # noqa: BLE001
    pass

app = FastAPI(title="T0 mock upstream")


class State:
    def __init__(self) -> None:
        self.profile = "normal"
        self.fapi_klines = "ok"
        self.archive_delay = 0.0
        self.news_delay = 0.0
        self.started = time.time()
        self.requests: Counter[str] = Counter()
        self.ws_messages = 0
        self.ws_bytes = 0
        self.ws_connections = 0
        self.ws_active = 0
        self.ws_stream_counts: list[int] = []
        self.streams_seen: set[str] = set()
        self.kline_last: dict[str, float] = {}
        self.prices: dict[str, float] = {}
        self._archive_cache: dict[str, bytes] = {}
        self._kline_cache: dict[tuple, list] = {}
        self._rng = random.Random(20261129)

    def price(self, symbol: str) -> float:
        value = self.prices.get(symbol)
        if value is None:
            # 不同标的给不同量级，避免所有图完全一样。
            seed = sum(ord(c) for c in symbol)
            value = 10.0 + (seed % 9000) / 10.0
            if symbol.startswith("BTC"):
                value = 90_000.0
            elif symbol.startswith("ETH"):
                value = 3_200.0
            elif symbol.startswith("XAU"):
                value = 2_650.0
            elif symbol.startswith("NVDA"):
                value = 185.0
            self.prices[symbol] = value
        return value

    def walk(self, symbol: str) -> float:
        value = self.price(symbol)
        value *= 1.0 + self._rng.uniform(-0.00015, 0.00015)
        self.prices[symbol] = value
        return value

    def reset(self) -> None:
        self.requests.clear()
        self.ws_messages = 0
        self.ws_bytes = 0
        self.ws_connections = 0
        self.streams_seen.clear()
        self.kline_last.clear()


state = State()

INTERVAL_MS = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "2h": 7_200_000,
    "4h": 14_400_000,
    "6h": 21_600_000,
    "8h": 28_800_000,
    "12h": 43_200_000,
    "1d": 86_400_000,
}


def _now_ms() -> int:
    return int(time.time() * 1000)


def _bar(ts: int, base: float, step: int) -> list[Any]:
    # 确定性的小幅波动，便于跨运行比较。
    phase = (ts // max(step, 1)) % 997
    drift = math.sin(phase / 37.0) * base * 0.002
    open_ = base + drift
    close = base + math.sin((phase + 3) / 41.0) * base * 0.002
    high = max(open_, close) + base * 0.0008
    low = min(open_, close) - base * 0.0008
    volume = 10.0 + (phase % 91) / 10.0
    return [ts, round(open_, 6), round(high, 6), round(low, 6),
            round(close, 6), round(volume, 6), ts + step - 1,
            round(volume * close, 4), 12, round(volume * 0.5, 4),
            round(volume * close * 0.5, 4), "0"]


def _gen_klines(symbol: str, interval: str, limit: int, end_time: int | None) -> list[list[Any]]:
    step = INTERVAL_MS.get(interval, 900_000)
    end = int(end_time) if end_time else _now_ms()
    last = end - (end % step) - step
    start = last - (limit - 1) * step
    base = state.price(symbol)
    return [_bar(start + i * step, base, step) for i in range(limit)]


def _parse_stamp(filename: str) -> tuple[str, str]:
    # BTCUSDT-15m-2026-11-28.zip / BTCUSDT-15m-2026-11.zip
    stem = filename[:-4] if filename.endswith(".zip") else filename
    parts = stem.split("-")
    if len(parts) >= 5:
        return "daily", "-".join(parts[-3:])
    return "monthly", "-".join(parts[-2:])


def _archive_rows(symbol: str, interval: str, stamp: str) -> list[list[Any]]:
    step = INTERVAL_MS.get(interval, 900_000)
    base = state.price(symbol)
    if len(stamp) == 10:
        start = datetime.strptime(stamp, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        end = start + timedelta(days=1)
    else:
        start = datetime.strptime(stamp + "-01", "%Y-%m-%d").replace(tzinfo=timezone.utc)
        nxt = (start + timedelta(days=32)).replace(day=1)
        end = nxt
    t = int(start.timestamp() * 1000)
    stop = int(end.timestamp() * 1000)
    rows = []
    while t < stop:
        rows.append(_bar(t, base, step))
        t += step
    return rows


def _zip_bytes(symbol: str, interval: str, stamp: str) -> bytes:
    key = f"{symbol}|{interval}|{stamp}"
    cached = state._archive_cache.get(key)
    if cached is not None:
        return cached
    rows = _archive_rows(symbol, interval, stamp)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for row in rows:
        writer.writerow(row)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
        zf.writestr(f"{symbol}-{interval}-{stamp}.csv", buf.getvalue())
    data = out.getvalue()
    state._archive_cache[key] = data
    return data


@app.get("/__health")
async def health():
    return {"ok": True, "uptime": time.time() - state.started}


@app.get("/__stats")
async def stats():
    return {
        "profile": state.profile,
        "fapi_klines": state.fapi_klines,
        "archive_delay": state.archive_delay,
        "news_delay": state.news_delay,
        "requests": dict(state.requests),
        "ws_messages": state.ws_messages,
        "ws_bytes": state.ws_bytes,
        "ws_connections": state.ws_connections,
        "ws_active": state.ws_active,
        "ws_stream_counts": state.ws_stream_counts[-8:],
        "streams_seen": sorted(state.streams_seen),
        "kline_last": {k: round(v, 6) for k, v in state.kline_last.items()},
        "server_ts": time.time(),
    }


@app.post("/__control")
async def control(payload: dict[str, Any]):
    if "profile" in payload:
        state.profile = str(payload["profile"])
    if "fapi_klines" in payload:
        state.fapi_klines = str(payload["fapi_klines"])
    if "archive_delay" in payload:
        state.archive_delay = float(payload["archive_delay"] or 0)
    if "news_delay" in payload:
        state.news_delay = float(payload["news_delay"] or 0)
    if payload.get("reset"):
        state.reset()
    return await stats()


# ---------------------------------------------------------------- REST / spot
@app.get("/fapi/v1/ticker/24hr")
async def ticker_24hr(symbol: str | None = None):
    state.requests["ticker_24hr"] += 1

    def row(sym: str) -> dict[str, Any]:
        p = state.price(sym)
        return {
            "symbol": sym,
            "priceChangePercent": "1.23",
            "priceChange": "100.0",
            "weightedAvgPrice": str(p),
            "prevClosePrice": str(p),
            "lastPrice": str(p),
            "lastQty": "1",
            "bidPrice": str(p - 0.01),
            "askPrice": str(p + 0.01),
            "openPrice": str(p * 0.99),
            "highPrice": str(p * 1.01),
            "lowPrice": str(p * 0.98),
            "volume": "12345.6",
            "quoteVolume": "9876543.2",
            "openTime": _now_ms() - 86_400_000,
            "closeTime": _now_ms(),
            "count": 1000,
        }

    if symbol:
        return row(symbol)
    return [row(s) for s in sorted(state.prices) or ["BTCUSDT", "ETHUSDT", "NVDAUSDT", "XAUUSDT"]]


@app.get("/fapi/v1/premiumIndex")
async def premium_index(symbol: str):
    state.requests["premium_index"] += 1
    p = state.price(symbol)
    return {
        "symbol": symbol,
        "markPrice": str(p),
        "indexPrice": str(p * 0.999),
        "lastFundingRate": "0.0001",
        "nextFundingTime": _now_ms() + 3_600_000,
        "time": _now_ms(),
    }


@app.get("/fapi/v1/openInterest")
async def open_interest(symbol: str):
    state.requests["open_interest"] += 1
    return {"symbol": symbol, "openInterest": "123456.7", "time": _now_ms()}


@app.get("/futures/data/{name}")
async def futures_data(name: str, symbol: str = "", period: str = "5m", limit: int = 1):
    state.requests[f"futures_data:{name}"] += 1
    return [{
        "symbol": symbol,
        "longShortRatio": "1.12",
        "buySellRatio": "1.08",
        "timestamp": _now_ms() - 60_000,
    }]


@app.get("/fapi/v1/exchangeInfo")
async def exchange_info():
    state.requests["exchange_info"] += 1
    symbols = [
        {
            "symbol": s,
            "baseAsset": s.removesuffix("USDT"),
            "quoteAsset": "USDT",
            "contractType": "PERPETUAL",
            "underlyingType": "COIN" if s in {"BTCUSDT", "ETHUSDT"} else "EQUITY",
            "status": "TRADING",
        }
        for s in sorted(state.prices)
    ]
    if not symbols:
        symbols = [{"symbol": "BTCUSDT", "baseAsset": "BTC", "quoteAsset": "USDT",
                    "contractType": "PERPETUAL", "underlyingType": "COIN", "status": "TRADING"}]
    return {"symbols": symbols}


@app.get("/api/v3/ticker/price")
async def spot_price(symbol: str):
    state.requests["spot_price"] += 1
    return {"symbol": symbol, "price": str(state.price(symbol))}


@app.get("/api/v3/klines")
async def spot_klines(symbol: str, interval: str = "1m", limit: int = 500,
                      endTime: int | None = None):
    state.requests["spot_klines"] += 1
    return _gen_klines(symbol, interval, max(1, min(limit, 1000)), endTime)


@app.get("/fapi/v1/klines")
async def fapi_klines(symbol: str, interval: str = "1m", limit: int = 500,
                      endTime: int | None = None):
    state.requests["fapi_klines"] += 1
    if state.fapi_klines == "451":
        return Response(
            content=json.dumps({
                "code": -1003,
                "msg": "Way too many requests; IP banned until 9999999999999",
            }),
            status_code=451,
            media_type="application/json",
        )
    return _gen_klines(symbol, interval, max(1, min(limit, 1500)), endTime)


@app.get("/data/futures/um/{frequency}/klines/{symbol}/{interval}/{filename}")
async def archive(frequency: str, symbol: str, interval: str, filename: str):
    state.requests[f"archive:{frequency}"] += 1
    if state.archive_delay:
        await asyncio.sleep(state.archive_delay)
    _, stamp = _parse_stamp(filename)
    return Response(content=_zip_bytes(symbol, interval, stamp), media_type="application/zip")


# ---------------------------------------------------------------- news fallbacks
@app.get("/public/v1/news")
async def eqn_news(limit: int = 50, channel: str = ""):
    state.requests["eqn_news"] += 1
    if state.news_delay:
        await asyncio.sleep(state.news_delay)
    return {"items": []}


@app.get("/v1/news")
async def one_ms_news(limit: int = 80, fields: str = ""):
    state.requests["one_ms_news"] += 1
    if state.news_delay:
        await asyncio.sleep(state.news_delay)
    return {"data": []}


@app.get("/rss")
async def rss():
    state.requests["rss"] += 1
    if state.news_delay:
        await asyncio.sleep(state.news_delay)
    return Response(
        content='<?xml version="1.0"?><rss version="2.0"><channel><title>mock</title></channel></rss>',
        media_type="application/rss+xml",
    )


# ---------------------------------------------------------------- WS streams
def _agg_rate(symbol: str) -> float:
    if state.profile == "burst":
        if symbol == "BTCUSDT":
            return 500.0
        if symbol in {"ETHUSDT", "NVDAUSDT", "XAUUSDT"}:
            return 100.0
        return 5.0
    # normal: 每个标的 1 条/秒成交；另有 markPrice/ticker/bookTicker 各 1 条/秒。
    return 1.0


def _stream_kind(stream: str) -> tuple[str, str]:
    raw = stream.lower()
    symbol = raw.split("@", 1)[0].upper()
    if "@aggtrade" in raw:
        return "aggTrade", symbol
    if "@markprice" in raw:
        return "markPrice", symbol
    if "@bookticker" in raw:
        return "bookTicker", symbol
    if "@ticker" in raw:
        return "ticker", symbol
    if "@kline" in raw:
        return "kline", symbol
    return "unknown", symbol


def _event(kind: str, symbol: str) -> dict[str, Any]:
    now = _now_ms()
    p = state.walk(symbol)
    if kind == "aggTrade":
        return {"e": "aggTrade", "E": now, "s": symbol, "p": str(p), "q": "0.01"}
    if kind == "markPrice":
        return {"e": "markPriceUpdate", "E": now, "s": symbol, "p": str(p),
                "i": str(p * 0.999), "r": "0.0001", "T": now + 3_600_000}
    if kind == "bookTicker":
        return {"e": "bookTicker", "s": symbol, "b": str(p - 0.01), "a": str(p + 0.01)}
    if kind == "kline":
        step = 900_000
        state.kline_last[symbol] = p
        return {"e": "kline", "E": now, "s": symbol,
                "k": {"t": now - now % step, "o": str(p), "h": str(p * 1.001),
                      "l": str(p * 0.999), "c": str(p), "v": "1.0"}}
    return {"e": "24hrTicker", "E": now, "s": symbol, "c": str(p),
            "P": "1.23", "q": "9876543.2", "v": "12345.6", "closeTime": now}


async def _produce(ws: WebSocket, streams: list[str]) -> None:
    loop = asyncio.get_running_loop()
    parsed: list[tuple[str, str]] = []
    accum: list[float] = []
    last = loop.time()
    while True:
        now = loop.time()
        dt = min(now - last, 0.25)
        last = now
        if len(streams) != len(parsed):
            parsed = [_stream_kind(s) for s in list(streams)]
            accum = [0.0] * len(parsed)
        outgoing: list[str] = []
        for i, (kind, symbol) in enumerate(parsed):
            rate = _agg_rate(symbol) if kind in ("aggTrade", "kline") else 1.0
            accum[i] += rate * dt
            count = int(accum[i])
            if count:
                accum[i] -= count
                # 单次最多补 64 条，避免 mock 自己拖慢循环。
                for _ in range(min(count, 64)):
                    payload = json.dumps(
                        {"stream": streams[i], "data": _event(kind, symbol)},
                        separators=(",", ":"),
                    )
                    outgoing.append(payload)
        if outgoing:
            for payload in outgoing:
                await ws.send_text(payload)
                state.ws_messages += 1
                state.ws_bytes += len(payload)
        await asyncio.sleep(0.01)


@app.websocket("/{path:path}")
async def ws_endpoint(websocket: WebSocket, path: str):
    await websocket.accept()
    streams = [s for s in (websocket.query_params.get("streams") or "").split("/") if s]
    state.streams_seen.update(streams)
    state.ws_connections += 1
    state.ws_active += 1
    state.requests[f"ws:{path}"] += 1

    async def reader() -> None:
        nonlocal streams
        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if msg.get("method") == "SUBSCRIBE":
                params = [str(x) for x in (msg.get("params") or []) if x]
                before = len(streams)
                streams.extend(x for x in params if x not in streams)
                state.streams_seen.update(params)
                if len(streams) != before:
                    state.ws_stream_counts.append(len(streams))
                state.requests["ws_subscribe"] += 1

    tasks = [asyncio.create_task(reader(), name="mock-ws-reader"),
             asyncio.create_task(_produce(websocket, streams), name="mock-ws-producer")]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
        pass
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        state.ws_active -= 1


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--log-level", default="warning")
    args = parser.parse_args()
    # httptools 默认把请求行限制在 8KB；Binance 组合流 URL 约 12KB。
    # h11 允许更长的请求头，mock 必须能接住真实长度的订阅 URL。
    uvicorn.run(app, host=args.host, port=args.port, log_level=args.log_level,
                access_log=False, http="h11",
                h11_max_incomplete_event_size=256 * 1024,
                ws_max_queue=4096)


if __name__ == "__main__":
    main()
