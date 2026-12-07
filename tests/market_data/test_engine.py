from __future__ import annotations

import pytest

from app.market_data.engine import compare_bars
from app.market_data.model import Bar, OpenInterestPoint


def test_compare_bars_detects_field_difference():
    v1 = [Bar(ts=0, open=1, high=2, low=0.5, close=1.5, volume=10)]
    v2 = [Bar(ts=0, open=1, high=2, low=0.5, close=1.6, volume=10)]
    diff = compare_bars(v1, v2, symbol="BTCUSDT", interval="5m")
    assert diff.mismatched == 1
    assert diff.first_mismatch["fields"]["close"] == [1.5, 1.6]
    assert diff.quality == "diff"


def test_compare_bars_accepts_identical_and_missing():
    a = [Bar(ts=0, open=1, high=2, low=0.5, close=1.5, volume=10)]
    diff = compare_bars(a, a, symbol="BTCUSDT", interval="5m")
    assert diff.mismatched == 0 and diff.quality == "ok"
    diff2 = compare_bars(a, [], symbol="BTCUSDT", interval="5m")
    assert diff2.only_v1 == 1 and diff2.quality == "diff"
