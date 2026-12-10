"""DQ-01/DQ-04：V2 读窗口必须按真实周期栅格核覆盖率。

旧判据 =「末根新鲜 + 相邻间隔不跳变」。漏洞：本地只有 50 根连续新鲜数据时，
请求 1500 根也会短路返回，/api/klines 据此当成完整历史，既不入队也不回退。
另外 1M/1y 长度不固定，固定步长会在月末/跨年错位。
"""
from __future__ import annotations

import datetime as dt

from app.kline_integrity import missing_ranges, window_slots


def _ms(*args) -> int:
    return int(dt.datetime(*args, tzinfo=dt.timezone.utc).timestamp() * 1000)


def test_window_slots_handles_month_lengths():
    """3 月末连续 5 天，不能因为 31 天长度就错位。"""
    slots = window_slots("1d", _ms(2024, 3, 31), 5)
    days = [dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).day for t in slots]
    assert days == [27, 28, 29, 30, 31]


def test_window_slots_handles_leap_year_monthly():
    slots = window_slots("1M", _ms(2024, 3, 1), 4)
    months = [dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).strftime("%Y-%m")
              for t in slots]
    assert months == ["2023-12", "2024-01", "2024-02", "2024-03"]


def test_window_slots_cross_year():
    slots = window_slots("1y", _ms(2026, 1, 1), 3)
    years = [dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).year for t in slots]
    assert years == [2024, 2025, 2026]


def test_window_slots_is_exactly_limit_long():
    slots = window_slots("15m", _ms(2026, 12, 10, 9, 0), 96)
    assert len(slots) == 96
    step = 900_000
    assert slots[-1] - slots[0] == step * 95


def test_missing_ranges_is_slot_aware():
    """连续性按"槽位相邻"判断：1M 相邻两根相差 28~31 天也算连续。"""
    slots = [10, 20, 30, 40, 50]
    assert missing_ranges(slots, [20, 30, 50]) == [(20, 30), (50, 50)]
    assert missing_ranges(slots, []) == []
    # 头尾缺失也要正确收口
    assert missing_ranges(slots, [10, 20]) == [(10, 20)]
    assert missing_ranges(slots, [40, 50]) == [(40, 50)]


def test_bars_source_uses_grid_not_heuristic():
    from pathlib import Path
    src = Path("app/market_data/engine.py").read_text(encoding="utf-8")
    assert "window_slots(interval, newest, limit)" in src
    assert "_enqueue_missing" in src
    # bars() 里不得再出现旧启发式（其它方法如 OI 序列的间隔检查不在此范围）
    start = src.index("async def bars(")
    end = src.index("def _bar_from_row")
    body = src[start:end]
    assert "step * 1.5" not in body, "bars() 不应再用 1.5 倍间隔启发式"
