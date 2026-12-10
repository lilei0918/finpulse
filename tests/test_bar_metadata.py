"""DQ-02：读窗口必须保留库里的权威元数据，转换层不得编造。

旧实现：`load_recent` 只回 12 列数组（第 6 列为 None），`_bar_from_row` 统一写死
`closed=True` + `source="kline-local"`。后果：
- 正在形成的那根被当作"已定稿"，前端指标/信号据此计算；
- 真实来源（ws / rest / archive）被抹成一个通用名，排障时无从判断。
"""
from __future__ import annotations

import asyncio
import time

from app.kline_db import KlineStore
from app.market_data.engine import MarketDataEngine


class _Inst:
    native_symbol = "BTCUSDT"
    market_type = "usdm_perp"
    is_perp = True
    exchange = "binance"


def _seed(store: KlineStore) -> int:
    step = 900_000
    base = (int(time.time() * 1000) // step) * step
    rows = [[base - (11 - i) * step, 1.0, 2.0, 0.5, 1.0 + i, 10.0,
             base - (11 - i) * step + step - 1, 100.0, 5, 0, 0, None]
            for i in range(11)]
    store.stage_bars("BTCUSDT", "15m", rows, source="archive", closed=True)
    store.flush()
    store.stage_bars("BTCUSDT", "15m",
                     [[base, 1.0, 2.0, 0.5, 99.0, 10.0, base + step - 1,
                       100.0, 5, 0, 0, None]], source="ws", closed=False)
    store.flush()
    return base


def test_load_recent_with_meta_exposes_db_truth(tmp_path):
    store = KlineStore(tmp_path / "k.db")
    base = _seed(store)
    bars, meta = store.load_recent("BTCUSDT", "15m", 12, with_meta=True)
    assert len(bars) == 12
    assert meta[base]["closed"] is False and meta[base]["source"] == "ws"
    oldest = min(meta)
    assert meta[oldest]["closed"] is True and meta[oldest]["source"] == "archive"
    store.close()


def test_bars_preserve_source_and_closed(tmp_path):
    store = KlineStore(tmp_path / "k.db")
    _seed(store)
    engine = MarketDataEngine(kline_db=store)
    out = asyncio.run(engine.bars(_Inst(), "15m", limit=12))
    assert len(out) == 12
    assert out[-1].closed is False, "形成中的那根不能标已收盘"
    assert out[-1].source == "ws", "来源必须来自库，不能写死 kline-local"
    assert out[0].closed is True and out[0].source == "archive"
    store.close()


def test_legacy_call_shape_still_works(tmp_path):
    """不带 with_meta 的调用方保持原契约（仍返回 12 列数组字典）。"""
    store = KlineStore(tmp_path / "k.db")
    _seed(store)
    bars = store.load_recent("BTCUSDT", "15m", 5)
    assert isinstance(bars, dict) and len(bars) == 5
    assert all(len(row) == 12 for row in bars.values())
    store.close()
