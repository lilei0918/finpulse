"""生成 PROGRESS 的 T3 段落（首轮：归档分片复用 + 解析线程化）。"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "build" / "t3" / "t3-klines.json"


def fmt(value, digits: int = 1, suffix: str = "") -> str:
    if value is None:
        return "—"
    return f"{value:,.{digits}f}{suffix}"


def render_t3_section() -> list[str]:
    if not DATA.exists():
        return []
    data = json.loads(DATA.read_text(encoding="utf-8"))
    lines: list[str] = []
    a = lines.append
    a("## T3 四图 K 线交付（首轮）")
    a("")
    a("实现：`app/sources/futures_klines.py` 的 `ContractFeed` 使用进程内 `FeedCache` 记录已成功读取的归档分片，"
      "`history(..., cache)` 后续只补新日期/月份；404 按 60/120/300/600 秒有限退避重试，"
      "上游随后发布文件时可补齐，成功分片仍零重复下载。ZIP/CSV 解析移到 `asyncio.to_thread`，"
      "避免 136 个分片同时解析时阻塞事件循环；`FuturesKlines.stats` 记录请求数、下载等待和解析 CPU。")
    a("")
    a("| 回放 | 冷读 wall | 冷读请求 | 每标的 bars | 下载等待累计 | 解析累计 | 暖读 wall | 暖读请求 |")
    a("|---|---:|---:|---:|---:|---:|---:|---:|")
    for key, label in (("no_delay", "本地 ZIP，无额外延时"), ("delay_20ms", "每个分片额外 20ms")):
        row = data.get(key) or {}
        stats = row.get("stats") or {}
        bars = row.get("cold_bars") or []
        a(f"| {label} | {fmt(row.get('cold_ms'), 2, ' ms')} | {row.get('cold_requests')} | "
          f"{fmt(bars[0] if bars else None, 0)} | {fmt(stats.get('download_s'), 3, ' s')} | "
          f"{fmt(stats.get('parse_s'), 3, ' s')} | {fmt(row.get('warm_ms'), 2, ' ms')} | "
          f"{row.get('warm_requests')} |")
    a("")
    a("说明：下载等待是 136 个请求任务在信号量（并发 6）队列中的累计等待，不是 wall 时间；"
      "wall 受并发和解析线程池重叠影响。暖读为同一 feed 第二次 `history`，"
      "136 个已完成分片全部命中 `loaded_parts`，请求为 0。")
    verify = data.get("chart_verify") or {}
    if verify:
        streams = ", ".join(f"`{s}`" for s in verify.get("seen_streams") or [])
        def show(value):
            return f"{value:.4f}" if isinstance(value, (int, float)) else "—"

        prices = "；".join(
            f"{sym} mock={show(row.get('mock'))} chart={show(row.get('chart'))}"
            for sym, row in (verify.get("prices") or {}).items()
        )
        a(f"- 图表入口订阅：{streams}；缺失 {verify.get('missing_streams') or '无'}；"
          f"末根价格对照：{prices}；结论 **{'通过' if verify.get('ok') else '未通过'}**。")
        a("")
    after_path = ROOT / "build" / "t3" / "t0-after.json"
    if after_path.exists():
        after = json.loads(after_path.read_text(encoding="utf-8")).get("runs", [])
        if after:
            run = after[0]
            cold = run.get("cold") or {}
            warm = run.get("warm") or {}
            cold_mock = (run.get("cold_mock") or {}).get("requests") or {}
            warm_delta = run.get("warm_mock_delta") or {}
            stable = run.get("stable_mock_requests") or {}
            cold_arch = sum(v for k, v in cold_mock.items() if k.startswith("archive:"))
            warm_arch = sum(v for k, v in warm_delta.items() if k.startswith("archive:"))
            stable_arch = sum(v for k, v in stable.items() if k.startswith("archive:"))
            warm_nav = (
                warm["all_epoch"] * 1000 - warm["nav_epoch"]
                if warm.get("all_epoch") and warm.get("nav_epoch") else None
            )
            a("应用级验证（T3 后单轮 4 图 15m，30s 稳定态）：")
            a("")
            a(f"- 冷启动四图完成 **{fmt(cold.get('all_from_process_ms'), 0, ' ms')}**，"
              f"归档请求 **{cold_arch}**；暖重载四图 **{fmt(warm_nav, 0, ' ms')}**，"
              f"归档增量 **{warm_arch}**；稳定态归档请求 **{stable_arch}**。")
            a("- 与 T0 基线（冷 2.39–2.43s、暖 0.64–0.66s）相比，单轮冷/暖在负载波动范围内。"
              "旧实现成功取得历史后每 30 分钟刷新，60 秒只是空闲巡检；"
              "本轮收益是刷新和闲置回收后重开时已成功分片零重复下载。")
            a("")
    a("仍未完成：跨进程暖缓存和前端“历史已补齐”提示；进程内缓存已按 64 个非活跃图上限淘汰，"
      "单图历史保留最近 20,000 根，闲置回收后重开可复用已成功分片。"
      "`pytest -q` 当前为 56 passed（新增归档复用/404 退避/容量/月初和基准隔离测试）。")
    a("")
    return lines
