from decimal import Decimal

from app.trading.liquidation import estimate_isolated_liquidation, pick_tier


def test_isolated_long_liquidation_formula():
    price = estimate_isolated_liquidation(Decimal("40000"), Decimal("1"),
                                          Decimal("0.01"), Decimal("10"),
                                          "buy", Decimal("0.004"))
    assert price == Decimal("36144.57831325301204819277108")


def test_isolated_short_liquidation_above_entry():
    price = estimate_isolated_liquidation(Decimal("40000"), Decimal("1"),
                                          Decimal("0.01"), Decimal("10"),
                                          "sell", Decimal("0.004"))
    assert price > Decimal("40000")


def test_pick_tier_by_contract_size():
    tiers = [{"minSz": "0", "maxSz": "10", "mmr": "0.004"},
             {"minSz": "10.01", "maxSz": "20", "mmr": "0.005"}]
    assert pick_tier(tiers, Decimal("5"))["mmr"] == "0.004"
    assert pick_tier(tiers, Decimal("15"))["mmr"] == "0.005"
    assert pick_tier(tiers, Decimal("25")) is None
