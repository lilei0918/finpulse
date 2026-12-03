"""3d/1w/1M/1y 的日线聚合。

归档只提供日线分片；旧逻辑把日线原样写进周/月/年序列，导致图表周期失真。
这里固定住：聚合 OHLC、量额求和、缺失保持 None、落库前聚合、读取脏数据兜底。
"""
from __future__ import annotations

import asyncio
import time

import app.main as main_module
from app.sources.futures_klines import (
    DAY_AGG_INTERVALS,
    FuturesKlines,
    aggregate_rows,
)

DAY = 86_400_000


def daily_row(ts: int, o=1.0, h=2.0, l=0.5, c=1.5, v=10.0,
              qv=100.0, trades=5, taker=4.0, taker_q=40.0):
    return [ts, o, h, l, c, v, ts + 60_000 - 1, qv, trades, taker, taker_q, None]


def test_weekly_bucket_ohlcv_and_sums():
    # 2026-11-30 是周一
    start = 1795996800000
    rows = [daily_row(start + i * DAY, o=1 + i, h=10 + i, l=-i, c=2 + i,
                      v=10 + i, qv=100 + i, trades=5 + i, taker=4 + i, taker_q=40 + i)
            for i in range(7)]
    out = aggregate_rows(rows, "1w")
    assert len(out) == 1
    bar = out[0]
    assert bar[0] == start
    assert bar[1] == 1          # open: 首
    assert bar[2] == 16         # high: max
    assert bar[3] == -6         # low: min
    assert bar[4] == 8          # close: 末
    assert bar[5] == sum(10 + i for i in range(7))
    assert bar[7] == sum(100 + i for i in range(7))
    assert bar[8] == sum(5 + i for i in range(7))
    assert bar[9] == sum(4 + i for i in range(7))
    assert bar[10] == sum(40 + i for i in range(7))
    assert bar[6] == start + 7 * DAY - 1  # 周收盘时间


def test_month_and_year_boundaries():
    jan31 = 1801353600000   # 2027-01-31
    feb1 = 1801440000000    # 2027-02-01
    rows = [daily_row(jan31, c=10), daily_row(feb1, c=20)]
    months = aggregate_rows(rows, "1M")
    assert [bar[0] for bar in months] == [1798761600000, feb1]  # 月初对齐
    assert months[0][4] == 10 and months[1][4] == 20

    dec31 = 1798675200000  # 2026-12-31
    jan1 = dec31 + DAY
    years = aggregate_rows([daily_row(dec31), daily_row(jan1)], "1y")
    assert len(years) == 2
    assert years[1][0] == jan1


def test_missing_column_stays_none_not_zero():
    start = 1795996800000
    rows = [daily_row(start, qv=None), daily_row(start + DAY, qv=100)]
    bar = aggregate_rows(rows, "1w")[0]
    assert bar[7] is None, "子周期缺成交额时聚合值必须是 None，不能当 0"
    assert bar[5] == 20.0


def test_history_persists_aggregated_rows(monkeypatch):
    start = 1795996800000
    rows = [daily_row(start + i * DAY) for i in range(21)]

    async def fake_load(self, symbol, parts, cache, now):
        return rows, []

    monkeypatch.setattr(FuturesKlines, "_load", fake_load)

    class FakeDB:
        def __init__(self):
            self.staged = []

        def stage_bars(self, symbol, interval, data, **kwargs):
            self.staged.append((interval, list(data)))

    db = FakeDB()
    engine = FuturesKlines(client=None, kline_db=db)
    asyncio.run(engine.history("BTCUSDT", "1w"))
    assert db.staged, "history() 应把归档数据落库"
    interval, stored = db.staged[0]
    assert interval == "1w"
    assert len(stored) == 3, f"21 天应聚合成 3 根周线，实际 {len(stored)}"
    assert all(row[0] % DAY == 0 for row in stored)


def test_local_read_aggregates_contaminated_rows(monkeypatch):
    start = int(time.time() * 1000) - 300 * DAY
    raw = {start + i * DAY: daily_row(start + i * DAY) for i in range(300)}

    class FakeDB:
        def load_recent(self, symbol, interval, limit, market="futures"):
            keys = sorted(raw)[-limit:]
            return {k: raw[k] for k in keys}

    monkeypatch.setattr(main_module.app.state, "kline_db", FakeDB(), raising=False)
    out = asyncio.run(main_module._local_bars("BTCUSDT", "1w", 5000))
    assert out, "应有可返回的周线"
    diffs = {out[i][0] - out[i - 1][0] for i in range(1, len(out))}
    assert diffs <= {7 * DAY}, f"周线间隔必须为 7 天，实际 {diffs}"
    assert len(out) < 300, "日线应被聚合成周线"


def test_day_agg_interval_set():
    assert {"3d", "1w", "1M", "1y"} <= DAY_AGG_INTERVALS


def test_native_yearly_rows_align_to_calendar_year():
    # Binance 原生 1y 从上市月（2019-09）起算；读取时必须规整到自然年桶。
    sep = 1567296000000  # 2019-09-01
    jan = 1546300800000  # 2019-01-01
    out = aggregate_rows([daily_row(sep, c=5), daily_row(jan, c=1)], "1y")
    assert len(out) == 1
    assert out[0][0] == jan
    assert out[0][4] == 5  # 末根收盘


def test_aggregate_is_idempotent():
    start = 1795996800000
    rows = [daily_row(start + i * DAY) for i in range(14)]
    once = aggregate_rows(rows, "1w")
    twice = aggregate_rows(once, "1w")
    assert once == twice
