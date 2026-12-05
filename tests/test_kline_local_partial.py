"""本地历史窗口不足时的快速返回策略。

背景：新上市标的（如 ANTUSDT）上游本来就只有几百根 1h K 线，永远凑不满
前端请求的 5000 根。旧逻辑在这种情况下每次都回源 REST，切换周期要等
数秒；现在只要本地有一段新鲜可用的历史就直接返回，缺口由后台补。

这些测试固定住四个边界：够用即返回、太短回源、过期回源、满窗口原样返回。
"""
from __future__ import annotations

import asyncio
import time

import app.main as main_module

HOUR_MS = 3_600_000


class FakeDB:
    """只实现 `_local_bars` 用到的 load_recent。"""

    def __init__(self, rows: dict[int, list]):
        self.rows = rows

    def load_recent(self, symbol: str, interval: str, limit: int,
                    market: str = "futures") -> dict[int, list]:
        keys = sorted(self.rows)[-limit:]
        return {k: self.rows[k] for k in keys}


def make_rows(count: int, *, end_ms: int | None = None) -> dict[int, list]:
    end = int(time.time() * 1000) if end_ms is None else int(end_ms)
    start = end - (count - 1) * HOUR_MS
    return {
        start + i * HOUR_MS: [start + i * HOUR_MS, 1.0, 2.0, 0.5, 1.5, 10.0,
                              None, 20.0, 1, 1.0, 2.0, None]
        for i in range(count)
    }


def local_bars(rows: dict[int, list], limit: int = 5000) -> list[list]:
    return asyncio.run(main_module._local_bars("BTCUSDT", "1h", limit))


def test_partial_but_usable_history_is_returned(monkeypatch):
    rows = make_rows(200)
    monkeypatch.setattr(main_module.app.state, "kline_db", FakeDB(rows), raising=False)
    out = local_bars(rows)
    assert len(out) == 200
    assert [row[0] for row in out] == sorted(rows)


def test_partial_history_below_floor_falls_back(monkeypatch):
    rows = make_rows(main_module.KLINE_MIN_LOCAL_BARS - 1)
    monkeypatch.setattr(main_module.app.state, "kline_db", FakeDB(rows), raising=False)
    assert local_bars(rows) == []


def test_stale_tail_falls_back_to_upstream(monkeypatch):
    rows = make_rows(500, end_ms=int(time.time() * 1000) - 3 * HOUR_MS)
    monkeypatch.setattr(main_module.app.state, "kline_db", FakeDB(rows), raising=False)
    assert local_bars(rows) == []


def test_one_period_lag_still_uses_local(monkeypatch):
    # 周期刚切换时最新一根尚未落库：允许一个周期 + 30 秒的滞后。
    rows = make_rows(500, end_ms=int(time.time() * 1000) - HOUR_MS)
    monkeypatch.setattr(main_module.app.state, "kline_db", FakeDB(rows), raising=False)
    assert len(local_bars(rows)) == 500


def test_full_window_is_returned_unchanged(monkeypatch):
    rows = make_rows(5000)
    monkeypatch.setattr(main_module.app.state, "kline_db", FakeDB(rows), raising=False)
    out = local_bars(rows, limit=5000)
    assert len(out) == 5000
    assert out[-1][0] == max(rows)


def test_internal_gap_detection_blocks_stale_local_window():
    rows = make_rows(100)
    keys = sorted(rows)
    # 挖掉 20 根，模拟本地库未同步的内部缺口。
    for ts in keys[40:60]:
        rows.pop(ts)
    ordered = [rows[ts] for ts in sorted(rows)]
    assert main_module._has_internal_gap(ordered, "1h") is True
    assert main_module._has_internal_gap([rows[ts] for ts in sorted(rows) if ts < keys[40]], "1h") is False
