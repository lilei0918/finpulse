from decimal import Decimal

from app.trading.margin import aggregate_maintenance, margin_ratio


def test_aggregate_maintenance_uses_tiers():
    positions = [{"symbol": "BTC", "qty": "1", "mark_price": "100"}]
    tiers = {"BTC": [{"minSz": "0", "maxSz": "10", "mmr": "0.1"}]}
    out = aggregate_maintenance(positions, tiers, {"BTC": Decimal("100")})
    assert out["maintenance_margin"] == Decimal("10")
    assert out["complete"] is True
    assert margin_ratio(out["maintenance_margin"], Decimal("1000")) == Decimal("0.01")


def test_missing_tier_is_partial():
    positions = [{"symbol": "ETH", "qty": "1", "mark_price": "100"}]
    out = aggregate_maintenance(positions, {}, {"ETH": Decimal("100")})
    assert out["complete"] is False
    assert out["missing"] == ["ETH"]
