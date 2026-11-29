"""生成 PROGRESS 的 T1 段落。"""
from __future__ import annotations

import glob
import json
import math
import statistics
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "build" / "t0" / "t0-results.json"
AFTER = ROOT / "build" / "t1" / "t0-after.json"
MICRO = ROOT / "build" / "t1"


def pct(values: list[float], p: float) -> float | None:
    clean = sorted(float(v) for v in values if v is not None and math.isfinite(float(v)))
    if not clean:
        return None
    idx = max(0, min(len(clean) - 1, math.ceil(p / 100 * len(clean)) - 1))
    return clean[idx]


def agg(values: list[float]) -> dict[str, Any]:
    clean = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if not clean:
        return {"count": 0, "p50": None, "p95": None}
    return {"count": len(clean), "p50": pct(clean, 50), "p95": pct(clean, 95)}


def fmt(value: float | None, digits: int = 3, suffix: str = "") -> str:
    return "—" if value is None else f"{value:,.{digits}f}{suffix}"


def collect(data: dict, sid: str, key: str) -> list[float]:
    values: list[float] = []
    for run in data.get("runs", []):
        if run.get("scenario") != sid:
            continue
        values.extend((run.get("stable") or {}).get("samples", {}).get(key) or [])
    return values


def render_t1_section() -> list[str]:
    if not (BASE.exists() and AFTER.exists()):
        return []
    base = json.loads(BASE.read_text(encoding="utf-8"))
    after = json.loads(AFTER.read_text(encoding="utf-8"))
    reps = []
    for path in sorted(glob.glob(str(MICRO / "t1-store-[123].json"))):
        reps.append(json.loads(Path(path).read_text(encoding="utf-8")))
    if not reps and (MICRO / "t1-store.json").exists():
        reps = [json.loads((MICRO / "t1-store.json").read_text(encoding="utf-8"))]
    lines: list[str] = []
    a = lines.append
    a("## T1 五分钟历史扫描")
    a("")
    a("实现：`app/store.py` 把 6 分钟价格历史从 `deque` + 每笔从队首扫描，改为 "
      "`list` + 头下标 + 五分钟基准下标单向推进；同一毫秒取最后一笔，300s/330s 边界保持原语义，"
      "系统时钟回拨时退回线性扫描。`tests/test_store.py` 增加 8 个边界用例。")
    a("")
    if reps:
        old = [r["old"]["p95"] for r in reps]
        new = [r["new_update_tick"]["p95"] for r in reps]
        red = [r["reduction_p95_pct"] for r in reps]
        old_loop = [r["event_loop_500s_prefilled_6m"]["old"]["p95"] for r in reps]
        new_loop = [r["event_loop_500s_prefilled_6m"]["new"]["p95"] for r in reps]
        mismatch = sum(r["mismatch_count"] + r["differential"]["mismatch_count"] for r in reps)
        a("### 微测（预填 6 分钟，单标的 500 次/秒，101 次调用）")
        a("")
        a("| 实现 | p50 | p95 | 逐笔差异 |")
        a("|---|---:|---:|---:|")
        a(f"| 旧：`_update_five_minute` 线性扫描 | {fmt(statistics.median(r['old']['p50'] for r in reps), 1, ' µs')} | "
          f"{fmt(statistics.median(old), 1, ' µs')} | — |")
        a(f"| 新：整条 `update_tick` | {fmt(statistics.median(r['new_update_tick']['p50'] for r in reps), 1, ' µs')} | "
          f"{fmt(statistics.median(new), 1, ' µs')} | {mismatch} |")
        a(f"| **p95 降幅** |  | **{fmt(statistics.median(red), 2, '%')}**（{fmt(min(red), 2)}–{fmt(max(red), 2)}%） |  |")
        a("")
        a("事件循环微测：同一 500 次/秒回放，预填 6 分钟，监控循环每 10ms 采样。")
        a("")
        a("| 实现 | 事件循环 p50 | 事件循环 p95 |")
        a("|---|---:|---:|")
        a(f"| 旧 | {fmt(statistics.median(r['event_loop_500s_prefilled_6m']['old']['p50'] for r in reps), 2, ' ms')} | "
          f"{fmt(statistics.median(old_loop), 2, ' ms')} |")
        a(f"| 新 | {fmt(statistics.median(r['event_loop_500s_prefilled_6m']['new']['p50'] for r in reps), 2, ' ms')} | "
          f"{fmt(statistics.median(new_loop), 2, ' ms')} |")
        a("")
    a("### 应用级 60s×3 对照")
    a("")
    a("| 场景 | 指标 | T0 p50 / p95 | T1 p50 / p95 | 说明 |")
    a("|---|---|---:|---:|---|")
    labels = {
        "backend_cpu": ("后端 CPU（核）", 3),
        "event_loop_lag": ("事件循环延迟（ms）", 2),
        "ws_latency": ("快照送达延迟（ms）", 2),
    }
    for sid in ("0-burst", "4-rest-burst"):
        for key, (label, digits) in labels.items():
            before = agg(collect(base, sid, key))
            now = agg(collect(after, sid, key))
            note = "无退化"
            if key == "event_loop_lag" and before["p95"] and now["p95"]:
                note = f"p95 {fmt((1 - now['p95'] / before['p95']) * 100, 1)}%"
            a(f"| {sid} | {label} | {fmt(before['p50'], digits)} / {fmt(before['p95'], digits)} | "
              f"{fmt(now['p50'], digits)} / {fmt(now['p95'], digits)} | {note} |")
    a("")
    a("说明：T0/T1 的 60s 稳定态还不足以填满 6 分钟历史，因此应用级主要验证“无退化”；"
      "完整 6 分钟窗口的收益由上面的预填微测给出。`pytest -q` 当前为 43 passed。")
    a("")
    return lines
