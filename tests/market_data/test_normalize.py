from __future__ import annotations

import time

from app.market_data.model import Bar
from app.market_data.normalize import binance_bar, binance_funding, binance_oi, binance_ratio


def test_binance_bar_keeps_extra_columns():
    now = int(time.time() * 1000)
    row = [now - 300_000, "1", "3", "0.5", "2", "10", now + 1, "20", 7, "6", "12", "0"]
    bar = binance_bar(row, "5m")
    assert isinstance(bar, Bar)
    assert bar.ts == now - 300_000
    assert bar.quote_volume == 20
    assert bar.trades == 7
    assert bar.taker_buy_base == 6
    assert bar.closed is False
    assert bar.raw == row


def test_binance_oi_units_are_explicit():
    point = binance_oi({"timestamp": 1796685300000, "sumOpenInterest": "100",
                        "sumOpenInterestValue": "5000"}, "5m", contract_size=0.01)
    assert point.amount == 100
    assert point.amount_unit == "contracts"
    assert point.base_quantity == 1
    assert point.value == 5000
    assert point.native_sampling is True


def test_binance_ratio_taker_fields():
    point = binance_ratio({"timestamp": 1796685300000, "buySellRatio": "1.2",
                           "buyVol": "12", "sellVol": "10"}, "taker", "5m")
    assert point.kind == "taker"
    assert point.buy == 12
    assert point.sell == 10
    assert point.ratio == 1.2


def test_funding_seconds_are_normalised():
    point = binance_funding({"fundingTime": 1796601600000, "fundingRate": "0.0001"})
    assert point.ts == 1796601600000
    assert point.rate == 0.0001


def test_archive_microsecond_close_time_and_truncated_current_bar():
    start = 1796601600000
    row = [start * 1000, "1", "3", "0.5", "2", "10", (start + 60000) * 1000 - 1]
    assert binance_bar(row, "1m", now_ms=start + 60000).closed
    assert not binance_bar(row[:6], "1m", now_ms=start + 10).closed
