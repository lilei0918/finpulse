#!/usr/bin/env python3
"""用交易所官方 REST 交叉验证 FinPulse 的 K 线（只读，不下单）。

用途：审计「数据准确性」时，不能只比 FinPulse 自己的两套实现（可能共享同一个
错误数据源）。这里直接拿 Binance 官方 fapi/spot 与本地 /api/klines 对同一
symbol+interval 的同一批 bar 逐字段比对。

检查项：
1. 时间戳与 OHLCV 是否与交易所逐字段一致；
2. bar 内部一致性：high ≥ max(open, close)、low ≤ min(open, close)、
   close_time == 下一根 open_time - 1；
3. 相邻 bar 间隔是否等于周期（缺口检测的独立复核）；
4. 最后一根是否未收盘（close_time 在未来），不允许把未收盘根当已收盘。

用法：
    .venv/bin/python scripts/audit_kline_vs_exchange.py [--symbol BTCUSDT] [--bars 60]
"""
from __future__ import annotations

import argparse
import json
import ssl
import sys
import time
import urllib.request

LOCAL = "http://127.0.0.1:8765"
INTERVALS = ["1m", "5m", "15m", "1h", "4h", "1d", "1w"]
STEP_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000,
           "4h": 14_400_000, "1d": 86_400_000, "1w": 604_800_000}
CTX = ssl.create_default_context(cafile="/etc/ssl/certs/ca-bundle.crt")


def get_json(url: str):
    request = urllib.request.Request(url, headers={"User-Agent": "finpulse-audit/1"})
    with urllib.request.urlopen(request, timeout=20, context=CTX) as response:
        return json.loads(response.read().decode())


def local_bars(symbol: str, interval: str, limit: int):
    rows = get_json(f"{LOCAL}/api/klines?symbol={symbol}&interval={interval}&limit={limit}")
    return [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]),
             int(r[6])] for r in rows]


def exchange_bars(symbol: str, interval: str, limit: int):
    payload = get_json("https://fapi.binance.com/fapi/v1/klines"
                       f"?symbol={symbol}&interval={interval}&limit={limit}")
    return [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]),
             int(r[6])] for r in payload]


def compare(symbol: str, interval: str, bars: int) -> dict:
    local = local_bars(symbol, interval, bars)
    exchange = exchange_bars(symbol, interval, bars)
    ex_by_ts = {row[0]: row for row in exchange}
    checked = 0
    mismatches = []
    for row in local:
        ref = ex_by_ts.get(row[0])
        if ref is None:
            continue
        checked += 1
        diffs = []
        for idx, label in ((1, "open"), (2, "high"), (3, "low"), (4, "close"), (5, "volume")):
            if abs(row[idx] - ref[idx]) > 1e-9:
                diffs.append(f"{label} {row[idx]} != {ref[idx]}")
        if row[6] != ref[6]:
            diffs.append(f"close_time {row[6]} != {ref[6]}")
        if diffs:
            mismatches.append({row[0]: diffs})
    internal = []
    for prev, nxt in zip(local, local[1:]):
        if nxt[0] - prev[0] != STEP_MS[interval]:
            internal.append(f"间隔 {prev[0]}→{nxt[0]} = {nxt[0] - prev[0]}ms")
        if prev[6] != nxt[0] - 1:
            internal.append(f"close_time {prev[6]} != next_open-1 {nxt[0] - 1}")
        if prev[2] < max(prev[1], prev[4]) or prev[3] > min(prev[1], prev[4]):
            internal.append(f"OHLC 逻辑矛盾 {prev[0]}")
    open_tail = local[-1][6] >= int(time.time() * 1000) if local else False
    return {"symbol": symbol, "interval": interval, "local": len(local),
            "exchange": len(exchange), "checked": checked,
            "mismatches": mismatches, "internal": internal, "last_bar_open": open_tail}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--bars", type=int, default=60)
    args = parser.parse_args()
    failed = 0
    for interval in INTERVALS:
        try:
            result = compare(args.symbol, interval, args.bars)
        except Exception as exc:  # noqa: BLE001 - 审计脚本要如实报错
            print(f"{interval:>4}  跳过：{type(exc).__name__}: {exc}")
            failed += 1
            continue
        ok = not result["mismatches"] and not result["internal"]
        print(f"{interval:>4}  本地 {result['local']:>3} 根 / 交易所 {result['exchange']:>3} 根 "
              f"/ 对得上 {result['checked']:>3} 根  "
              f"OHLCV 不一致 {len(result['mismatches'])}  内部矛盾 {len(result['internal'])}  "
              f"末根未收盘 {result['last_bar_open']}  {'OK' if ok else 'FAIL'}")
        for item in result["mismatches"][:3]:
            print("       mismatch", item)
        for item in result["internal"][:3]:
            print("       internal", item)
        if not ok:
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
