"""A0 前端性能基线：React commit / 组件渲染 / DOM / 长任务 / 滚动 / 截图。

前置：后端运行在 127.0.0.1:8765，前端已 pnpm build。
用法：
    .venv/bin/python -m scripts.bench.a0_frontend --label baseline
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "build" / "a0"
CHROME = "google-chrome"

INJECT = r"""
(() => {
  window.__FINPULSE_PERF__ = true;
  window.__perfCommits = 0;
  window.__longTasks = [];
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        window.__longTasks.push({ start: entry.startTime, duration: entry.duration });
      }
    }).observe({ type: "longtask", buffered: true });
  } catch (e) {}
  const hook = window.__REACT_DEVTOOLS_GLOBAL_HOOK__ || {};
  hook.supportsFiber = true;
  hook.renderers = hook.renderers || new Map();
  hook.inject = function(renderer) {
    const id = hook.renderers.size + 1;
    hook.renderers.set(id, renderer);
    return id;
  };
  hook.onCommitFiberRoot = function() { window.__perfCommits += 1; };
  hook.onPostCommitFiberRoot = function() {};
  hook.onCommitFiberUnmount = function() {};
  hook.checkDCE = function() {};
  try {
    Object.defineProperty(window, "__REACT_DEVTOOLS_GLOBAL_HOOK__", { value: hook, configurable: true });
  } catch (e) {}
})();
"""


class CDP:
    def __init__(self, url: str) -> None:
        self.url = url
        self.ws = None
        self.seq = 0

    async def start(self) -> None:
        self.ws = await websockets.connect(self.url, max_size=2**26)

    async def call(self, method: str, params: dict | None = None) -> dict:
        self.seq += 1
        call_id = self.seq
        await self.ws.send(json.dumps({"id": call_id, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == call_id:
                return msg.get("result", {})

    async def eval(self, expression: str):
        result = await self.call("Runtime.evaluate", {
            "expression": expression, "returnByValue": True, "awaitPromise": True,
        })
        value = result.get("result", {}).get("value")
        if result.get("exceptionDetails"):
            raise RuntimeError(result["exceptionDetails"].get("text") or "evaluate failed")
        return value

    async def close(self) -> None:
        if self.ws is not None:
            await self.ws.close()


async def wait_backend() -> None:
    async with httpx.AsyncClient(timeout=2) as client:
        for _ in range(60):
            try:
                response = await client.get("http://127.0.0.1:8765/healthz")
                if response.status_code == 200:
                    return
            except Exception:
                pass
            await asyncio.sleep(0.5)
    raise RuntimeError("backend 127.0.0.1:8765 未就绪")


async def chrome_page(port: int, width: int, height: int) -> tuple[subprocess.Popen, dict]:
    profile = tempfile.mkdtemp(prefix="finpulse-a0-", dir="/tmp/opencode")
    proc = subprocess.Popen([
        CHROME, "--headless=new", "--no-sandbox", "--disable-gpu",
        "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
        "--disable-backgrounding-occluded-windows",
        f"--window-size={width},{height}", f"--remote-debugging-port={port}",
        f"--user-data-dir={profile}", "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    page = None
    async with httpx.AsyncClient(timeout=1) as client:
        for _ in range(120):
            try:
                rows = (await client.get(f"http://127.0.0.1:{port}/json/list")).json()
                page = next((x for x in rows if x.get("type") == "page"), None)
                if page:
                    break
            except Exception:
                pass
            await asyncio.sleep(0.1)
    if page is None:
        proc.terminate()
        raise RuntimeError("Chrome DevTools 未就绪")
    return proc, page


async def metrics(cdp: CDP) -> dict[str, Any]:
    value = await cdp.eval(r"""
(() => JSON.stringify((() => {
  const perf = window.__finpulsePerf || { renders: {}, snapshots: 0, lastSnapshot: null };
  return {
    commits: window.__perfCommits || 0,
    renders: perf.renders || {},
    snapshots: perf.snapshots || 0,
    lastSnapshot: perf.lastSnapshot || null,
    dom_nodes: document.querySelectorAll("*").length,
    rows: document.querySelectorAll(".wl-row, .tf-row, .card").length,
    longTasks: window.__longTasks || [],
  };
})()))()
""")
    return json.loads(value)


async def measure_scroll(cdp: CDP, selector: str = ".watch-scroll") -> dict[str, Any]:
    return await cdp.eval(r"""
