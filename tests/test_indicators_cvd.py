"""CVD 指标测试。"""

from app.indicators.cvd import CVD
from app.indicators.types import Candle


def _candle(taker_buy_base: float | None, volume: float = 100.0, ts: int = 0) -> Candle:
    return Candle(
        ts=ts, open=1, high=1, low=1, close=1, volume=volume,
        quote_volume=None, taker_buy_base=taker_buy_base, taker_buy_quote=None,
    )


def test_cvd_accumulates_delta():
    candles = [
        _candle(70, 100),   # delta = +40
        _candle(30, 100),   # delta = -40 → 0
        _candle(80, 100),   # delta = +60 → 60
    ]
    values = CVD("base").warmup(candles)
    assert values == [40.0, 0.0, 60.0]


def test_cvd_quote_basis():
    candles = [
        Candle(ts=0, open=1, high=1, low=1, close=1, volume=1,
               quote_volume=1000, taker_buy_base=None, taker_buy_quote=700),
        Candle(ts=1, open=1, high=1, low=1, close=1, volume=1,
               quote_volume=1000, taker_buy_base=None, taker_buy_quote=400),
    ]
    values = CVD("quote").warmup(candles)
    # 累计：+400，然后 +400-1000=-200，累计到 200
    assert values == [400.0, 200.0]


def test_cvd_null_on_missing_taker_data():
    candles = [
        _candle(None, 100),
        _candle(50, 100),
    ]
    values = CVD("base").warmup(candles)
    assert values[0] is None
    assert values[1] == 0.0


def test_cvd_incremental_and_correction():
    cvd = CVD("base")
    c1 = _candle(60, 100, ts=0)  # delta +20
    c2 = _candle(70, 100, ts=1)  # delta +40 → 60
    c3 = _candle(50, 100, ts=2)  # delta 0 → 60
    cvd.update(c1)
    cvd.update(c2)
    assert cvd.get_series() == [20.0, 60.0]
    # 修正 c2
    c2b = _candle(80, 100, ts=1)  # delta +60 → 80
    cvd.apply_correction([c1, c2b, c3], 1)
    assert cvd.get_series() == [20.0, 80.0, 80.0]
