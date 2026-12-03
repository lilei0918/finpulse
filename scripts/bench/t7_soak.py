"""T7 长时间稳定性 soak：真实本地后端 + 自选列表 + 多周期/切换 + 指标 + WS。

用法：
    .venv/bin/python -m scripts.bench.t7_soak --seconds 3600
    .venv/bin/python -m scripts.bench.t7_soak --seconds 60 --report build/t7/smoke.json

说明：
- 只访问本机 127.0.0.1:8765，不主动触发币安高频请求或封禁。
- 驱动的是真实 HTTP/WS 调用链：K 线本地优先、增量同步、缺口队列、
  指标计算、健康扫描；不修改任何数据。
- 浏览器“Zustand → 图表渲染”不在本脚本内，需配合前端实测；本脚本只测
  后端进程资源、DB/WAL、订阅数、队列与 WS 分段延迟。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import signal
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[2]
INTERVALS = ["1m", "5m", "15m", "1h", "4h"]
INDICATORS = "ema:9,21|rsi:14|atr:14|rvol:20|vwap:day_utc"


def _summarize(values: list[float]) -> dict:
    if not values:
        return {"count": 0}
    ordered = sorted(values)

    def pct(p: float) -> float:
        idx = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * p))))
        return ordered[idx]

    return {
        "count": len(ordered),
        "p50": round(pct(0.50), 3),
        "p95": round(pct(0.95), 3),
        "max": round(ordered[-1], 3),
        "mean": round(sum(ordered) / len(ordered), 3),
    }


def _backend_pid() -> int | None:
    try:
        out = subprocess.run(
            ["pgrep", "-f", "uvicorn app.main:app"], capture_output=True, text=True)
        pids = [int(x) for x in out.stdout.split() if x.strip().isdigit()]
        return pids[0] if pids else None
    except Exception:
        return None


def _proc_sample(pid: int | None) -> dict:
    if pid is None:
        return {}
    try:
        with open(f"/proc/{pid}/statm", "r", encoding="utf-8") as fh:
            pages = int(fh.read().split()[1])
        rss = pages * os.sysconf("SC_PAGE_SIZE") / 1024 / 1024
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as fh:
            parts = fh.read().split()
        ticks = os.sysconf("SC_CLK_TCK")
        cpu_s = (int(parts[13]) + int(parts[14])) / ticks
        return {"rss_mb": round(rss, 1), "cpu_s": round(cpu_s, 2)}
    except Exception:
        return {}


async def _watchlist(client: httpx.AsyncClient, base: str) -> list[str]:
    try:
        payload = (await client.get(f"{base}/api/watchlist")).json()
        keys = payload.get("keys") or []
    except Exception:
        keys = []
    symbols = []
    for key in keys:
        symbol = str(key).split(".")[0]
        if symbol and symbol not in symbols:
            symbols.append(symbol)
    return symbols or ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT"]


async def run(args) -> dict:
    base = args.base
    out = Path(args.report)
    out.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    deadline = started + args.seconds
    pid = _backend_pid()
    samples: list[dict] = []
    latencies = {"exchange_to_local": [], "local_to_broadcast": [],
                 "client_receive_to_parse": []}
    ws_messages = 0
    errors: list[str] = []
    stopped = asyncio.Event()

    if args.signal_stop:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, stopped.set)
            except NotImplementedError:
                pass

    async with httpx.AsyncClient(timeout=20) as client:
        try:
            await client.get(f"{base}/healthz")
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f"后端不可用 {base}: {exc}")
        symbols = await _watchlist(client, base)
        active = symbols[:4]
        cursor = 4
        intervals = [INTERVALS[i % len(INTERVALS)] for i in range(4)]

        async def ws_reader() -> None:
            nonlocal ws_messages
            uri = base.replace("http://", "ws://") + "/ws"
            while not stopped.is_set():
                try:
                    async with websockets.connect(uri, open_timeout=10) as ws:
                        while not stopped.is_set():
                            raw = await asyncio.wait_for(ws.recv(), timeout=30)
                            recv_at = time.time()
                            try:
                                msg = json.loads(raw)
                            except Exception:
                                continue
                            if msg.get("type") != "kline":
                                continue
                            ws_messages += 1
                            exchange = int(msg.get("exchange_ts") or 0)
                            recv = int(msg.get("recv_ts") or 0)
                            broadcast = int(msg.get("broadcast_ts") or 0)
                            if exchange and recv:
                                latencies["exchange_to_local"].append(recv - exchange)
                            if recv and broadcast:
                                latencies["local_to_broadcast"].append(broadcast - recv)
                            latencies["client_receive_to_parse"].append(
                                int(recv_at * 1000) - (broadcast or recv))
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"ws: {type(exc).__name__}: {exc}")
                    await asyncio.sleep(2)

        ws_task = asyncio.create_task(ws_reader(), name="t7-ws")
        last_sample = 0.0
        last_switch = time.time()
        last_indicator = 0.0
        last_health = 0.0
        tick = 0
        try:
            while not stopped.is_set():
                now = time.time()
                if now >= deadline:
                    break
                tick += 1
                # 1) 四张“活跃图”按各自周期请求，并交替 spot/futures。
                for idx, symbol in enumerate(active):
                    params = {
                        "symbol": symbol,
                        "interval": intervals[idx],
                        "limit": args.limit,
                        "spot": "true" if args.spot and idx == 1 else "false",
                    }
                    try:
                        r = await client.get(f"{base}/api/klines", params=params)
                        if r.status_code >= 500:
                            errors.append(f"klines {symbol} {intervals[idx]} {r.status_code}")
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"klines: {type(exc).__name__}: {exc}")

                # 2) 频繁切换标的（30s）与周期（20s）。
                if now - last_switch >= 30:
                    last_switch = now
                    if cursor < len(symbols):
                        active[tick % 4] = symbols[cursor]
                        cursor += 1
                    else:
                        cursor = 4
                        active[tick % 4] = symbols[tick % max(1, len(symbols))]
                if tick % 4 == 0:
                    intervals[tick % 4] = INTERVALS[(tick // 4) % len(INTERVALS)]

                # 3) 指标计算（后台线程池，模拟真实图表）。
                if now - last_indicator >= 20:
                    last_indicator = now
                    symbol = active[tick % 4]
                    try:
                        await client.get(
                            f"{base}/api/indicators/series",
                            params={"symbol": symbol, "interval": intervals[tick % 4],
                                    "limit": 1500, "names": INDICATORS},
                        )
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"indicators: {type(exc).__name__}: {exc}")

                # 4) 健康与存储采样（每分钟）。
                if now - last_health >= 30:
                    last_health = now
                    try:
                        h = await client.get(
                            f"{base}/api/kline-health",
                            params={"symbol": active[0], "interval": intervals[0]})
                        if h.status_code == 200:
                            payload = h.json()
                            sample = {
                                "t": round(now - started, 1),
                                "ws_messages": ws_messages,
                                "subs": payload.get("subscriptions", {}).get("active_feeds"),
                                "repair": payload.get("repair", {}),
                                "storage": {
                                    k: payload.get("storage", {}).get(k)
                                    for k in ("db_bytes", "wal_bytes", "bars_total")
                                },
                                "rest_weight": payload.get("rest", {}).get("weight_used"),
                                "rest_reserved": payload.get("rest", {}).get("weight_reserved"),
                                **_proc_sample(pid),
                            }
                            samples.append(sample)
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"health: {type(exc).__name__}: {exc}")

                await asyncio.sleep(max(0.2, args.interval_s))
        finally:
            stopped.set()
            ws_task.cancel()
            await asyncio.gather(ws_task, return_exceptions=True)

    duration = time.time() - started
    rss = [s["rss_mb"] for s in samples if "rss_mb" in s]
    cpu_delta = []
    for prev, cur in zip(samples, samples[1:]):
        if "cpu_s" not in prev or "cpu_s" not in cur:
            continue
        dt = max(1e-9, cur["t"] - prev["t"])
        cpu_delta.append(max(0.0, (cur["cpu_s"] - prev["cpu_s"]) / dt))
    report = {
        "started_at": datetime.fromtimestamp(started, timezone.utc).isoformat(),
        "duration_s": round(duration, 1),
        "base": base,
        "backend_pid": pid,
        "symbols_used": sorted(set(active)),
        "watchlist_size": len(symbols),
        "ws_messages": ws_messages,
        "samples": samples,
        "rss_mb": _summarize(rss),
        "cpu_cores_est": _summarize(cpu_delta),
        "latency_ms": {k: _summarize(v) for k, v in latencies.items()},
        "errors": errors[-50:],
        "error_count": len(errors),
    }
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "report": str(out),
        "duration_s": report["duration_s"],
        "ws_messages": ws_messages,
        "rss_mb": report["rss_mb"],
        "cpu_cores_est": report["cpu_cores_est"],
        "latency_ms": report["latency_ms"],
        "error_count": report["error_count"],
    }, ensure_ascii=False, indent=2))
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8765")
    parser.add_argument("--seconds", type=int, default=3600)
    parser.add_argument("--interval-s", type=float, default=2.0)
    parser.add_argument("--spot", action="store_true", help="第二张图交替请求 Spot")
    parser.add_argument("--limit", type=int, default=1500,
                        help="K 线请求根数；5000 会拆成多个 1500 根请求，权重更高")
    parser.add_argument("--no-signal", action="store_false", dest="signal_stop")
    parser.add_argument("--report", default=None)
    args = parser.parse_args()
    if args.report is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        args.report = str(ROOT / "build" / "t7" / f"t7-{stamp}.json")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
