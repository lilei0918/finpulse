"""低负载 K 线 60 分钟长稳检查。

每 60 秒对若干标的拉一次 24 根 K 线（低权重），同时检查后端 journal 是否
出现 418/429/封禁。用于 T7 事故后的低负载复跑验收。

用法：
    .venv/bin/python scripts/kline_soak_check.py --minutes 60
退出码：0 = 无 418/429 且请求成功率 >= 99%；1 = 有封禁或失败过多。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
import urllib.error
import urllib.request

DEFAULT_SYMBOLS = ("BTCUSDT", "ETHUSDT", "NVDAUSDT", "XAUUSDT")
BASE = "http://127.0.0.1:8765"


def journal_ban_hits(since: str) -> int:
    try:
        out = subprocess.run(
            ["journalctl", "--user", "-u", "finpulse-backend.service",
             "--since", since, "--no-pager"],
            capture_output=True, text=True, timeout=20,
        ).stdout
    except Exception:
        return 0
    return sum(1 for line in out.splitlines()
               if "418" in line or "429" in line or "封禁" in line)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=60)
    ap.add_argument("--interval", type=float, default=60)
    ap.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    ap.add_argument("--base", default=BASE)
    args = ap.parse_args()

    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    deadline = time.time() + args.minutes * 60
    total = errors = bans = 0
    max_latency = 0.0
    started = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    print(f"[soak] start {started} minutes={args.minutes} symbols={symbols}", flush=True)

    while time.time() < deadline:
        for symbol in symbols:
            url = f"{args.base}/api/klines?symbol={symbol}&interval=15m&limit=24"
            t0 = time.perf_counter()
            try:
                with urllib.request.urlopen(url, timeout=20) as resp:
                    body = json.load(resp)
                    ok = resp.status == 200 and isinstance(body, list) and bool(body)
                    source = resp.headers.get("X-Tboard-Kline-Source", "")
            except urllib.error.HTTPError as exc:
                ok = False
                source = f"HTTP {exc.code}"
                if exc.code in (418, 429):
                    bans += 1
            except Exception as exc:  # noqa: BLE001
                ok = False
                source = type(exc).__name__
            latency = time.perf_counter() - t0
            max_latency = max(max_latency, latency)
            total += 1
            if not ok:
                errors += 1
                print(f"[soak] FAIL {symbol} {source} {latency*1000:.0f}ms", flush=True)
        now = time.strftime("%H:%M:%S")
        print(f"[soak] {now} req={total} err={errors} bans={bans} "
              f"max={max_latency*1000:.0f}ms", flush=True)
        time.sleep(max(1.0, args.interval))

    bans += journal_ban_hits(started)
    ok_rate = (total - errors) / total if total else 0.0
    status = "PASS" if bans == 0 and ok_rate >= 0.99 else "FAIL"
    print(f"[soak] {status} requests={total} errors={errors} "
          f"ok_rate={ok_rate:.3%} ban_hits={bans} max_latency={max_latency*1000:.0f}ms",
          flush=True)
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
