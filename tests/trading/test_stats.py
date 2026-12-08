from decimal import Decimal

from app.trading.stats import max_drawdown, realized_pnl


def fill(side, qty, price, ts, fee="0"):
    return {"symbol": "BTC/USDT:USDT", "side": side, "qty": str(qty),
            "price": str(price), "contract_size": "1", "notional": "0",
            "fee": fee, "fee_currency": "USDT", "ts": ts}


def test_long_round_trip_pnl_and_fees():
    report = realized_pnl([fill("buy", 1, 100, 1, "0.5"),
                           fill("sell", 1, 110, 2, "0.5")])
    assert report["closed_trades"] == 1
    assert report["wins"] == 1
    assert Decimal(report["realized_pnl"]) == Decimal("9.0")
    assert Decimal(report["fees_usdt"]) == Decimal("1.0")


def test_short_round_trip_pnl():
    report = realized_pnl([fill("sell", 2, 100, 1),
                           fill("buy", 2, 90, 2)])
    assert Decimal(report["realized_pnl"]) == Decimal("20")
    assert report["win_rate"] == 1.0


def test_max_drawdown():
    assert max_drawdown([Decimal("100"), Decimal("120"), Decimal("90")]) == Decimal("-0.25")
    assert max_drawdown([Decimal("100"), Decimal("110")]) == Decimal("0")
