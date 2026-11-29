"""T2 启动验收：阻塞资讯初始化 5s 时，行情首快照必须先到。

场景：
- archive-block-5s：NewsStore.import_archive 在线程里阻塞 5s；
- news-http-5s：1ms/EQN 预加载 HTTP 阻塞 5s。

每个场景重复 3 次，结果写入 build/t2/t2-startup.json。
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path

import httpx

from .t0 import (
    LOG_DIR, OUT_DIR, PYTHON, ROOT, WsClient, backend_env, free_port, get_json,
    post_json, prepare_workspace, terminate, wait_http,
)

T2_OUT = ROOT / "build" / "t2"


async def poll_news(base: str, timeout: float = 20.0) -> dict:
    started = time.time()
    last = {}
    while time.time() - started < timeout:
        try:
            last = await get_json(base + "/__bench/news", timeout=2)
            if last.get("news_ready") and last.get("eqn_started_epoch"):
                return last
        except Exception:
            pass
        await asyncio.sleep(0.05)
    return last


async def run_case(case: dict, rep: int) -> dict:
    tmp = prepare_workspace()
    mock_log = open(T2_OUT / f"{case['id']}-r{rep}-mock.log", "wb")
    backend_log = open(T2_OUT / f"{case['id']}-r{rep}-backend.log", "wb")
    mock_proc = backend_proc = None
    ws = None
    result = {"case": case["id"], "rep": rep, "errors": []}
    try:
        mock_port = free_port()
        backend_port = free_port()
        base = f"http://127.0.0.1:{mock_port}"
        ws_base = f"ws://127.0.0.1:{mock_port}"
        mock_proc = subprocess.Popen(
            [str(PYTHON), "-m", "scripts.bench.t0_mock", "--port", str(mock_port)],
            cwd=str(ROOT), stdout=mock_log, stderr=mock_log, start_new_session=True,
        )
        await wait_http(base + "/__health")
        await post_json(base + "/__control", {
            "profile": "normal", "fapi_klines": "ok", "reset": True,
            "news_delay": case.get("news_delay", 0),
        })

        env = backend_env(tmp, base, ws_base)
        env["T0_NEWS_IMPORT_DELAY"] = str(case.get("import_delay", 0))
        started = time.time()
        backend_proc = subprocess.Popen(
            [str(PYTHON), "-m", "scripts.bench.t0_backend", "--port", str(backend_port)],
            cwd=str(ROOT), env=env, stdout=backend_log, stderr=backend_log,
            start_new_session=True,
        )
        app_base = f"http://127.0.0.1:{backend_port}"
        await wait_http(app_base + "/healthz", timeout=30)
        result["health_ms"] = round((time.time() - started) * 1000, 2)

        ws = WsClient(f"ws://127.0.0.1:{backend_port}/ws")
        await ws.start()
        snapshot_deadline = started + 10
        while time.time() < snapshot_deadline and ws.first_ticks_epoch is None:
            await asyncio.sleep(0.02)
        result["first_snapshot_ms"] = (
            round((ws.first_snapshot_epoch - started) * 1000, 2)
            if ws.first_snapshot_epoch else None
        )
        result["first_ticks_ms"] = (
            round((ws.first_ticks_epoch - started) * 1000, 2)
            if ws.first_ticks_epoch else None
        )
        result["before_release"] = (
            ws.first_ticks_epoch is not None
            and ws.first_ticks_epoch - started < max(case.get("import_delay", 0), case.get("news_delay", 0))
        )

        async with httpx.AsyncClient(timeout=5) as client:
            result["status_before_ready"] = (await client.get(app_base + "/api/news/status")).status_code
            result["query_before_ready"] = (await client.get(
                app_base + "/api/news", params={"symbol": "NVDAUSDT.PERP", "days": 30}
            )).status_code

        news = await poll_news(app_base, timeout=25)
        result["news"] = news
        result["news_ready_ms"] = (
            round((news["news_ready_epoch"] - started) * 1000, 2)
            if news.get("news_ready_epoch") else None
        )
        result["eqn_started_ms"] = (
            round((news["eqn_started_epoch"] - started) * 1000, 2)
            if news.get("eqn_started_epoch") else None
        )
        async with httpx.AsyncClient(timeout=5) as client:
            result["status_after_ready"] = (await client.get(app_base + "/api/news/status")).status_code
            result["query_after_ready"] = (await client.get(
                app_base + "/api/news", params={"symbol": "NVDAUSDT.PERP", "days": 30}
            )).status_code
        result["archive_import_delay_s"] = case.get("import_delay", 0)
        result["news_http_delay_s"] = case.get("news_delay", 0)
        result["ok"] = bool(
            result["before_release"]
            and result["first_ticks_ms"] is not None
            and result["news_ready_ms"] is not None
            and result["eqn_started_ms"] is not None
            and result["status_after_ready"] == 200
            and result["query_after_ready"] == 200
        )
        return result
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"{type(exc).__name__}: {exc}")
        result["traceback"] = __import__("traceback").format_exc()
        return result
    finally:
        if ws is not None:
            await ws.stop_client()
        terminate(backend_proc, "backend")
        terminate(mock_proc, "mock")
        backend_log.close()
        mock_log.close()


async def run_shutdown_case(import_delay: float = 2.0) -> dict:
    """归档导入进行中关闭后端，确认 SQLite 工作线程退出后再收尾。"""
    tmp = prepare_workspace()
    mock_log = open(T2_OUT / "mid-shutdown-mock.log", "wb")
    backend_log = open(T2_OUT / "mid-shutdown-backend.log", "wb")
    mock_proc = backend_proc = None
    result = {"case": "mid-shutdown-2s", "errors": []}
    try:
        mock_port = free_port()
        backend_port = free_port()
        base = f"http://127.0.0.1:{mock_port}"
        mock_proc = subprocess.Popen(
            [str(PYTHON), "-m", "scripts.bench.t0_mock", "--port", str(mock_port)],
            cwd=str(ROOT), stdout=mock_log, stderr=mock_log, start_new_session=True,
        )
        await wait_http(base + "/__health")
        env = backend_env(tmp, base, f"ws://127.0.0.1:{mock_port}")
        env["T0_NEWS_IMPORT_DELAY"] = str(import_delay)
        backend_proc = subprocess.Popen(
            [str(PYTHON), "-m", "scripts.bench.t0_backend", "--port", str(backend_port)],
            cwd=str(ROOT), env=env, stdout=backend_log, stderr=backend_log,
            start_new_session=True,
        )
        await wait_http(f"http://127.0.0.1:{backend_port}/healthz", timeout=30)
        await asyncio.sleep(0.5)  # 让归档导入线程进入阻塞
        t0 = time.time()
        terminate(backend_proc, "backend")
        result["shutdown_ms"] = round((time.time() - t0) * 1000, 2)
        result["returncode"] = backend_proc.returncode
        result["ok"] = backend_proc.returncode in (0, -15)
        return result
    except Exception as exc:  # noqa: BLE001
        result["errors"].append(f"{type(exc).__name__}: {exc}")
        return result
    finally:
        terminate(backend_proc, "backend")
        terminate(mock_proc, "mock")
        backend_log.close()
        mock_log.close()


async def main() -> None:
    T2_OUT.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    cases = [
        {"id": "archive-block-5s", "import_delay": 5, "news_delay": 0},
        {"id": "news-http-5s", "import_delay": 0, "news_delay": 5},
    ]
    out = {"cases": [], "runs": []}
    for case in cases:
        for rep in range(1, 4):
            print(f"[t2] {case['id']} rep={rep} ...", flush=True)
            item = await run_case(case, rep)
            out["runs"].append(item)
            (T2_OUT / "t2-startup.json").write_text(
                json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    out["shutdown"] = await run_shutdown_case(2.0)
    (T2_OUT / "t2-startup.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    by_case: dict[str, list[dict]] = {}
    for run in out["runs"]:
        by_case.setdefault(run["case"], []).append(run)
    for cid, runs in by_case.items():
        out["cases"].append({
            "case": cid,
            "ok": all(r.get("ok") for r in runs),
            "first_ticks_ms": [r.get("first_ticks_ms") for r in runs],
            "health_ms": [r.get("health_ms") for r in runs],
            "news_ready_ms": [r.get("news_ready_ms") for r in runs],
            "eqn_started_ms": [r.get("eqn_started_ms") for r in runs],
        })
    (T2_OUT / "t2-startup.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"cases": out["cases"], "shutdown": out.get("shutdown")},
                     ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
