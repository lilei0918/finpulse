"""T3 微测：四图合约归档分片下载/解析/复用。

用本地 mock 提供真实 ZIP，分别测：
- 冷读 136 个分片（无额外网络延时）；
- 冷读 136 个分片（每个请求 20ms 模拟上游延时）；
- 同一 feed 第二次 history（应 0 请求）。
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path

import httpx

from app.sources import futures_klines as fk
from app.sources.futures_klines import FuturesKlines
from .t0 import (
    PYTHON, ROOT, free_port, get_json, post_json, terminate, wait_http,
)

OUT = ROOT / "build" / "t3"
SYMBOLS = ["BTCUSDT", "ETHUSDT", "NVDAUSDT", "XAUUSDT"]


async def read_four(client: httpx.AsyncClient, port: int, delay: float) -> dict:
    klines = FuturesKlines(client)
    caches = {symbol: klines.cache_for(symbol, "15m") for symbol in SYMBOLS}
    await post_json(
        f"http://127.0.0.1:{port}/__control",
        {"archive_delay": delay, "reset": True},
    )
    started = time.perf_counter()
    results = await asyncio.gather(*(
        klines.history(symbol, "15m", caches[symbol]) for symbol in SYMBOLS
    ))
    cold_s = time.perf_counter() - started
    stats = await get_json(f"http://127.0.0.1:{port}/__stats")
    cold_requests = sum(v for k, v in stats["requests"].items() if k.startswith("archive:"))
    await post_json(f"http://127.0.0.1:{port}/__control", {"reset": True})
    started = time.perf_counter()
    warm = await asyncio.gather(*(
        klines.history(symbol, "15m", caches[symbol]) for symbol in SYMBOLS
    ))
    warm_s = time.perf_counter() - started
    stats = await get_json(f"http://127.0.0.1:{port}/__stats")
    warm_requests = sum(v for k, v in stats["requests"].items() if k.startswith("archive:"))
    return {
        "delay_s": delay,
        "cold_ms": round(cold_s * 1000, 2),
        "cold_requests": cold_requests,
        "cold_bars": [len(rows) for rows in results],
        "stats": {
            "requests": klines.stats["requests"],
            "download_s": round(klines.stats["download_s"], 4),
            "parse_s": round(klines.stats["parse_s"], 4),
            "missing": klines.stats["missing"],
            "errors": klines.stats["errors"],
        },
        "warm_ms": round(warm_s * 1000, 2),
        "warm_requests": warm_requests,
        "warm_empty": all(not rows for rows in warm),
    }


async def verify_chart_feeds(client: httpx.AsyncClient, ws_base: str) -> dict:
    """走真实图表入口，确认四图订阅 mock 的 kline 流且末根价格匹配。"""
    fk.WS_MARKET = f"{ws_base}/market/stream"
    klines = FuturesKlines(client)
    try:
        results = await asyncio.gather(*(
            klines.bars(symbol, "15m", 24) for symbol in SYMBOLS
        ))
        await asyncio.sleep(1.2)
        stats = await get_json(f"{ws_base.replace('ws://', 'http://')}/__stats")
        seen = set(stats.get("streams_seen") or [])
        expected = {f"{symbol.lower()}@kline_15m" for symbol in SYMBOLS}
        mock_last = stats.get("kline_last") or {}
        checks = {}
        for symbol, (rows, _live) in zip(SYMBOLS, results):
            chart_last = float(rows[-1][4]) if rows else None
            want = mock_last.get(symbol)
            checks[symbol] = {
                "mock": want,
                "chart": chart_last,
                "ok": bool(want and chart_last and abs(chart_last / want - 1.0) <= 0.005),
            }
        return {
            "missing_streams": sorted(expected - seen),
            "seen_streams": sorted(s for s in seen if "@kline" in s),
            "prices": checks,
            "ok": not (expected - seen) and all(v["ok"] for v in checks.values()),
        }
    finally:
        await klines.close()


async def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    ws_base = f"ws://127.0.0.1:{port}"
    log = open(OUT / "t3-mock.log", "wb")
    proc = subprocess.Popen(
        [str(PYTHON), "-m", "scripts.bench.t0_mock", "--port", str(port)],
        cwd=str(ROOT), stdout=log, stderr=log, start_new_session=True,
    )
    try:
        await wait_http(base + "/__health")
        fk.ARCHIVE = base + "/data/futures/um"
        async with httpx.AsyncClient(timeout=60) as client:
            # 预热 mock 的 ZIP 缓存；否则首轮会把 ZIP 生成时间算进“下载”。
            warmup = FuturesKlines(client)
            await asyncio.gather(*(
                warmup.history(symbol, "15m", warmup.cache_for(symbol, "15m"))
                for symbol in SYMBOLS
            ))
            await post_json(f"http://127.0.0.1:{port}/__control", {"reset": True})
            no_delay = await read_four(client, port, 0.0)
            with_delay = await read_four(client, port, 0.02)
            chart_verify = await verify_chart_feeds(client, ws_base)
        result = {
            "symbols": SYMBOLS,
            "interval": "15m",
            "no_delay": no_delay,
            "delay_20ms": with_delay,
            "chart_verify": chart_verify,
            "network_estimate_ms": round(with_delay["cold_ms"] - no_delay["cold_ms"], 2),
            "local_download_parse_merge_ms": round(no_delay["cold_ms"], 2),
        }
        (OUT / "t3-klines.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        terminate(proc, "mock")
        log.close()


if __name__ == "__main__":
    asyncio.run(main())
