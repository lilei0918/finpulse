from __future__ import annotations

from app.market_data.capabilities import CAPABILITY_MATRIX, capability_for, matrix_dicts


def test_matrix_has_required_venues():
    keys = {(c.exchange, c.market_type) for c in CAPABILITY_MATRIX}
    assert ("binance", "spot") in keys
    assert ("binance", "usdm_perp") in keys
    assert ("okx", "spot") not in keys
    assert ("okx", "okx_swap") not in keys


def test_binance_oi_is_sampled_not_streamed():
    cap = capability_for("binance", "usdm_perp")
    assert cap.rest_oi_history
    assert cap.oi_history_days == 30
    assert "5m" in cap.oi_intervals
    assert cap.liquidation_ws
    assert not cap.liquidation_history


def test_matrix_serialisation():
    rows = matrix_dicts()
    assert any(r["market_type"] == "usdm_perp" and r["oi"]["history"] for r in rows)
