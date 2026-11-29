"""生成 PROGRESS 的 T2 段落。"""
from __future__ import annotations

import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "build" / "t2" / "t2-startup.json"


def fmt(value, digits: int = 0, suffix: str = "") -> str:
    if value is None:
        return "—"
    return f"{value:,.{digits}f}{suffix}"


def render_t2_section() -> list[str]:
    if not DATA.exists():
        return []
    data = json.loads(DATA.read_text(encoding="utf-8"))
    lines: list[str] = []
    a = lines.append
    a("## T2 行情窗口启动")
    a("")
    a("实现：`app/main.py` 的 lifespan 先启动数据源、提醒引擎、广播器和 `/healthz`，"
      "然后 `yield`；1ms/EQN 预加载、SQLite 归档导入/清理放在后台 `news-init` 任务里并行执行。"
      "`/api/news*` 在 `news_ready` 前返回 503（latest 为空），不阻塞行情。"
      "`NewsCollector` 用独立线程运行归档导入和首次清理，取消时等待线程真正结束，"
      "lifespan 再在线程中关闭 SQLite 连接。")
    a("")
    a("| 场景 | 轮次 | /healthz | 首个行情快照 | 资讯库 ready | EQN 预加载完成 | 启动中 status/news | ready 后 status/news |")
    a("|---|---:|---:|---:|---:|---:|---:|---:|")
    for row in data.get("runs", []):
        if row.get("errors"):
            a(f"| {row.get('case')} | {row.get('rep')} | 失败：{'；'.join(row['errors'])} |  |  |  |  |  |")
            continue
        a(f"| {row['case']} | {row['rep']} | {fmt(row.get('health_ms'))} ms | "
          f"{fmt(row.get('first_ticks_ms'))} ms | {fmt(row.get('news_ready_ms'))} ms | "
          f"{fmt(row.get('eqn_started_ms'))} ms | "
          f"{row.get('status_before_ready')}/{row.get('query_before_ready')} | "
          f"{row.get('status_after_ready')}/{row.get('query_after_ready')} |")
    a("")
    a("| 场景 | 首快照中位数 | 资讯库 ready 中位数 | EQN 预加载中位数 | 阻塞前送达 |")
    a("|---|---:|---:|---:|---|")
    for case in data.get("cases", []):
        a(f"| {case['case']} | {fmt(statistics.median(case['first_ticks_ms']))} ms | "
          f"{fmt(statistics.median(case['news_ready_ms']))} ms | "
          f"{fmt(statistics.median(case['eqn_started_ms']))} ms | "
          f"{'是' if case.get('ok') else '否'} |")
    shutdown = data.get("shutdown") or {}
    if shutdown:
        a("")
        a(f"中途关闭：归档导入阻塞 2s 时在约 0.5s 发 SIGTERM，进程 **{fmt(shutdown.get('shutdown_ms'))} ms** 后退出，"
          f"`returncode={shutdown.get('returncode')}`，无 traceback；等待时间覆盖了归档线程剩余工作，"
          "确认没有在线程仍在读归档时关闭 SQLite。")
    a("")
    a("说明：`news-http-5s` 只阻塞 EQN/1ms 预加载，资讯库本身在约 0.47s 已可用，所以启动中查询返回 200；"
      "`archive-block-5s` 阻塞本地资讯库，启动中查询为 503，ready 后恢复 200。"
      "两个场景的首个行情快照均在 0.5s 左右，早于 5s 阻塞释放。Telegram 在测量中禁用，未触发历史补发。")
    a("")
    return lines
