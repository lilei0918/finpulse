from __future__ import annotations

from app.market_data.health import bars_health, oi_health
from app.market_data.model import Bar


def test_oi_health_reports_gap_and_no_fill():
    rows = [{"ts": 0, "amount": 1}, {"ts": 300_000, "amount": 2}, {"ts": 900_000, "amount": 3}]
    report = oi_health(rows, "5m", now_ms=900_000)
    assert report["gap_count"] == 1
    assert report["gaps"][0]["missing"] == 1
    assert report["count"] == 3
    assert report["quality"] == "partial"


def test_oi_health_flags_stale():
    report = oi_health([{"ts": 0, "amount": 1}], "5m", now_ms=3_600_000)
    assert report["stale"] is True


def test_bars_health_marks_synthetic():
    bars = [Bar(ts=0, open=1, high=2, low=0.5, close=1.5, volume=1, synthetic=True)]
    assert bars_health(bars, "5m", now_ms=0)["synthetic"] is True
