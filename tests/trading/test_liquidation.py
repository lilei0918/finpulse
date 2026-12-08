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


def test_cross_liquidation_formula():
    from app.trading.liquidation import estimate_cross_liquidation
    price = estimate_cross_liquidation(Decimal("100"), Decimal("1"),
                                       Decimal("50"), "buy", Decimal("0.1"))
    assert price == Decimal("55.55555555555555555555555556")
    short = estimate_cross_liquidation(Decimal("100"), Decimal("1"),
                                       Decimal("50"), "sell", Decimal("0.1"))
    assert short == Decimal("136.3636363636363636363636364")
    assert estimate_cross_liquidation(Decimal("100"), Decimal("1"),
                                      Decimal("200"), "buy", Decimal("0.1")) is None


def test_cross_portfolio_shock_holds_other_maintenance():
    from app.trading.liquidation import estimate_cross_portfolio_shock
    long = estimate_cross_portfolio_shock(Decimal("100"), Decimal("1"),
                                          Decimal("50"), Decimal("10"), Decimal("0.1"))
    assert long == Decimal("66.66666666666666666666666667")
    short = estimate_cross_portfolio_shock(Decimal("100"), Decimal("-1"),
                                           Decimal("50"), Decimal("10"), Decimal("0.1"))
    assert short == Decimal("127.2727272727272727272727273")
