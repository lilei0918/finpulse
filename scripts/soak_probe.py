#!/usr/bin/env python3
"""长跑基线探针（soak probe）。

从进程外部按固定间隔采样，不做任何写操作，也不改服务配置：

- RSS / 虚拟内存、线程数、文件描述符（`/proc/<pid>/status`、`/proc/<pid>/fd`）
- 后端接口延迟（`/api/health`、`/api/trading/v1/status`、`/api/kline-health`）
- 关键状态：交易库是否降级、私有流静默、K 线缺口、修复队列
- asyncio 侧无法从外部读任务数，这里用「WS 客户端数 + 线程数」近似观察增长

输出：终端逐行摘要 + `--json out.json` 全量样本。结束时打印每一列的首末值，
便于判断「是否单调增长」。真实长跑（≥24h）请用 systemd timer 或 nohup 起，
本脚本只负责采样本，不做结论。

用法：
    .venv/bin/python scripts/soak_probe.py --minutes 10 --json /tmp/soak.json
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8765"


def _pid() -> int | None:
    try:
        out = subprocess.run(["pgrep", "-f", "uvicorn app.main:app"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    pids = [line.strip() for line in out.split() if line.strip()]
    return int(pids[0]) if pids else None


def read_proc(pid: int) -> dict:
    data = {"rss_kb": None, "vm_kb": None, "threads": None, "fds": None}
    try:
        with open(f"/proc/{pid}/status", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    data["rss_kb"] = int(line.split()[1])
                elif line.startswith("VmSize:"):
                    data["vm_kb"] = int(line.split()[1])
                elif line.startswith("Threads:"):
                    data["threads"] = int(line.split()[1])
    except OSError:
        pass
    try:
        data["fds"] = len(os.listdir(f"/proc/{pid}/fd"))
    except OSError:
        pass
    return data


def get_json(path: str, timeout: float = 10.0) -> tuple[dict | None, float]:
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as response:
            body = json.loads(response.read().decode())
        return body, (time.perf_counter() - started) * 1000
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None, (time.perf_counter() - started) * 1000


def sample(pid: int | None) -> dict:
    row: dict = {"ts": int(time.time() * 1000)}
    row.update(read_proc(pid) if pid else {"rss_kb": None, "vm_kb": None,
                                           "threads": None, "fds": None})
    health, ms = get_json("/api/health")
    row["health_ms"] = round(ms, 1)
    if health:
        row["health_status"] = health.get("status")
        row["problems"] = len(health.get("problems") or [])
        row["ws_clients"] = health.get("websocket_clients")
        trading = health.get("trading") or {}
        row["storage_degraded"] = bool((trading.get("storage") or {}).get("degraded"))
        row["silent_streams"] = len(trading.get("silent_streams") or [])
    status, ms = get_json("/api/trading/v1/status")
    row["trading_status_ms"] = round(ms, 1)
    if status:
        row["accounts_ready"] = sum(1 for a in status.get("accounts", [])
                                    if a.get("status") == "READY")
        row["recon_runs"] = (status.get("reconciliation") or {}).get("runs")
    kline, ms = get_json("/api/kline-health?symbol=BTCUSDT&interval=5m")
    row["kline_health_ms"] = round(ms, 1)
    if kline:
        items = kline.get("items") or [{}]
        row["kline_quality"] = items[0].get("quality")
        row["kline_missing"] = items[0].get("missing_count")
        row["repair_pending"] = (kline.get("repair") or {}).get("pending")
    return row


def summarize(rows: list[dict]) -> int:
    if not rows:
        print("没有采到样本")
        return 1
    print(f"\n样本数 {len(rows)}，覆盖 {round((rows[-1]['ts'] - rows[0]['ts']) / 60000, 1)} 分钟")
    monotonic_growth = 0
    for key, unit in (("rss_kb", "KB"), ("vm_kb", "KB"), ("threads", ""),
                      ("fds", ""), ("ws_clients", ""),
                      ("health_ms", "ms"), ("trading_status_ms", "ms"),
                      ("kline_health_ms", "ms")):
        values = [r[key] for r in rows if r.get(key) is not None]
        if len(values) < 2:
            continue
        first, last = values[0], values[-1]
        growth = last - first
        trend = "↑" if growth > 0 else ("↓" if growth < 0 else "=")
        flag = ""
        # 只对资源类指标判「单调增长」，延迟类会随负载抖动。
        if key in ("rss_kb", "vm_kb", "threads", "fds") and growth > 0:
            steps = [b - a for a, b in zip(values, values[1:]) if b - a > 0]
            if steps and len(steps) >= len(values) * 0.6:
                monotonic_growth += 1
                flag = "  ← 持续上行，需要更长窗口确认是否泄漏"
        print(f"  {key:>18}{unit:<3} {first:>10} → {last:>10}  {trend}{abs(growth):<8} "
              f"median={statistics.median(values):.0f}{flag}")
    problems = [r for r in rows if (r.get("problems") or 0) > 0]
    print(f"  带 problems 的样本: {len(problems)}/{len(rows)}")
    if monotonic_growth:
        print(f"\n警告：{monotonic_growth} 个资源指标在本次窗口内持续上行。"
              "短窗口不足以判定泄漏，请用 ≥24h 样本复核。")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=10.0)
    parser.add_argument("--interval", type=float, default=10.0)
    parser.add_argument("--json", default="")
    args = parser.parse_args()

    pid = _pid()
    if pid is None:
        print("找不到 uvicorn 进程（pgrep -f 'uvicorn app.main:app'）", file=sys.stderr)
        return 2
    print(f"采样进程 pid={pid}，每 {args.interval}s 一次，共 {args.minutes} 分钟")

    deadline = time.time() + args.minutes * 60
    rows: list[dict] = []
    try:
        while time.time() < deadline:
            row = sample(pid)
            rows.append(row)
            print(f"{time.strftime('%H:%M:%S')} rss={row.get('rss_kb')}KB "
                  f"fd={row.get('fds')} thr={row.get('threads')} "
                  f"health={row.get('health_ms')}ms trading={row.get('trading_status_ms')}ms "
                  f"problems={row.get('problems')}")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n中断，输出已采集样本")
    code = summarize(rows)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(rows, handle, ensure_ascii=False)
        print(f"样本已写入 {args.json}")
    return code


if __name__ == "__main__":
    sys.exit(main())