(async () => {
  const el = document.querySelector(%s);
  if (!el) return { error: "missing" };
  const start = performance.now();
  let frames = 0;
  while (performance.now() - start < 2000) {
    const max = Math.max(0, el.scrollHeight - el.clientHeight);
    el.scrollTop = max * ((performance.now() - start) / 2000);
    await new Promise(requestAnimationFrame);
    frames++;
  }
  return {
    frames,
    duration: performance.now() - start,
    scrollHeight: el.scrollHeight,
    clientHeight: el.clientHeight,
    fps: frames / ((performance.now() - start) / 1000),
  };
})()
""" % json.dumps(selector))


async def click_tab(cdp: CDP, label: str) -> float:
    return await cdp.eval(r"""
(async () => {
  const start = performance.now();
  const button = [...document.querySelectorAll(".watch-tabs button")].find(b => b.textContent.trim() === %s);
  if (!button) return -1;
  button.click();
  await new Promise(requestAnimationFrame);
  await new Promise(requestAnimationFrame);
  return performance.now() - start;
})()
""" % json.dumps(label))


async def screenshot(cdp: CDP, path: Path) -> None:
    result = await cdp.call("Page.captureScreenshot", {"format": "png"})
    path.write_bytes(base64.b64decode(result.get("data", "")))


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="baseline")
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--port", type=int, default=9401)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    await wait_backend()
    proc, page = await chrome_page(args.port, 1920, 1080)
    cdp = CDP(page["webSocketDebuggerUrl"])
    await cdp.start()
    result: dict[str, Any] = {"label": args.label, "started_at": time.time()}
    try:
        await cdp.call("Page.enable")
        await cdp.call("Runtime.enable")
        await cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": INJECT})
        await cdp.call("Emulation.setDeviceMetricsOverride", {
            "width": 1920, "height": 1080, "deviceScaleFactor": 1, "mobile": False,
        })
        await cdp.call("Page.navigate", {"url": "http://127.0.0.1:8765/"})
        await asyncio.sleep(8)

        m0 = await metrics(cdp)
        await asyncio.sleep(args.seconds)
        m1 = await metrics(cdp)
        result["steady"] = {
            "window_seconds": args.seconds,
            "commits": m1["commits"] - m0["commits"],
            "snapshots": m1["snapshots"] - m0["snapshots"],
            "renders": {
                key: m1["renders"].get(key, 0) - m0["renders"].get(key, 0)
                for key in sorted(set(m0["renders"]) | set(m1["renders"]))
            },
            "dom_nodes": m1["dom_nodes"],
            "last_snapshot": m1["lastSnapshot"],
            "long_tasks": m1["longTasks"],
        }

        result["tabs"] = {}
        for tab in ("收藏", "全部", "TradFi"):
            elapsed = await click_tab(cdp, tab)
            await asyncio.sleep(1.5)
            if tab == "全部":
                await cdp.eval("(() => { const b = [...document.querySelectorAll('.watch-tools button')].find(x => x.textContent.trim() === '展开'); if (b) b.click(); return !!b; })()")
                await asyncio.sleep(1)
            tab_metrics = await metrics(cdp)
            result["tabs"][tab] = {
                "switch_ms": elapsed,
                "dom_nodes": tab_metrics["dom_nodes"],
                "rows": tab_metrics["rows"],
                "scroll": await measure_scroll(cdp),
            }

        await click_tab(cdp, "收藏")
        await asyncio.sleep(1)
        await cdp.call("Emulation.setDeviceMetricsOverride", {
            "width": 1920, "height": 1080, "deviceScaleFactor": 1, "mobile": False,
        })
        await screenshot(cdp, OUT / f"{args.label}-1920x1080.png")
        await cdp.call("Emulation.setDeviceMetricsOverride", {
            "width": 2560, "height": 1600, "deviceScaleFactor": 1, "mobile": False,
        })
        await asyncio.sleep(0.8)
        await screenshot(cdp, OUT / f"{args.label}-2560x1600.png")
        result["bundle"] = {
            path.name: path.stat().st_size
            for path in sorted((ROOT / "web" / "dist" / "assets").glob("index-*.js"))
        }
        result["css"] = {
            path.name: path.stat().st_size
            for path in sorted((ROOT / "web" / "dist" / "assets").glob("index-*.css"))
        }
    finally:
        await cdp.close()
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    path = OUT / f"{args.label}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"\n已写入 {path}")


if __name__ == "__main__":
    asyncio.run(main())
