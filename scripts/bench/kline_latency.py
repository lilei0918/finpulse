"""浏览器端 K 线分段延迟采样（真实后端，不隔离行情）。

用法：
    .venv/bin/python -m scripts.bench.kline_latency --seconds 60 \
        --url http://127.0.0.1:8765/ --report build/t0/kline-latency.json

覆盖：
- exchange_to_local：币安事件时间 → 后端 WS 接收
- local_to_broadcast：后端接收 → 后端广播
- browser_to_zustand：后端广播 → 浏览器写入 Zustand
- zustand_to_render：Zustand 更新 → 下一帧渲染

不把任何一段单独描述为“完整行情延迟”。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
from datetime import datetime
from pathlib import Path

from scripts.bench.t0 import Browser, ROOT


def summary(values: list[float]) -> dict:
    if not values:
        return {"count": 0}
    ordered = sorted(float(x) for x in values)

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


async def run(args) -> dict:
    out = Path(args.report)
    out.parent.mkdir(parents=True, exist_ok=True)
    browser = Browser(Path("/tmp/opencode/kline-latency-chrome.log"))
    await browser.start()
    try:
        await browser.prepare(args.url, args.chart_keys)
        await asyncio.sleep(args.seconds)
        stages = await browser.cdp.evaluate(
            "window.__FINPULSE_KLINE_STAGES__ || {}") if browser.cdp else {}
        latency = await browser.cdp.evaluate(
            "window.__FINPULSE_KLINE_LATENCY__ || []") if browser.cdp else []
        labels = await browser.labels()
    finally:
        await browser.close()
    report = {
        "sampled_at": datetime.now().isoformat(timespec="seconds"),
        "url": args.url,
        "seconds": args.seconds,
        "chart_labels": labels,
        "stages_ms": {
            name: summary(values)
            for name, values in (stages or {}).items()
            if isinstance(values, list)
        },
        "recv_to_zustand_ms": summary(latency or []),
        "note": "四段分开展示；recv_to_zustand 也不等于完整交易所→渲染延迟。",
    }
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8765/")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--report", default=str(ROOT / "build" / "t0" / "kline-latency.json"))
    parser.add_argument("--chart-keys", nargs="*", default=[
        "BTCUSDT.PERP", "ETHUSDT.PERP", "SOLUSDT.PERP", "BNBUSDT.PERP",
    ])
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
