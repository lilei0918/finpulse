"""选股器测试：筛选、排序、样本不足跳过、只读。

用内存 SQLite（KlineStore 指到 tmp_path）灌入合成 K 线，
不碰生产库，也不发网络请求。
"""
from __future__ import annotations

import math

import pytest

from app.analysis.screener import Filters, candles_from_rows, scan, snapshot
from app.indicators.types import Candle
from app.kline_db import KlineStore


def _candles(closes: list[float], volumes: list[float] | None = None) -> list[Candle]:
    out = []
    for i, close in enumerate(closes):
        prev = closes[i - 1] if i else close
        out.append(Candle(ts=i * 900_000, open=prev,
                          high=max(prev, close) * 1.001,
                          low=min(prev, close) * 0.999,
                          close=close,
                          volume=(volumes[i] if volumes else 100.0)))
    return out


@pytest.fixture()
def store(tmp_path):
    db = KlineStore(tmp_path / "kline.db")
    yield db
    db.close()


def _seed(store: KlineStore, symbol: str, candles: list[Candle],
          market: str = "futures", interval: str = "15m") -> None:
    rows = [[c.ts, c.open, c.high, c.low, c.close, c.volume] for c in candles]
    store.stage_bars(symbol, interval, rows, source="test",
                     closed=True, market=market)
    store.flush()


def test_candles_from_rows_skips_bad_rows():
    rows = [
        [1, 100, 110, 90, 105, 10],
        ["bad", 1, 2, 3, 4, 5],
        [2, 105, 115, 95, 0, 10],       # 收盘价 0 → 跳过
        [3, 105, 115, 95, 110],          # 缺成交量列 → 用 0，仍可用
    ]
    out = candles_from_rows(rows)
    assert [c.ts for c in out] == [1, 3]
    assert out[-1].volume == 0.0


def test_snapshot_none_when_too_few_bars():
    assert snapshot("X", _candles([100] * 10), interval="15m") is None


def test_scan_returns_rows_and_counts_skipped(store):
    # 两个样本充足的标的 + 一个样本不足的
    _seed(store, "AAAUSDT", _candles([100 + math.sin(i / 5) for i in range(400)]))
    _seed(store, "BBBUSDT", _candles([50 + math.sin(i / 9) * 3 for i in range(400)]))
    _seed(store, "CCCUSDT", _candles([10 + i * 0.01 for i in range(20)]))

    out = scan(store, market="futures", interval="15m", filters=Filters(limit=10))
    assert out["universe"] == 3
    assert out["skipped"] == 1, "样本不足的标的不参与排名，但要计入 skipped"
    assert out["matched"] == 2
    assert {r["symbol"] for r in out["rows"]} == {"AAAUSDT", "BBBUSDT"}


def test_scan_is_read_only(store):
    """扫描不得写库：bars 行数与 repair_tasks 都不能变。"""
    _seed(store, "AAAUSDT", _candles([100 + math.sin(i / 5) for i in range(400)]))
    before_bars = store.repair_stats(), len(store.load_bars("AAAUSDT", "15m", market="futures"))
    scan(store, market="futures", interval="15m")
    after_bars = store.repair_stats(), len(store.load_bars("AAAUSDT", "15m", market="futures"))
    assert before_bars == after_bars


def test_filters_rsi_bounds(store):
    _seed(store, "AAAUSDT", _candles([100 + i * 2 for i in range(400)]))   # 单边上涨
    _seed(store, "BBBUSDT", _candles([900 - i * 2 for i in range(400)]))   # 单边下跌

    up = scan(store, market="futures", interval="15m",
              filters=Filters(rsi_min=70, limit=10))
    assert [r["symbol"] for r in up["rows"]] == ["AAAUSDT"]

    down = scan(store, market="futures", interval="15m",
                filters=Filters(rsi_max=30, limit=10))
    assert [r["symbol"] for r in down["rows"]] == ["BBBUSDT"]


def test_filter_states_only_returns_matching(store):
    noisy = [100 + math.sin(i) * 8 for i in range(400)]
    quiet = [noisy[-1] + 0.01 * i for i in range(1, 120)]
    _seed(store, "QUIETUSDT", _candles(noisy + quiet))
    _seed(store, "MOVERUSDT", _candles(
        [100 + math.sin(i / 3) * (0.2 + (i % 200) * 0.1) for i in range(520)]))

    out = scan(store, market="futures", interval="15m",
               filters=Filters(states=("SQUEEZE",), limit=10))
    assert [r["symbol"] for r in out["rows"]] == ["QUIETUSDT"]


def test_sort_by_change_pct_desc(store):
    _seed(store, "SLOWUSDT", _candles([100 + i * 0.05 for i in range(400)]))
    _seed(store, "FASTUSDT", _candles([100 + i * 0.5 for i in range(400)]))
    out = scan(store, market="futures", interval="15m",
               filters=Filters(sort="change_pct", limit=10))
    assert out["rows"][0]["symbol"] == "FASTUSDT"


def test_limit_is_capped(store):
    for i in range(3):
        _seed(store, f"S{i}USDT", _candles([100 + math.sin(j / 5 + i) for j in range(400)]))
    out = scan(store, market="futures", interval="15m", filters=Filters(limit=1))
    assert len(out["rows"]) == 1
    out_big = scan(store, market="futures", interval="15m", filters=Filters(limit=9999))
    assert out_big["filters"]["limit"] <= 200, "limit 必须有上限，不能一次拉爆"


def test_market_isolation(store):
    """spot 与 futures 同名标的不互相串。"""
    _seed(store, "BTCUSDT", _candles([100 + math.sin(i / 5) for i in range(400)]),
          market="futures")
    _seed(store, "ETHUSDT", _candles([50 + math.sin(i / 5) for i in range(400)]),
          market="spot")
    fut = scan(store, market="futures", interval="15m")
    spot = scan(store, market="spot", interval="15m")
    assert [r["symbol"] for r in fut["rows"]] == ["BTCUSDT"]
    assert [r["symbol"] for r in spot["rows"]] == ["ETHUSDT"]
