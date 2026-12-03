"""T0 基线测量：隔离配置 / 模拟上游 / 后端 + Chromium。

用法：
    .venv/bin/python -m scripts.bench.t0 --seconds 60 --rounds 3
    .venv/bin/python -m scripts.bench.t0 --seconds 5 --rounds 1 --only 4-rest-normal

结果写入 build/t0/t0-results.json。日志与临时文件在 /tmp/opencode 下。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / ".venv" / "bin" / "python"
OUT_DIR = ROOT / "build" / "t0"
LOG_DIR = OUT_DIR / "logs"
CHROME = os.environ.get("T0_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")

SCENARIOS = [
    {"id": "0-normal", "windows": 0, "profile": "normal", "fapi": "ok"},
    {"id": "0-burst", "windows": 0, "profile": "burst", "fapi": "ok"},
    {"id": "1-normal", "windows": 1, "profile": "normal", "fapi": "ok"},
    {"id": "1-burst", "windows": 1, "profile": "burst", "fapi": "ok"},
    {"id": "4-rest-normal", "windows": 4, "profile": "normal", "fapi": "ok"},
    {"id": "4-rest-burst", "windows": 4, "profile": "burst", "fapi": "ok"},
    {"id": "4-archive-normal", "windows": 4, "profile": "normal", "fapi": "451"},
    {"id": "4-archive-burst", "windows": 4, "profile": "burst", "fapi": "451"},
]

INJECT = r"""
(() => {
  window.__t0 = {
    navEpoch: Date.now(),
    startPerf: performance.now(),
    klines: [],
    fetchErrors: [],
    reactRoot: null,
    chartKeys: null,
  };
  const origFetch = window.fetch;
  window.fetch = async function(input, init) {
    const url = typeof input === "string" ? input : (input && input.url) || "";
    const started = performance.now();
    try {
      const r = await origFetch.apply(this, arguments);
      if (url.includes("/api/klines")) {
        const entry = {
          url, start: started, end: performance.now(), epoch: Date.now(),
          status: r.status, source: r.headers.get("X-Tboard-Kline-Source"),
          cache: r.headers.get("X-Tboard-Kline-Cache"), bars: null, lastBar: null,
        };
        const clone = r.clone();
        try {
          const data = await clone.json();
          entry.bars = Array.isArray(data) ? data.length : null;
          entry.lastBar = Array.isArray(data) && data.length ? data[data.length - 1] : null;
        } catch (e) {}
        window.__t0.klines.push(entry);
      }
      return r;
    } catch (e) {
      if (url.includes("/api/klines")) window.__t0.fetchErrors.push(String(e));
      throw e;
    }
  };

  // 在 React 加载前安装最小 DevTools hook，用它拿到 fiber root，
  // 仅用于把四图临时改成 0/1/4 个 ChartPanel。
  const hook = window.__REACT_DEVTOOLS_GLOBAL_HOOK__ || {};
  hook.supportsFiber = true;
  hook.renderers = hook.renderers || new Map();
  hook.inject = function(renderer) {
    const id = hook.renderers.size + 1;
    hook.renderers.set(id, renderer);
    return id;
  };
  hook.onCommitFiberRoot = function(id, root) { window.__t0.reactRoot = root; };
  hook.onPostCommitFiberRoot = function() {};
  hook.onCommitFiberUnmount = function() {};
  hook.checkDCE = function() {};
  try { Object.defineProperty(window, "__REACT_DEVTOOLS_GLOBAL_HOOK__", { value: hook, configurable: true }); } catch (e) {}

  function findHook(fiber) {
    if (!fiber) return null;
    let h = fiber.memoizedState;
    while (h) {
      const v = h.memoizedState;
      if (Array.isArray(v) && v.length === 4 && v.every(x => typeof x === "string")) {
        if (v.some(x => x.indexOf("PERP") >= 0) || v.some(x => x === "")) {
          if (h.queue && typeof h.queue.dispatch === "function") return h;
        }
      }
      h = h.next;
    }
    let c = fiber.child;
    while (c) {
      const found = findHook(c);
      if (found) return found;
      c = c.sibling;
    }
    return null;
  }
  window.__t0SetChartKeys = function(keys) {
    const root = window.__t0.reactRoot;
    if (!root) return "no-root";
    const hook = findHook(root.current);
    if (!hook) return "no-hook";
    window.__t0TargetKeys = keys;
    if (!hook.__t0Patched && hook.queue && typeof hook.queue.dispatch === "function") {
      // App 的 meta effect 会在初始自选不存在时把无效 chartKey 回退成默认四图。
      // 基准夹具需要固定 1 图，所以把所有 chartKeys 的 dispatch 都收敛到目标值。
      const original = hook.queue.dispatch;
      hook.queue.dispatch = function(value) {
        return original.call(this, window.__t0TargetKeys || value);
      };
      hook.__t0Patched = true;
    }
    const current = hook.memoizedState;
    if (JSON.stringify(current) === JSON.stringify(keys)) return "same";
    hook.queue.dispatch(keys);
    window.__t0.chartKeys = keys;
    return "set";
  };

  window.__t0EnforceKeys = function(keys, durationMs) {
    window.__t0EnforceKeys.keys = keys;
    const until = Date.now() + (durationMs || 60000);
    if (window.__t0EnforceTimer) clearInterval(window.__t0EnforceTimer);
    window.__t0EnforceTimer = setInterval(() => {
      if (Date.now() > until) {
        clearInterval(window.__t0EnforceTimer);
        window.__t0EnforceTimer = null;
        return;
      }
      window.__t0SetChartKeys(keys);
    }, 50);
    return "armed";
  };

  window.__t0PaintStats = function() {
    const slots = Array.from(document.querySelectorAll(".chart-slot"));
    return slots.map(slot => {
      const canvases = Array.from(slot.querySelectorAll("canvas"));
      let hits = 0, area = 0;
      for (const c of canvases) {
        try {
          const ctx = c.getContext("2d");
          const w = c.width, h = c.height;
          if (!w || !h) continue;
          area += w * h;
          const d = ctx.getImageData(0, 0, w, h).data;
          for (let i = 0; i < d.length; i += 52) {
            const r = d[i], g = d[i + 1], b = d[i + 2], a = d[i + 3];
            if (a < 100) continue;
            if ((r > 180 && r > g + 45 && r > b + 15) ||
                (g > 110 && g > r + 35 && g > b + 8)) hits++;
          }
        } catch (e) {}
      }
      return { hits, area };
    });
  };

  window.__t0ChartLabels = function() {
    return Array.from(document.querySelectorAll(".chart-slot")).map(slot => {
      const el = slot.querySelector(".chart-sym");
      return el ? el.textContent.trim() : "";
    });
  };
})();
"""


# ------------------------------------------------------------------ utilities
def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(p / 100.0 * len(ordered)) - 1))
    return ordered[idx]


def summary(values: list[float]) -> dict[str, Any]:
    clean = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if not clean:
        return {"count": 0, "p50": None, "p95": None, "min": None, "max": None, "mean": None}
    return {
        "count": len(clean),
        "p50": round(pct(clean, 50), 4),
        "p95": round(pct(clean, 95), 4),
        "min": round(min(clean), 4),
        "max": round(max(clean), 4),
        "mean": round(sum(clean) / len(clean), 4),
    }


def _proc_cpu_ticks(pid: int) -> int | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
        rest = raw[raw.rfind(")") + 2:].split()
        return int(rest[11]) + int(rest[12])
    except Exception:
        return None


def _proc_rss_kb(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except Exception:
        pass
    return 0


def _proc_pss_kb(pid: int) -> int:
    """PSS 能避免把共享库/共享内存重复计入多个 Chrome 进程。"""
    try:
        for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
            if line.startswith("Pss:"):
                return int(line.split()[1])
    except Exception:
        pass
    return 0


def _proc_table() -> dict[int, tuple[int, int, str]]:
    table: dict[int, tuple[int, int, str]] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            raw = (entry / "stat").read_text()
            rest = raw[raw.rfind(")") + 2:].split()
            ppid = int(rest[1])
            ticks = int(rest[11]) + int(rest[12])
            cmd = (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace")[:600]
            table[pid] = (ppid, ticks, cmd)
        except Exception:
            continue
    return table


def _tree(root: int, table: dict[int, tuple[int, int, str]]) -> list[tuple[int, int, str]]:
    children: dict[int, list[int]] = defaultdict(list)
    for pid, (ppid, _ticks, _cmd) in table.items():
        children[ppid].append(pid)
    out = []
    stack = [root]
    while stack:
        pid = stack.pop()
        item = table.get(pid)
        if item is None:
            continue
        out.append((pid, item[1], item[2]))
        stack.extend(children.get(pid, []))
    return out


def _cpu_seconds(proc: subprocess.Popen | None) -> float | None:
    if proc is None or proc.poll() is not None:
        return None
    table = _proc_table()
    rows = _tree(proc.pid, table)
    total = sum(r[1] for r in rows)
    return total / os.sysconf("SC_CLK_TCK")


def _proc_snapshot(proc: subprocess.Popen | None) -> dict[str, Any]:
    if proc is None or proc.poll() is not None:
        return {"cpu_ticks": 0, "rss_kb": 0, "pss_kb": 0, "renderer_cpu_ticks": 0,
                "renderer_rss_kb": 0, "renderer_pss_kb": 0, "processes": 0}
    table = _proc_table()
    rows = _tree(proc.pid, table)
    total_ticks = sum(r[1] for r in rows)
    total_rss = sum(_proc_rss_kb(r[0]) for r in rows)
    total_pss = sum(_proc_pss_kb(r[0]) for r in rows)
    renderer = [r for r in rows if "--type=renderer" in r[2]]
    return {
        "cpu_ticks": total_ticks,
        "rss_kb": total_rss,
        "pss_kb": total_pss,
        "renderer_cpu_ticks": sum(r[1] for r in renderer),
        "renderer_rss_kb": sum(_proc_rss_kb(r[0]) for r in renderer),
        "renderer_pss_kb": sum(_proc_pss_kb(r[0]) for r in renderer),
        "processes": len(rows),
    }


async def wait_http(url: str, timeout: float = 30.0) -> float:
    started = time.time()
    deadline = started + timeout
    last: Exception | None = None
    async with httpx.AsyncClient(timeout=2.0) as client:
        while time.time() < deadline:
            try:
                r = await client.get(url)
                if r.status_code < 500:
                    return time.time() - started
            except Exception as exc:  # noqa: BLE001
                last = exc
            await asyncio.sleep(0.05)
    raise RuntimeError(f"等待 {url} 超时: {last}")


async def post_json(url: str, payload: dict | None = None, timeout: float = 10.0) -> dict:
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(url, json=payload or {})
        r.raise_for_status()
        return r.json()


async def get_json(url: str, timeout: float = 10.0) -> dict:
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.get(url)
        r.raise_for_status()
        return r.json()


def terminate(proc: subprocess.Popen | None, name: str) -> None:
    if proc is None or proc.poll() is not None:
        return
    # Chrome 会派生 renderer/gpu/utility 子进程；按进程组回收，避免多轮之间
    # 残留实例污染后续 CPU/RSS 采样。
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        proc.wait(timeout=5)
    except Exception:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    print(f"[t0] 已停止 {name} pid={proc.pid}", flush=True)


# ------------------------------------------------------------------ CDP
class CDP:
    def __init__(self, ws_url: str) -> None:
        self.ws_url = ws_url
        self.ws: Any = None
        self.reader: asyncio.Task | None = None
        self.pending: dict[int, asyncio.Future] = {}
        self.next_id = 1
        self.events: list[dict] = []

    async def start(self) -> None:
        self.ws = await websockets.connect(self.ws_url, max_size=2 ** 24)
        self.reader = asyncio.create_task(self._read(), name="cdp-reader")

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                if "id" in msg:
                    fut = self.pending.pop(int(msg["id"]), None)
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                else:
                    self.events.append(msg)
                    if len(self.events) > 2000:
                        del self.events[:1000]
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def call(self, method: str, params: dict | None = None, timeout: float = 30.0) -> dict:
        call_id = self.next_id
        self.next_id += 1
        fut = asyncio.get_running_loop().create_future()
        self.pending[call_id] = fut
        await self.ws.send(json.dumps({"id": call_id, "method": method, "params": params or {}}))
        result = await asyncio.wait_for(fut, timeout=timeout)
        if "error" in result:
            raise RuntimeError(f"CDP {method}: {result['error']}")
        return result.get("result", {})

    async def evaluate(self, expression: str, timeout: float = 10.0) -> Any:
        result = await self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
        }, timeout=timeout)
        return result.get("result", {}).get("value")

    async def close(self) -> None:
        if self.reader is not None:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
        if self.ws is not None:
            await self.ws.close()


class Browser:
    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path
        self.proc: subprocess.Popen | None = None
        self.cdp: CDP | None = None
        self.port = free_port()

    async def start(self) -> None:
        if not CHROME:
            raise RuntimeError("找不到 google-chrome/chromium，可用 T0_CHROME 指定")
        profile = Path(tempfile.mkdtemp(prefix="chrome-", dir="/tmp/opencode"))
        log = open(self.log_path, "wb")
        args = [
            CHROME,
            "--headless=new",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--force-device-scale-factor=1",
            "--window-size=1680,1050",
            f"--remote-debugging-port={self.port}",
            f"--user-data-dir={profile}",
            "about:blank",
        ]
        self.proc = subprocess.Popen(args, stdout=log, stderr=log, start_new_session=True)
        deadline = time.time() + 20
        target = None
        async with httpx.AsyncClient(timeout=1.0) as client:
            while time.time() < deadline:
                try:
                    r = await client.get(f"http://127.0.0.1:{self.port}/json/list")
                    rows = r.json()
                    target = next((x for x in rows if x.get("type") == "page"), None)
                    if target:
                        break
                except Exception:
                    pass
                await asyncio.sleep(0.05)
        if not target:
            raise RuntimeError("Chrome DevTools 未就绪")
        self.cdp = CDP(target["webSocketDebuggerUrl"])
        await self.cdp.start()
        await self.cdp.call("Page.enable")
        await self.cdp.call("Runtime.enable")

    async def prepare(self, url: str, chart_keys: list[str] | None = None) -> None:
        assert self.cdp is not None
        await self.cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": INJECT})
        if chart_keys is not None:
            seed = (
                "try {"
                "const raw = JSON.parse(localStorage.getItem('tboard_ui_v1') || '{}');"
                f"raw.chartKeys = {json.dumps(chart_keys)};"
                "localStorage.setItem('tboard_ui_v1', JSON.stringify(raw));"
                "} catch (e) {}"
            )
            await self.cdp.call("Page.addScriptToEvaluateOnNewDocument", {"source": seed})
        await self.cdp.call("Page.navigate", {"url": url})

    async def set_chart_keys(self, keys: list[str]) -> str:
        assert self.cdp is not None
        return str(await self.cdp.evaluate(
            f"window.__t0SetChartKeys && window.__t0SetChartKeys({json.dumps(keys)})"
        ))

    async def enforce_keys(self, keys: list[str]) -> str:
        assert self.cdp is not None
        return str(await self.cdp.evaluate(
            f"window.__t0EnforceKeys && window.__t0EnforceKeys({json.dumps(keys)}, 60000)"
        ))

    async def wait_new_document(self, old_nav_epoch: int | None, timeout: float = 15.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                nav = await self.nav_epoch()
                if nav is not None and nav != old_nav_epoch:
                    return True
            except Exception:
                pass
            await asyncio.sleep(0.02)
        return False

    async def reload(self) -> None:
        assert self.cdp is not None
        old_nav = await self.nav_epoch()
        await self.cdp.call("Page.reload", {"ignoreCache": False})
        await self.wait_new_document(old_nav)

    async def paint_stats(self) -> list[dict]:
        assert self.cdp is not None
        value = await self.cdp.evaluate("window.__t0PaintStats ? window.__t0PaintStats() : []")
        return value if isinstance(value, list) else []

    async def labels(self) -> list[str]:
        assert self.cdp is not None
        value = await self.cdp.evaluate("window.__t0ChartLabels ? window.__t0ChartLabels() : []")
        return value if isinstance(value, list) else []

    async def klines(self) -> list[dict]:
        assert self.cdp is not None
        value = await self.cdp.evaluate("window.__t0 ? window.__t0.klines : []")
        return value if isinstance(value, list) else []

    async def nav_epoch(self) -> int | None:
        assert self.cdp is not None
        value = await self.cdp.evaluate("window.__t0 ? window.__t0.navEpoch : null")
        return int(value) if value else None

    async def close(self) -> None:
        if self.cdp is not None:
            await self.cdp.close()
            self.cdp = None
        terminate(self.proc, "chrome")
        self.proc = None


# ------------------------------------------------------------------ WS client
class WsClient:
    def __init__(self, url: str) -> None:
        self.url = url
        self.task: asyncio.Task | None = None
        self.stop = asyncio.Event()
        self.messages: list[dict[str, Any]] = []
        self.first_snapshot_epoch: float | None = None
        self.first_ticks_epoch: float | None = None
        self.error: str | None = None

    async def start(self) -> None:
        self.task = asyncio.create_task(self._run(), name="t0-ws-client")

    async def _run(self) -> None:
        while not self.stop.is_set():
            try:
                async with websockets.connect(self.url, max_size=None, open_timeout=5) as ws:
                    while not self.stop.is_set():
                        raw = await ws.recv()
                        now = time.time()
                        try:
                            msg = json.loads(raw)
                        except Exception:
                            continue
                        kind = msg.get("type")
                        ticks = msg.get("ticks")
                        entry = {"epoch": now, "bytes": len(raw), "type": kind}
                        if kind == "snapshot":
                            server_ts = float(msg.get("server_ts") or 0) / 1000.0
                            entry["server_ts"] = server_ts
                            entry["latency_ms"] = (now - server_ts) * 1000.0 if server_ts else None
                            entry["tick_count"] = len(ticks or {})
                            if self.first_snapshot_epoch is None:
                                self.first_snapshot_epoch = now
                            if ticks and self.first_ticks_epoch is None:
                                self.first_ticks_epoch = now
                        self.messages.append(entry)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.error = f"{type(exc).__name__}: {exc}"
                if self.stop.is_set():
                    break
                await asyncio.sleep(0.5)

    async def stop_client(self) -> None:
        self.stop.set()
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None


# ------------------------------------------------------------------ one run
def prepare_workspace() -> Path:
    base = Path("/tmp/opencode") if Path("/tmp/opencode").exists() else Path(tempfile.gettempdir())
    tmp = Path(tempfile.mkdtemp(prefix="tboard-t0-", dir=str(base)))
    resource = tmp / "resource"
    shutil.copytree(ROOT / "config", resource / "config")
    (resource / "web").symlink_to(ROOT / "web", target_is_directory=True)
    for name in ("data", "cache", "news"):
        (tmp / name).mkdir(parents=True, exist_ok=True)
    return tmp


def backend_env(tmp: Path, mock_base: str, mock_ws: str) -> dict[str, str]:
    resource = tmp / "resource"
    env = dict(os.environ)
    for key in ("FINPULSE_1MS_KEY", "TBOARD_1MS_KEY", "ONE_MS_API_KEY",
                "FINPULSE_TELEGRAM_TOKEN", "TBOARD_TELEGRAM_TOKEN",
                "FINPULSE_TELEGRAM_CHAT_ID", "TBOARD_TELEGRAM_CHAT_ID",
                "TBOARD_TELEGRAM_CHAT"):
        env.pop(key, None)
    env.update({
        "PYTHONPATH": str(ROOT),
        "PYTHONUNBUFFERED": "1",
        "FINPULSE_RESOURCE_DIR": str(resource),
        "FINPULSE_DATA_DIR": str(tmp / "data"),
        "FINPULSE_CACHE_DIR": str(tmp / "cache"),
        "FINPULSE_NEWS_DIR": str(tmp / "news"),
        "FINPULSE_NEWS_DB": str(tmp / "news" / "tboard_news.db"),
        "FINPULSE_NEWS_ARCHIVE": str(tmp / "news" / "archive"),
        "FINPULSE_NEWS_POLL_SEC": "3600",
        "FINPULSE_ALERTS_PATH": str(tmp / "data" / "alerts.json"),
        "FINPULSE_WATCHLIST_PATH": str(tmp / "data" / "watchlist.json"),
        "T0_MOCK_BASE": mock_base,
        "T0_MOCK_WS": mock_ws,
        "T0_SKIP_CHROME": "0",
    })
    return env


def _mock_requests_label(requests: dict[str, int]) -> dict[str, int]:
    out = {}
    for key, value in requests.items():
        if key.startswith("ws:"):
            continue
        out[key] = int(value)
    return out


async def wait_paint(browser: Browser, target: int, timeout: float = 30.0,
                     settle: float = 0.0) -> dict[str, Any]:
    started = time.time()
    slot_times: dict[int, float] = {}
    last_stats: list[dict] = []
    while time.time() - started < timeout:
        try:
            stats = await browser.paint_stats()
            last_stats = stats
            for idx, row in enumerate(stats[:target]):
                if idx not in slot_times and int(row.get("hits") or 0) > 15:
                    slot_times[idx] = time.time()
            if len(slot_times) >= target:
                if settle:
                    await asyncio.sleep(settle)
                break
        except Exception:
            pass
        await asyncio.sleep(0.05)
    nav_epoch_ms = await browser.nav_epoch()
    values = list(slot_times.values())
    return {
        "target": target,
        "painted_slots": sorted(slot_times),
        "slot_epochs": {str(k): round(v * 1000, 2) for k, v in sorted(slot_times.items())},
        "first_epoch": min(values) if values else None,
        "all_epoch": max(values) if len(values) >= target else None,
        "nav_epoch": nav_epoch_ms,
        "stats": last_stats,
        "timed_out": len(values) < target,
    }


def _verify_chart_feeds(cold: dict[str, Any], cold_mock: dict[str, Any],
                        symbols: list[str], tolerance: float = 0.005) -> dict[str, Any]:
    """确认四图连到 mock 的 kline 流，且末根价格与 mock 当前价一致。"""
    seen = set(cold_mock.get("streams_seen") or [])
    expected = {f"{symbol.lower()}@kline_15m" for symbol in symbols}
    missing_streams = sorted(expected - seen)
    last_prices = cold_mock.get("kline_last") or {}
    bars_by_symbol: dict[str, float] = {}
    for entry in cold.get("klines") or []:
        last_bar = entry.get("lastBar")
        match = re.search(r"[?&]symbol=([^&]+)", str(entry.get("url") or ""))
        if not match or not isinstance(last_bar, list) or len(last_bar) < 5:
            continue
        try:
            bars_by_symbol[match.group(1)] = float(last_bar[4])
        except (TypeError, ValueError):
            continue
    price_checks = {}
    for symbol in symbols:
        want = last_prices.get(symbol)
        got = bars_by_symbol.get(symbol)
        ok = bool(want and got and abs(got / want - 1.0) <= tolerance)
        price_checks[symbol] = {"mock": want, "chart": got, "ok": ok}
    return {
        "expected_streams": sorted(expected),
        "seen_streams": sorted(s for s in seen if "@kline" in s),
        "missing_streams": missing_streams,
        "prices": price_checks,
        "ok": not missing_streams and all(v["ok"] for v in price_checks.values()),
    }


async def run_once(scenario: dict, run_index: int, seconds: int, warm: bool) -> dict[str, Any]:
    sid = scenario["id"]
    tmp = prepare_workspace()
    log_prefix = f"{sid}-r{run_index}"
    mock_log = open(LOG_DIR / f"{log_prefix}-mock.log", "wb")
    backend_log_path = LOG_DIR / f"{log_prefix}-backend.log"
    backend_log = open(backend_log_path, "wb")
    mock_proc = backend_proc = None
    browser = None
    ws_client = None
    result: dict[str, Any] = {
        "scenario": sid, "run": run_index, "seconds": seconds,
        "workspace": str(tmp), "errors": [],
    }
    try:
        mock_port = free_port()
        backend_port = free_port()
        mock_base = f"http://127.0.0.1:{mock_port}"
        mock_ws = f"ws://127.0.0.1:{mock_port}"
        mock_proc = subprocess.Popen(
            [str(PYTHON), "-m", "scripts.bench.t0_mock", "--port", str(mock_port)],
            cwd=str(ROOT), stdout=mock_log, stderr=mock_log,
            start_new_session=True,
        )
        await wait_http(mock_base + "/__health")
        await post_json(mock_base + "/__control", {
            "profile": scenario["profile"],
            "fapi_klines": scenario["fapi"],
            "reset": True,
        })

        env = backend_env(tmp, mock_base, mock_ws)
        started_epoch = time.time()
        backend_proc = subprocess.Popen(
            [str(PYTHON), "-m", "scripts.bench.t0_backend", "--port", str(backend_port)],
            cwd=str(ROOT), env=env, stdout=backend_log, stderr=backend_log,
            start_new_session=True,
        )
        backend_base = f"http://127.0.0.1:{backend_port}"
        await wait_http(backend_base + "/healthz", timeout=30)
        health_ms = (time.time() - started_epoch) * 1000
        await post_json(backend_base + "/__bench/start")
        await post_json(backend_base + "/__bench/reset")

        ws_client = WsClient(f"ws://127.0.0.1:{backend_port}/ws")
        await ws_client.start()

        result["startup"] = {
            "health_ms": round(health_ms, 2),
            "backend_pid": backend_proc.pid,
            "mock_pid": mock_proc.pid,
            "mock_base": mock_base,
        }

        target = int(scenario["windows"])
        chart_keys = ["BTCUSDT.PERP", "ETHUSDT.PERP", "NVDAUSDT.PERP", "XAUUSDT.PERP"]
        if target == 0:
            chart_keys = ["", "", "", ""]
        elif target == 1:
            chart_keys = ["BTCUSDT.PERP", "", "", ""]

        if target > 0:
            browser = Browser(LOG_DIR / f"{log_prefix}-chrome.log")
            await browser.start()
            await browser.prepare(
                f"{backend_base}/?t0={sid}-{run_index}",
                chart_keys if target < 4 else None,
            )
            # 等 React 挂载后把 ChartPanel 数量固定下来；4 图保持默认。
            if target < 4:
                for _ in range(300):
                    try:
                        state = await browser.enforce_keys(chart_keys)
                        if state == "armed":
                            break
                    except Exception:
                        pass
                    await asyncio.sleep(0.02)

            cold = await wait_paint(browser, target, timeout=40)
            cold["labels"] = await browser.labels()
            cold["klines"] = await browser.klines()
            cold["from_process_ms"] = (
                round(cold["first_epoch"] * 1000 - started_epoch * 1000, 2)
                if cold.get("first_epoch") else None
            )
            cold["all_from_process_ms"] = (
                round(cold["all_epoch"] * 1000 - started_epoch * 1000, 2)
                if cold.get("all_epoch") else None
            )
            result["cold"] = cold
            result["cold_mock"] = await get_json(mock_base + "/__stats")
            if target == 4 and scenario["fapi"] == "451":
                verify = _verify_chart_feeds(
                    cold, result["cold_mock"], [key.removesuffix(".PERP") for key in chart_keys],
                    tolerance=0.02 if scenario["profile"] == "burst" else 0.005,
                )
                result["chart_verify"] = verify
                if not verify["ok"]:
                    result["errors"].append(f"chart feed verification failed: {verify}")
            if cold.get("timed_out"):
                result["errors"].append(f"cold paint timeout: {cold.get('stats')}")
        else:
            result["cold"] = {"target": 0, "first_epoch": None, "all_epoch": None}
            result["cold_mock"] = await get_json(mock_base + "/__stats")

        if warm and target > 0:
            await post_json(backend_base + "/__bench/reset")
            before_warm = await get_json(mock_base + "/__stats")
            await browser.reload()
            if target < 4:
                for _ in range(300):
                    try:
                        state = await browser.enforce_keys(chart_keys)
                        if state == "armed":
                            break
                    except Exception:
                        pass
                    await asyncio.sleep(0.02)
            warm_paint = await wait_paint(browser, target, timeout=40)
            warm_paint["labels"] = await browser.labels()
            warm_paint["klines"] = await browser.klines()
            warm_paint["from_nav_ms"] = (
                round((warm_paint["first_epoch"] or 0) * 1000 - (warm_paint.get("nav_epoch") or 0), 2)
                if warm_paint.get("first_epoch") else None
            )
            result["warm"] = warm_paint
            after_warm = await get_json(mock_base + "/__stats")
            b_req = _mock_requests_label(before_warm.get("requests") or {})
            a_req = _mock_requests_label(after_warm.get("requests") or {})
            result["warm_mock_delta"] = {k: a_req.get(k, 0) - b_req.get(k, 0)
                                         for k in sorted(set(a_req) | set(b_req))}

        # 稳定态：以 1Hz 采集后端/浏览器 CPU、RSS，并持续收集 WS 快照延迟。
        await post_json(backend_base + "/__bench/reset")
        await post_json(mock_base + "/__control", {"reset": True})
        stable_start_epoch = time.time()
        stable_mono = time.monotonic()
        backend_prev = _proc_snapshot(backend_proc)
        browser_prev = _proc_snapshot(browser.proc if browser else None)
        samples = {
            "backend_cpu": [], "backend_rss": [], "backend_pss": [],
            "browser_cpu": [], "browser_rss": [], "browser_pss": [],
            "renderer_cpu": [], "renderer_rss": [], "renderer_pss": [], "processes": [],
        }
        for i in range(seconds):
            await asyncio.sleep(1.0)
            now_mono = time.monotonic()
            dt = max(now_mono - stable_mono, 1e-6)
            backend_cur = _proc_snapshot(backend_proc)
            browser_cur = _proc_snapshot(browser.proc if browser else None)
            b_delta = max(0, backend_cur["cpu_ticks"] - backend_prev["cpu_ticks"])
            r_delta = max(0, browser_cur["cpu_ticks"] - browser_prev["cpu_ticks"])
            rr_delta = max(0, browser_cur["renderer_cpu_ticks"] - browser_prev["renderer_cpu_ticks"])
            samples["backend_cpu"].append(b_delta / os.sysconf("SC_CLK_TCK") / dt)
            samples["browser_cpu"].append(r_delta / os.sysconf("SC_CLK_TCK") / dt)
            samples["renderer_cpu"].append(rr_delta / os.sysconf("SC_CLK_TCK") / dt)
            samples["backend_rss"].append(backend_cur["rss_kb"] / 1024.0)
            samples["backend_pss"].append(backend_cur["pss_kb"] / 1024.0)
            samples["browser_rss"].append(browser_cur["rss_kb"] / 1024.0)
            samples["browser_pss"].append(browser_cur["pss_kb"] / 1024.0)
            samples["renderer_rss"].append(browser_cur["renderer_rss_kb"] / 1024.0)
            samples["renderer_pss"].append(browser_cur["renderer_pss_kb"] / 1024.0)
            samples["processes"].append(browser_cur["processes"])
            backend_prev = backend_cur
            browser_prev = browser_cur
            stable_mono = now_mono
        stable_end_epoch = time.time()
        stable_mock = await get_json(mock_base + "/__stats")
        bench = await get_json(backend_base + "/__bench")
        # K 线分段延迟：交易所→本地、本地→广播、浏览器→Zustand、Zustand→渲染。
        try:
            stages = await browser.evaluate(
                "window.__FINPULSE_KLINE_STAGES__ || {}")
        except Exception:  # noqa: BLE001
            stages = {}
        result["kline_stages"] = {
            name: summary([float(x) for x in values])
            for name, values in (stages or {}).items()
            if isinstance(values, list)
        }

        stable_msgs = [m for m in ws_client.messages
                       if stable_start_epoch <= m["epoch"] <= stable_end_epoch]
        latencies = [m["latency_ms"] for m in stable_msgs
                     if m.get("type") == "snapshot" and m.get("latency_ms") is not None]
        bytes_per_s = sum(m["bytes"] for m in stable_msgs) / max(stable_end_epoch - stable_start_epoch, 1e-6)
        tick_counts = [m.get("tick_count") or 0 for m in stable_msgs if m.get("type") == "snapshot"]
        upstream_events = stable_mock.get("ws_messages", 0)
        upstream_bytes = stable_mock.get("ws_bytes", 0)
        samples["event_loop_lag"] = [float(x) for x in (bench.get("samples") or [])]
        samples["ws_latency"] = [float(x) for x in latencies]
        result["stable"] = {
            "duration_s": round(stable_end_epoch - stable_start_epoch, 3),
            "samples": {k: [round(x, 4) for x in v] for k, v in samples.items()},
            "summary": {
                "backend_cpu_cores": summary(samples["backend_cpu"]),
                "browser_cpu_cores": summary(samples["browser_cpu"]),
                "renderer_cpu_cores": summary(samples["renderer_cpu"]),
                "backend_rss_mb": summary(samples["backend_rss"]),
                "backend_pss_mb": summary(samples["backend_pss"]),
                "browser_rss_mb": summary(samples["browser_rss"]),
                "browser_pss_mb": summary(samples["browser_pss"]),
                "renderer_rss_mb": summary(samples["renderer_rss"]),
                "renderer_pss_mb": summary(samples["renderer_pss"]),
                "event_loop_lag_ms": summary(bench.get("samples") or []),
                "ws_snapshot_latency_ms": summary(latencies),
                "ws_bytes_per_s": round(bytes_per_s, 2),
                "ws_snapshot_count": len(tick_counts),
                "ws_ticks_per_snapshot_p50": pct(tick_counts, 50),
                "upstream_events_per_s": round(upstream_events / max(stable_end_epoch - stable_start_epoch, 1e-6), 2),
                "upstream_bytes_per_s": round(upstream_bytes / max(stable_end_epoch - stable_start_epoch, 1e-6), 2),
                "mock_ws_active": stable_mock.get("ws_active"),
                "event_loop_sample_count": bench.get("count"),
            },
        }
        result["stable_mock_requests"] = _mock_requests_label(stable_mock.get("requests") or {})
        result["stable_start_epoch"] = stable_start_epoch
        result["stable_end_epoch"] = stable_end_epoch
        result["ws_error"] = ws_client.error
        result["first_snapshot_ms"] = (
            round((ws_client.first_snapshot_epoch - started_epoch) * 1000, 2)
            if ws_client.first_snapshot_epoch else None
        )
        result["first_ticks_snapshot_ms"] = (
            round((ws_client.first_ticks_epoch - started_epoch) * 1000, 2)
            if ws_client.first_ticks_epoch else None
        )
        return result
    except Exception as exc:
        result["errors"].append(f"{type(exc).__name__}: {exc}")
        result["traceback"] = __import__("traceback").format_exc()
        return result
    finally:
        if ws_client is not None:
            await ws_client.stop_client()
        if browser is not None:
            await browser.close()
        terminate(backend_proc, "backend")
        terminate(mock_proc, "mock")
        backend_log.close()
        mock_log.close()


def environment() -> dict[str, Any]:
    cpu = ""
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except Exception:
        pass
    mem_kb = 0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                mem_kb = int(line.split()[1])
                break
    except Exception:
        pass
    versions: dict[str, str] = {}
    for name, cmd in (
        ("python", [str(PYTHON), "--version"]),
        ("node", ["node", "--version"]),
        ("pnpm", ["pnpm", "--version"]),
        ("chrome", [CHROME, "--version"] if CHROME else None),
    ):
        if not cmd:
            continue
        try:
            versions[name] = subprocess.check_output(cmd, text=True, stderr=subprocess.STDOUT).strip()
        except Exception as exc:  # noqa: BLE001
            versions[name] = f"unknown ({exc})"
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "host": socket.gethostname(),
        "platform": os.uname().release,
        "cpu": cpu,
        "cpu_count": os.cpu_count(),
        "memory_gb": round(mem_kb / 1024 / 1024, 2) if mem_kb else None,
        "versions": versions,
        "git_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=str(ROOT), text=True).strip(),
    }


async def main_async(args: argparse.Namespace) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.out) if args.out else (OUT_DIR / "t0-results.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    selected = [s for s in SCENARIOS if not args.only or s["id"] in set(args.only)]
    if not selected:
        raise SystemExit(f"没有匹配的 scenario: {args.only}")
    existing = None
    if args.merge and out_path.exists():
        existing = json.loads(out_path.read_text(encoding="utf-8"))
    if existing:
        all_scenarios = existing.get("config", {}).get("scenarios") or SCENARIOS
        selected_ids = {s["id"] for s in selected}
        results = existing
        results["environment"] = environment()
        results["config"].update({
            "seconds": args.seconds,
            "rounds": args.rounds,
            "scenarios": all_scenarios,
            "warm": not args.no_warm,
            "merged": True,
        })
        results["runs"] = [r for r in results.get("runs", [])
                           if r.get("scenario") not in selected_ids]
    else:
        results = {
            "environment": environment(),
            "config": {
                "seconds": args.seconds,
                "rounds": args.rounds,
                "scenarios": selected,
                "warm": not args.no_warm,
            },
            "runs": [],
        }
    total = len(selected) * args.rounds
    index = 0
    for scenario in selected:
        for run in range(1, args.rounds + 1):
            index += 1
            print(f"[t0] {index}/{total} {scenario['id']} run={run} ...", flush=True)
            item = await run_once(scenario, run, args.seconds, not args.no_warm)
            results["runs"].append(item)
            out_path.write_text(
                json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
            print(
                f"[t0]   cold={item.get('cold', {}).get('all_from_process_ms')}ms "
                f"stable={item.get('stable', {}).get('summary', {})}",
                flush=True,
            )
    print(f"[t0] 完成：{out_path}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--only", nargs="*", default=None)
    parser.add_argument("--no-warm", action="store_true")
    parser.add_argument("--merge", action="store_true",
                        help="保留其他场景已有结果，只替换 --only 指定的场景")
    parser.add_argument("--out", default=None,
                        help="结果 JSON 路径；默认 build/t0/t0-results.json")
    args = parser.parse_args()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
