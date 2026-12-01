"""引擎缓存、共享实例、能力判定与 checkpoint 修正。"""

from __future__ import annotations

import json
import os

import pytest

from app.indicators.cache import IndicatorPool
from app.indicators.engine import IndicatorEngine, IndicatorSpec
from app.indicators.registry import capability
from app.indicators.trend import EMA
from app.indicators.types import (
    CAP_INSUFFICIENT,
    CAP_NOT_IMPLEMENTED,
    CAP_PARTIAL,
    CAP_SUPPORTED,
    CAP_UNSUPPORTED,
    QUALITY_INSUFFICIENT,
    Candle,
    SeriesIdentity,
)

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "indicator_golden.json")


def _candles(name: str = "trend_up") -> list[Candle]:
    with open(FIXTURE, encoding="utf-8") as fh:
        payload = json.load(fh)
    case = next(c for c in payload["cases"] if c["name"] == name)
    return [
        Candle(ts=int(r[0]), open=float(r[1]), high=float(r[2]), low=float(r[3]),
               close=float(r[4]), volume=float(r[5]))
        for r in case["candles"]
    ]


def _identity(**over) -> SeriesIdentity:
    base = dict(
        exchange="binance",
        market_type="crypto_perp",
        instrument_id="BTCUSDT",
        timeframe="15m",
        data_source="binance-contract",
    )
    base.update(over)
    return SeriesIdentity(**base)


def test_series_labels_and_quality():
    engine = IndicatorEngine()
    result = engine.series(
        _identity(),
        [IndicatorSpec("ema", {"period": 9}), IndicatorSpec("rsi", {"period": 14})],
        _candles(),
    )
    assert set(result) == {"ema:9", "rsi:14"}
    assert result["ema:9"].quality == "ok"
    assert len(result["ema:9"].values) == 240
    assert result["ema:9"].version == 1


def test_result_cache_hits_and_invalidates_on_new_data():
    engine = IndicatorEngine()
    candles = _candles()
    spec = [IndicatorSpec("ema", {"period": 21})]
    engine.series(_identity(), spec, candles)
    engine.series(_identity(), spec, candles)
    assert engine.stats()["hits"] == 1

    engine.series(_identity(), spec, candles[:-1])
    assert engine.stats()["misses"] == 2, "数据长度变化必须重算"


def test_identity_separates_sources():
    engine = IndicatorEngine()
    candles = _candles()
    spec = [IndicatorSpec("ema", {"period": 21})]
    engine.series(_identity(), spec, candles)
    engine.series(_identity(data_source="okx-swap"), spec, candles)
    assert engine.stats()["misses"] == 2, "不同数据源不得共用缓存"


def test_invalidate_by_identity():
    engine = IndicatorEngine()
    candles = _candles()
    engine.series(_identity(), [IndicatorSpec("sma", {"period": 20})], candles)
    engine.series(_identity(instrument_id="ETHUSDT"), [IndicatorSpec("sma", {"period": 20})], candles)
    assert engine.invalidate(_identity()) == 1


def test_snapshot_shape():
    engine = IndicatorEngine()
    snap = engine.snapshot(_identity(), [IndicatorSpec("ema", {"period": 9})], _candles())
    assert snap["identity"]["instrument_id"] == "BTCUSDT"
    assert snap["values"]["ema:9"]["quality"] == "ok"
    assert isinstance(snap["values"]["ema:9"]["value"], float)


def test_insufficient_history_quality():
    engine = IndicatorEngine()
    result = engine.series(
        _identity(), [IndicatorSpec("sma", {"period": 200})], _candles("short")
    )
    assert result["sma:200"].quality == QUALITY_INSUFFICIENT
    assert all(v is None for v in result["sma:200"].values)


def test_capability_matrix():
    assert capability("sma", "crypto_perp", "binance-contract")[0] == CAP_SUPPORTED
    assert capability("oi", "crypto_perp", "binance-contract")[0] == CAP_NOT_IMPLEMENTED
    assert capability("oi", "us_stock", "yahoo")[0] == CAP_UNSUPPORTED
    assert capability("cvd", "crypto_perp", "okx-swap")[0] == CAP_UNSUPPORTED
    assert capability("vwap", "us_stock", "yahoo")[0] == CAP_PARTIAL
    assert capability("vwap", "tradfi_perp", "binance-contract")[0] == CAP_PARTIAL
    status, _ = capability("sma", "crypto_perp", "binance-contract", available_bars=10, min_bars=20)
    assert status == CAP_INSUFFICIENT


def test_pool_refcount_protects_shared_instance():
    pool = IndicatorPool(max_entries=1)
    key = ("k",)
    pool.acquire(key, lambda: EMA(9))
    pool.acquire(key, lambda: EMA(9))  # refs = 2
    pool.release(key)                  # refs = 1
    pool.acquire(("other",), lambda: EMA(9))
    assert pool.get(key) is not None, "仍有引用时不得淘汰"

    pool.release(("other",))
    pool.release(key)                  # refs = 0，可淘汰
    pool.acquire(("third",), lambda: EMA(9))
    assert pool.get(key) is None, "引用归零后应可被 LRU 淘汰"
    assert len(pool) == 1


def test_checkpoint_replay_matches_full_recompute():
    candles = _candles()
    long = candles * 3  # 720 根，触发 checkpoint
    shifted = [
        Candle(ts=candles[0].ts + i * 900_000, open=c.open, high=c.high, low=c.low,
               close=c.close, volume=c.volume)
        for i, c in enumerate(long)
    ]
    indicator = EMA(21)
    indicator.warmup(shifted)
    assert indicator._checkpoints, "长序列应产生 checkpoint"

    target = shifted[400]
    modified = list(shifted)
    modified[400] = Candle(ts=target.ts, open=target.open, high=target.high,
                           low=target.low, close=target.close * 1.05, volume=target.volume)
    indicator.apply_correction(modified, 400)

    expected = EMA(21).warmup(modified)
    for a, e in zip(indicator.get_series(), expected):
        if e is None:
            assert a is None
        else:
            assert abs(a - e) <= 1e-9 + 1e-12 * abs(e)
