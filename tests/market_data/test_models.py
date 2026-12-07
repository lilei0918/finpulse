from __future__ import annotations

import pytest

from app.market_data.model import (
    Bar, OpenInterestPoint, gaps_in_bars, oi_change, utc_ms,
)


@pytest.mark.parametrize("raw,expected", [
    (1796685600, 1796685600000),
    (1796685600000, 1796685600000),
    (1796685600000000, 1796685600000),
    (1796685600000000000, 1796685600000),
])
def test_timestamp_units(raw, expected):
    assert utc_ms(raw) == expected


def test_timestamp_rejects_missing_or_invalid():
    with pytest.raises(ValueError):
        utc_ms(None)
    with pytest.raises(ValueError):
        utc_ms("bad")
    with pytest.raises(ValueError):
        utc_ms(0)


def bars(*ts):
    return [Bar(ts=t, open=1, high=2, low=0.5, close=1.5, volume=10) for t in ts]


def test_gaps_do_not_fill_bars():
    assert gaps_in_bars(bars(0, 300_000, 900_000), 300_000) == [(600_000, 600_000)]
    assert gaps_in_bars(bars(0, 300_000, 600_000), 300_000) == []


def test_oi_change_breaks_on_missing_sample():
    points = [
        OpenInterestPoint(ts=0, amount=100),
        OpenInterestPoint(ts=300_000, amount=110),
        OpenInterestPoint(ts=900_000, amount=130),  # 600k missing
        OpenInterestPoint(ts=1_200_000, amount=125),
    ]
    changes = oi_change(points, interval_ms=300_000)
    assert [c["ts"] for c in changes] == [300_000, 1_200_000]
    assert changes[0]["change"] == 10
    assert changes[1]["change"] == -5


def test_oi_no_zero_fill():
    points = [OpenInterestPoint(ts=0, amount=None), OpenInterestPoint(ts=300_000, amount=110)]
    assert oi_change(points, interval_ms=300_000) == []
