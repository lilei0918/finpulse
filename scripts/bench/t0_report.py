"""把 build/t0/t0-results.json 汇总成 docs/PROGRESS.md。"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "build" / "t0" / "t0-results.json"
OUT = ROOT / "docs" / "PROGRESS.md"


def config_summary() -> dict[str, int]:
    """从仓库 config 估算隔离基线里的展示项数量。"""
    try:
        us = yaml.safe_load((ROOT / "config" / "us_perps.yaml").read_text(encoding="utf-8")) or []
        symbols = {
            str(e.get("symbol") or f"{e.get('ticker')}USDT").upper()
            for e in us if isinstance(e, dict) and e.get("ticker")
        }
        watch = yaml.safe_load((ROOT / "config" / "watchlist.yaml").read_text(encoding="utf-8")) or {}
        crypto_keys = [e for e in (watch.get("crypto") or []) if isinstance(e, dict) and e.get("key")]
        sources = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8")) or {}
        hidden = 0
        for section in sources.values():
            if not isinstance(section, dict):
                continue
            hidden += sum(1 for spec in section.values() if isinstance(spec, dict) and spec.get("hidden"))
        return {
            "tradfi": len(symbols),
            "crypto": len(crypto_keys),
            "hidden": hidden,
            "display_items": len(symbols) + len(crypto_keys) + hidden,
            "favorites": 4,
        }
    except Exception:
        return {}


def pct(values: list[float], p: float) -> float | None:
    clean = sorted(float(v) for v in values if v is not None and math.isfinite(float(v)))
    if not clean:
        return None
    idx = max(0, min(len(clean) - 1, math.ceil(p / 100 * len(clean)) - 1))
    return clean[idx]


def agg(values: list[float]) -> dict[str, Any]:
    clean = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if not clean:
        return {"count": 0, "p50": None, "p95": None, "mean": None, "min": None, "max": None}
    return {
        "count": len(clean),
        "p50": pct(clean, 50),
        "p95": pct(clean, 95),
        "mean": sum(clean) / len(clean),
        "min": min(clean),
        "max": max(clean),
    }


def fmt(value: float | None, digits: int = 1, suffix: str = "") -> str:
    if value is None:
        return "—"
    return f"{value:,.{digits}f}{suffix}"


def ms(value: float | None) -> str:
    return fmt(value, 0, " ms")


def raw_list(values: list[float], digits: int = 0) -> str:
    if not values:
        return "—"
    return " / ".join(f"{v:,.{digits}f}" for v in values)


def scenario_runs(data: dict, sid: str) -> list[dict]:
    return [r for r in data.get("runs", []) if r.get("scenario") == sid and not r.get("errors")]


def scenario_any(data: dict, sid: str) -> list[dict]:
    return [r for r in data.get("runs", []) if r.get("scenario") == sid]


def collect_metric(runs: list[dict], key: str, field: str = "samples") -> list[float]:
    out: list[float] = []
    for run in runs:
        stable = run.get("stable") or {}
        values = (stable.get(field) or {}).get(key) or []
        out.extend(float(v) for v in values)
    return out


def collect_summary(runs: list[dict], key: str) -> list[float]:
    out: list[float] = []
    for run in runs:
        value = ((run.get("stable") or {}).get("summary") or {}).get(key) or {}
        if value.get("count"):
            out.append(float(value["p50"]))
    return out


def request_count(run: dict, key: str, warm: bool = False) -> int:
    source = (run.get("warm_mock_delta") or {}) if warm else ((run.get("cold_mock") or {}).get("requests") or {})
    return int(source.get(key) or 0)


def archive_total(run: dict, warm: bool = False) -> int:
    source = (run.get("warm_mock_delta") or {}) if warm else ((run.get("cold_mock") or {}).get("requests") or {})
    return sum(int(v) for k, v in source.items() if k.startswith("archive:"))


def main() -> None:
    data = json.loads(RESULTS.read_text(encoding="utf-8"))
    env = data.get("environment") or {}
    cfg = data.get("config") or {}
    scenarios = [s["id"] for s in cfg.get("scenarios") or []]
    versions = env.get("versions") or {}
    seconds = cfg.get("seconds")
    rounds = cfg.get("rounds")
    lines: list[str] = []
    a = lines.append

    a("# T0 基线测量 · PROGRESS")
    a("")
    a(f"基线提交：`{env.get('git_commit', '839bee8')}`（T0 采集时只新增测量夹具，未改 `app/`；"
      "T1–T3 的业务改动见本文件后续段落）。")
    a(f"测量时间：{env.get('timestamp', '')}。机器：{env.get('host')}，"
      f"{env.get('cpu')}，{env.get('cpu_count')} 核，{fmt(env.get('memory_gb'), 1, ' GiB')} 内存。")
    a(f"系统：NixOS `{env.get('platform')}`；Python `{versions.get('python', '')}`；"
      f"Node `{versions.get('node', '')}`；Chrome `{versions.get('chrome', '')}`。")
    cfg_symbols = config_summary()
    if cfg_symbols:
        a(f"临时配置：{cfg_symbols['display_items']} 个展示项（{cfg_symbols['tradfi']} 个 TradFi 永续、"
          f"{cfg_symbols['crypto']} 个加密永续、{cfg_symbols['hidden']} 个隐藏现货基准），"
          f"{cfg_symbols['favorites']} 个默认收藏。")
    a("")
    a("## 方法")
    a("")
    a("- 每个场景使用独立临时目录：复制 `config/`、临时 `FINPULSE_DATA_DIR` / `FINPULSE_CACHE_DIR` / "
      "`FINPULSE_NEWS_DIR`，不读写个人自选、提醒、资讯库或 Telegram。")
    a("- 上游全部指向本地 `scripts/bench/t0_mock.py`：模拟 Binance REST、组合流 WS、"
      "`data.binance.vision` 合约日/月归档 ZIP 和空资讯。REST 正常场景返回 K 线；"
      "归档场景让 `/fapi/v1/klines` 返回 451，迫使 `FuturesKlines` 走归档。")
    a("- 四图使用生产默认 15m；0 图场景不打开浏览器；1 图场景通过 React fiber 只保留一个 "
      "ChartPanel；4 图场景使用默认四图。")
    a("- 冷启动：从后端进程 `Popen` 到首个 WS 快照、首图、四图首次画出货真价实的蜡烛像素。"
      "暖缓存：首图完成后立即 `Page.reload`，后端 K 线缓存 30s 内命中。")
    a("- 稳定态：每个场景 3 轮，每轮 60s；后端/浏览器按 1Hz 采样 CPU、RSS、PSS；"
      "后端事件循环每 20ms 采样一次延迟；另开一个 WS 客户端接收快照，按 `server_ts` 计算送达延迟。")
    a("- 浏览器为 headless Chromium，非 Electron；CPU/内存绝对值不能直接等同 Electron，"
      "但同机同构建下的前后对比可用。Chrome 的 RSS 是整棵进程树求和，会重复计算共享库；"
      "PSS 来自 `smaps_rollup`，更适合看实际占用，两者都保留。")
    a("- 测量期间机器上还有用户桌面 Chrome/QQ 等进程，未做整机独占；这里记录的是后端/浏览器"
      "进程树 CPU，不是整机占用。交互到下一次绘制的延迟属于 T5，T0 只测首图/四图完成和快照送达。")
    a("")
    a("复现：")
    a("")
    a("```bash")
    a(f".venv/bin/python -m scripts.bench.t0 --seconds {seconds} --rounds {rounds}")
    a(".venv/bin/python -m scripts.bench.t0_report")
    a("```")
    a("")
    a("原始数据：`build/t0/t0-results.json`；每次运行的 mock/backend/Chrome 日志：`build/t0/logs/`。")
    pytest_file = ROOT / "build" / "t0" / "pytest.txt"
    if pytest_file.exists():
        last = [line.strip() for line in pytest_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        if last:
            a(f"基线回归：`.venv/bin/pytest -q` → `{last[-1]}`。")
    a("")

    # ---------------- 冷启动
    a("## 冷启动与首图")
    a("")
    a("| 场景 | 轮次 | /healthz | 首个快照 | 首图（进程起） | 四图（进程起） | 暖首图（导航起） | 暖四图（导航起） |")
    a("|---|---:|---:|---:|---:|---:|---:|---:|")
    for sid in scenarios:
        runs = scenario_any(data, sid)
        ok = [r for r in runs if not r.get("errors")]
        health = [((r.get("startup") or {}).get("health_ms")) for r in ok]
        first_snap = [r.get("first_snapshot_ms") for r in ok]
        cold_first = [((r.get("cold") or {}).get("from_process_ms")) for r in ok]
        cold_all = [((r.get("cold") or {}).get("all_from_process_ms")) for r in ok]
        warm_first = [((r.get("warm") or {}).get("from_nav_ms")) for r in ok]
        warm_all = []
        for r in ok:
            w = r.get("warm") or {}
            if w.get("all_epoch") and w.get("nav_epoch"):
                warm_all.append(w["all_epoch"] * 1000 - w["nav_epoch"])
        for i, r in enumerate(ok, start=1):
            a(f"| {sid} | {i} | {ms(health[i-1])} | {ms(first_snap[i-1])} | "
              f"{ms(cold_first[i-1])} | {ms(cold_all[i-1])} | "
              f"{ms(warm_first[i-1])} | {ms(warm_all[i-1] if i-1 < len(warm_all) else None)} |")
        if len(ok) != len(runs):
            a(f"| {sid} | 失败 |  |  |  |  |  |  |")
        if ok:
            a(f"| **{sid} 汇总** | p50/p95 | {ms(pct([x for x in health if x], 50))} / {ms(pct([x for x in health if x], 95))} | "
              f"{ms(pct([x for x in first_snap if x], 50))} / {ms(pct([x for x in first_snap if x], 95))} | "
              f"{ms(pct([x for x in cold_first if x], 50))} / {ms(pct([x for x in cold_first if x], 95))} | "
              f"{ms(pct([x for x in cold_all if x], 50))} / {ms(pct([x for x in cold_all if x], 95))} | "
              f"{ms(pct([x for x in warm_first if x], 50))} / {ms(pct([x for x in warm_first if x], 95))} | "
              f"{ms(pct([x for x in warm_all if x], 50))} / {ms(pct([x for x in warm_all if x], 95))} |")
    a("")

    # ---------------- 稳定态
    a("## 稳定态（每场景 3×60s 合并）")
    a("")
    metrics = [
        ("backend_cpu", "后端 CPU（核）", 3),
        ("browser_cpu", "浏览器树 CPU（核）", 3),
        ("renderer_cpu", "渲染进程 CPU（核）", 3),
        ("backend_rss", "后端 RSS（MB）", 1),
        ("browser_rss", "浏览器树 RSS（MB，含共享重复）", 1),
        ("renderer_rss", "渲染进程 RSS（MB，含共享重复）", 1),
        ("backend_pss", "后端 PSS（MB）", 1),
        ("browser_pss", "浏览器树 PSS（MB）", 1),
        ("renderer_pss", "渲染进程 PSS（MB）", 1),
        ("event_loop_lag", "事件循环延迟（ms）", 2),
        ("ws_latency", "快照送达延迟（ms）", 2),
    ]
    a("| 场景 | 指标 | 样本 | p50 | p95 | 均值 | 最小 | 最大 |")
    a("|---|---|---:|---:|---:|---:|---:|---:|")
    for sid in scenarios:
        runs = scenario_runs(data, sid)
        for key, label, digits in metrics:
            values = collect_metric(runs, key)
            if not values and key in ("browser_cpu_cores", "renderer_cpu_cores",
                                      "browser_pss_mb", "renderer_pss_mb"):
                continue
            s = agg(values)
            a(f"| {sid} | {label} | {s['count']} | {fmt(s['p50'], digits)} | {fmt(s['p95'], digits)} | "
              f"{fmt(s['mean'], digits)} | {fmt(s['min'], digits)} | {fmt(s['max'], digits)} |")
    a("")

    a("### 吞吐与 WS")
    a("")
    a("| 场景 | 上游事件/秒 | 上游字节/秒 | 每个快照 tick 数 p50 | 快照消息/轮 | WS 字节/秒 | mock 连接 |")
    a("|---|---:|---:|---:|---:|---:|---:|")
    for sid in scenarios:
        runs = scenario_runs(data, sid)
        events = [((r.get("stable") or {}).get("summary") or {}).get("upstream_events_per_s") for r in runs]
        up_bytes = [((r.get("stable") or {}).get("summary") or {}).get("upstream_bytes_per_s") for r in runs]
        ticks = [((r.get("stable") or {}).get("summary") or {}).get("ws_ticks_per_snapshot_p50") for r in runs]
        snap_count = [((r.get("stable") or {}).get("summary") or {}).get("ws_snapshot_count") for r in runs]
        ws_bytes = [((r.get("stable") or {}).get("summary") or {}).get("ws_bytes_per_s") for r in runs]
        active = [((r.get("stable") or {}).get("summary") or {}).get("mock_ws_active") for r in runs]
        a(f"| {sid} | {fmt(agg(events)['p50'], 0)} | {fmt(agg(up_bytes)['p50'], 0)} | "
          f"{fmt(agg(ticks)['p50'], 0)} | {fmt(agg(snap_count)['p50'], 0)} | "
          f"{fmt(agg(ws_bytes)['p50'], 0)} | {fmt(agg(active)['p50'], 0)} |")
    a("")

    # ---------------- K 线交付
    a("## 四图 K 线交付")
    a("")
    a("| 场景 | 首轮 fapi 请求 | 首轮归档日/月 | 首轮归档合计 | 冷启动请求样本 | 暖缓存归档增量 | K 线来源/缓存 |")
    a("|---|---:|---:|---:|---|---:|---|")
    for sid in scenarios:
        runs = scenario_runs(data, sid)
        if not runs:
            continue
        first = runs[0]
        fapi = request_count(first, "fapi_klines")
        daily = request_count(first, "archive:daily")
        monthly = request_count(first, "archive:monthly")
        arch = archive_total(first)
        warm_arch = archive_total(first, warm=True)
        sources = []
        for k in (first.get("cold") or {}).get("klines") or []:
            sources.append(f"{k.get('source')}/{k.get('cache') or '-'}:{k.get('bars')}")
        a(f"| {sid} | {fapi} | {daily}/{monthly} | {arch} | "
          f"{raw_list([float(archive_total(r)) for r in runs], 0)} | {warm_arch} | "
          f"{'<br>'.join(sources) if sources else '—'} |")
    a("")
    a("四图默认标的由页面实际渲染决定：当前基线为 `BTCUSDT / ETHUSDT / NVDAUSDT / XAUUSDT`"
      "（默认 `ANTUSDT.WATCH` 在全新临时自选中不存在，前端按顺序回退到 ETH）。")
    a("")

    # ---------------- 失败与限制
    a("## 本轮发现与后续")
    a("")
    a("- 四图冷启动主要成本不在后端首快照：`/healthz` 与首快照约 0.5s 已可达，"
      "四图完成在 2–3s 量级；四图 REST 正常路径约 56 个分页请求，"
      "451 归档路径约 136 个归档候选（约为 REST 的 2.4 倍）。本次本地 mock 下归档 ZIP 解析没有网络等待，"
      "需在 T3 用真实延时/真实归档再分辨下载、解析、合并。")
    a("- 451 归档场景首轮枚举并请求 **136** 个候选（日文件 + 月文件），与 REVIEW 的枚举数一致；"
      "同进程暖缓存二次打开时，合约 feed 已保留历史，未再下载归档。T3 仍需处理跨进程/容量/失败重试。")
    a("- burst 场景显著抬高后端 CPU、事件循环最大延迟和 WS 送达 p95；T1 仍需用同毫秒多笔、断流、"
      "自选移除再添加等边界逐笔对照旧算法。")
    failures = []
    for r in data.get("runs", []):
        if r.get("errors"):
            failures.append(
                f"- `{r.get('scenario')}` 第 {r.get('run')} 轮："
                + "；".join(str(x) for x in r.get("errors") or [])
            )
    if failures:
        a("")
        a("失败记录：")
        a("")
        lines.extend(failures)
    else:
        a("- 本轮所有测量轮次均完成，无超时或采集错误。")
    a("")
    a("当前进度：T0 基线、T1 五分钟扫描、T2 启动、T3 四图首轮（分片复用/解析线程化）已交付；"
      "下一步补齐 T3 的缓存容量、跨进程暖缓存和前端历史补齐提示，再按结果选择 T4–T6。"
      "任何优化前后都用同一 `scripts/bench/t0.py` 场景与 60s×3 稳定态复验。")
    a("")
    try:
        from .t1_report import render_t1_section
        lines.extend(render_t1_section())
    except Exception as exc:  # noqa: BLE001
        a(f"（T1 段落未生成：{type(exc).__name__}: {exc}）")
        a("")
    try:
        from .t2_report import render_t2_section
        lines.extend(render_t2_section())
    except Exception as exc:  # noqa: BLE001
        a(f"（T2 段落未生成：{type(exc).__name__}: {exc}）")
        a("")
    try:
        from .t3_report import render_t3_section
        lines.extend(render_t3_section())
    except Exception as exc:  # noqa: BLE001
        a(f"（T3 段落未生成：{type(exc).__name__}: {exc}）")
        a("")

    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"写入 {OUT}")


if __name__ == "__main__":
    main()
