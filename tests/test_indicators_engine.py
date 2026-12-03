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
    QUALITY_OK,
    QUALITY_PARTIAL,
    QUALITY_UNSUPPORTED,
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


# ---------------------------------------------------------------- 数据版本 / 历史修正

def _long_candles(count: int = 480) -> list[Candle]:
    """用 fixture 数据生成 count 根连续 ts 的 K 线（默认覆盖 index=395）。"""
    base = _candles()
    rows = (list(base) * (count // len(base) + 1))[:count]
    return [
        Candle(ts=base[0].ts + i * 900_000, open=c.open, high=c.high, low=c.low,
               close=c.close, volume=c.volume)
        for i, c in enumerate(rows)
    ]


def test_cache_hit_when_history_unchanged():
    engine = IndicatorEngine()
    candles = _long_candles()
    spec = [IndicatorSpec("ema", {"period": 21})]
    engine.series(_identity(), spec, candles)
    engine.series(_identity(), spec, candles)
    third = engine.series(_identity(), spec, candles)
    assert engine.stats()["hits"] == 2, "历史未修正时应继续命中缓存"
    assert len(third["ema:21"].values) == len(candles)


def test_cache_invalidates_on_mid_history_correction():
    """修正 index=395 但根数/末根 OHLCV 不变时，必须重算而不是返回旧值。"""
    engine = IndicatorEngine()
    candles = _long_candles()
    spec = [IndicatorSpec("ema", {"period": 21})]
    first = engine.series(_identity(), spec, candles)["ema:21"]

    target = candles[395]
    corrected = list(candles)
    corrected[395] = Candle(
        ts=target.ts, open=target.open, high=target.high, low=target.low,
        close=target.close * 1.03, volume=target.volume,
    )
    # 旧 data_version 只看根数与末根，这两项都没变 —— 旧实现会命中旧结果。
    assert len(corrected) == len(candles)
    assert corrected[-1].same_bar(candles[-1])

    second = engine.series(_identity(), spec, corrected)["ema:21"]
    assert engine.stats()["misses"] == 2, "历史中段修正必须重算"
    assert second.values[-1] != first.values[-1], "修正后末值不得等于修正前旧值"

    fresh = IndicatorEngine().series(_identity(), spec, corrected)["ema:21"]
    assert second.values == fresh.values

    hits_before = engine.stats()["hits"]
    engine.series(_identity(), spec, corrected)
    assert engine.stats()["hits"] == hits_before + 1, "修正后的数据应重新命中缓存"


def test_cache_invalidates_on_taker_column_correction():
    """CVD 依赖 taker 列：OHLCV 不变、taker 中段修正也必须重算。"""
    engine = IndicatorEngine()
    candles = _long_candles(300)
    with_taker = [
        Candle(ts=c.ts, open=c.open, high=c.high, low=c.low, close=c.close,
               volume=c.volume, quote_volume=c.volume * c.close,
               taker_buy_base=c.volume * 0.4, taker_buy_quote=c.volume * c.close * 0.4)
        for c in candles
    ]
    spec = [IndicatorSpec("cvd", {})]
    first = engine.series(_identity(), spec, with_taker)["cvd"]
    fixed = list(with_taker)
    target = fixed[150]
    fixed[150] = Candle(
        ts=target.ts, open=target.open, high=target.high, low=target.low,
        close=target.close, volume=target.volume, quote_volume=target.quote_volume,
        taker_buy_base=target.taker_buy_base + 5.0,
        taker_buy_quote=target.taker_buy_quote + 5.0 * target.close,
    )
    assert len(fixed) == len(with_taker) and fixed[-1].same_bar(with_taker[-1])
    second = engine.series(_identity(), spec, fixed)["cvd"]
    assert engine.stats()["misses"] == 2, "taker 中段修正必须使缓存失效"
    assert second.values[-1] != first.values[-1]


# ---------------------------------------------------------------- quality 语义

def test_unsupported_capability_is_passed_through():
    engine = IndicatorEngine()
    candles = _candles()
    unsupported = engine.series(
        _identity(data_source="okx-swap"), [IndicatorSpec("cvd", {})], candles
    )["cvd"]
    assert unsupported.quality == QUALITY_UNSUPPORTED
    assert "主动买卖量" in unsupported.detail

    planned = engine.series(_identity(), [IndicatorSpec("oi", {})], candles)["oi"]
    assert planned.quality == QUALITY_UNSUPPORTED
    assert "尚未接入" in planned.detail


def test_all_null_values_upgrade_to_insufficient():
    engine = IndicatorEngine()
    result = engine.series(
        _identity(), [IndicatorSpec("vwap", {"mode": "anchored"})], _candles()
    )["vwap:anchored"]
    assert result.quality == QUALITY_INSUFFICIENT, "全 null 不得报 ok"
    assert "anchor_ts" in result.detail, "缺参必须可解释"
    assert all(value is None for value in result.values)


def test_partial_null_values_upgrade_to_partial():
    engine = IndicatorEngine()
    candles = _candles()
    anchor = candles[120].ts
    result = engine.series(
        _identity(), [IndicatorSpec("vwap", {"mode": "anchored", "anchor_ts": anchor})], candles
    )
    vwap = list(result.values())[0]
    assert vwap.quality == QUALITY_PARTIAL
    assert vwap.values[0] is None and vwap.values[120] is not None
    assert vwap.values[-1] is not None
    assert "部分值为空" in vwap.detail


def test_session_fallback_is_partial_with_detail():
    engine = IndicatorEngine()
    result = engine.series(
        _identity(), [IndicatorSpec("vwap", {"mode": "session"})], _candles()
    )["vwap:session"]
    assert result.quality == QUALITY_PARTIAL, "session 缺市场日历不得报 ok"
    assert "session_fallback" in result.detail


def test_sparse_structure_outputs_stay_ok():
    engine = IndicatorEngine()
    result = engine.series(
        _identity(), [IndicatorSpec("bos", {}), IndicatorSpec("fvg", {})], _candles()
    )
    assert result["bos"].quality == QUALITY_OK, "结构类稀疏输出不算 partial"
    assert result["fvg"].quality == QUALITY_OK
