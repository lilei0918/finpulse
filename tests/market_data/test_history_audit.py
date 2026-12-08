from __future__ import annotations

from app.market_data.history import audit_kline_series, first_repair_gap

STEP = 300_000


def rows(*stamps):
    return {ts: [ts, 1, 2, 0.5, 1.5, 10, ts + STEP - 1, 20, 3, 4, 6, None]
            for ts in stamps}


def test_audit_finds_internal_gap_not_just_tail():
    data = rows(0, STEP, 6 * STEP, 7 * STEP)
    report = audit_kline_series("BTCUSDT", "5m", data, check_trailing=False)
    assert report["quality"] == "partial"
    assert report["missing_count"] == 4
    assert report["gaps"] == [[2 * STEP, 6 * STEP]]


def test_repair_gap_returns_first_interval():
    data = rows(0, STEP, 6 * STEP, 7 * STEP)
    assert first_repair_gap(data, "5m") == [2 * STEP, 6 * STEP]
    assert first_repair_gap(rows(0, STEP, 2 * STEP), "5m") is None
