"""指标实时性：末根未收盘 K 线的 OHLCV 变化必须使结果缓存失效。"""

from __future__ import annotations

from dataclasses import replace

from app.indicators.engine import IndicatorEngine, IndicatorSpec
from app.indicators.types import Candle, SeriesIdentity

BASE_TS = 1_704_067_200_000
INTERVAL_MS = 900_000


def _identity() -> SeriesIdentity:
    return SeriesIdentity(
        exchange="binance",
        market_type="crypto_perp",
        instrument_id="BTCUSDT",
        timeframe="15m",
        data_source="binance-contract",
    )


def _candles(count: int = 30) -> list[Candle]:
    out: list[Candle] = []
    for i in range(count):
        close = 100.0 + i
        out.append(
            Candle(
                ts=BASE_TS + i * INTERVAL_MS,
                open=close - 0.5,
                high=close + 1.0,
                low=close - 1.5,
                close=close,
                volume=100.0 + i * 3.0,
            )
        )
    return out


def test_last_close_change_recomputes_cached_series() -> None:
    engine = IndicatorEngine()
    identity = _identity()
    specs = [IndicatorSpec("sma", {"period": 5})]
    candles = _candles()

    first = engine.series(identity, specs, candles)["sma:5"]
    cached = engine.series(identity, specs, candles)["sma:5"]
    assert cached.values == first.values
    assert engine.stats()["hits"] == 1

    changed = list(candles)
    changed[-1] = replace(candles[-1], close=candles[-1].close * 1.1)
    refreshed = engine.series(identity, specs, changed)["sma:5"]

    assert engine.stats()["misses"] == 2, "同长度同 ts 但 close 变化必须重算"
    assert refreshed.values[-1] != first.values[-1]
    expected = IndicatorEngine().series(identity, specs, changed)["sma:5"]
    assert refreshed.values == expected.values


def test_last_volume_change_recomputes_cached_series() -> None:
    engine = IndicatorEngine()
    identity = _identity()
    specs = [IndicatorSpec("rvol", {"period": 20})]
    candles = _candles()

    first = engine.series(identity, specs, candles)["rvol:20"]
    engine.series(identity, specs, candles)
    assert engine.stats()["hits"] == 1

    changed = list(candles)
    changed[-1] = replace(candles[-1], volume=candles[-1].volume * 2.0)
    refreshed = engine.series(identity, specs, changed)["rvol:20"]

    assert engine.stats()["misses"] == 2, "成交量变化必须重算 RVOL"
    assert refreshed.values[-1] != first.values[-1]
    expected = IndicatorEngine().series(identity, specs, changed)["rvol:20"]
    assert refreshed.values == expected.values


def test_last_high_low_change_recomputes_cached_series() -> None:
    engine = IndicatorEngine()
    identity = _identity()
    specs = [IndicatorSpec("atr", {"period": 14})]
    candles = _candles()

    first = engine.series(identity, specs, candles)["atr:14"]
    engine.series(identity, specs, candles)
    assert engine.stats()["hits"] == 1

    changed = list(candles)
    changed[-1] = replace(candles[-1], high=candles[-1].high + 12.0, low=candles[-1].low - 8.0)
    refreshed = engine.series(identity, specs, changed)["atr:14"]

    assert engine.stats()["misses"] == 2, "最高/最低价变化必须重算 ATR"
    assert refreshed.values[-1] != first.values[-1]
    expected = IndicatorEngine().series(identity, specs, changed)["atr:14"]
    assert refreshed.values == expected.values


def test_snapshot_uses_fresh_last_close_without_new_bar() -> None:
    engine = IndicatorEngine()
    identity = _identity()
    specs = [IndicatorSpec("ema", {"period": 9})]
    candles = _candles()

    before = engine.snapshot(identity, specs, candles)
    changed = list(candles)
    changed[-1] = replace(candles[-1], close=candles[-1].close * 0.9)
    after = engine.snapshot(identity, specs, changed)

    assert after["ts"] == before["ts"], "末根时间戳未变化"
    assert after["values"]["ema:9"]["value"] != before["values"]["ema:9"]["value"]


def test_empty_candles_version_is_stable() -> None:
    engine = IndicatorEngine()
    specs = [IndicatorSpec("sma", {"period": 5})]
    first = engine.series(_identity(), specs, [])
    second = engine.series(_identity(), specs, [])
    assert first["sma:5"].values == []
    assert second["sma:5"].values == []
    assert engine.stats()["hits"] == 1, "空序列的占位版本也必须可缓存"
