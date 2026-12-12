"""交易规则（精度 / 最小名义 / 市价单上限）门禁。

这些规则全部来自交易所元数据，任何一条漏判都会变成交易所拒单：
- 精度错 → `-1013`
- 名义不足 → `-4164`
- 超过市价单上限 → `-4003`
用户看到的是英文错误码，而且订单已经发出去了。
"""
from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.trading.rules import TradingRules  # noqa: E402

# 取自币安 demo 的 BTCUSDT 真实结构
BTC_MARKET = {
    "symbol": "BTC/USDT:USDT",
    "active": True,
    "contractSize": 1.0,
    "precision": {"price": 0.1, "amount": 0.0001},
    "limits": {
        "amount": {"min": 0.0001, "max": 1000.0},
        "market": {"min": 0.0001, "max": 120.0},
        "price": {"min": 261.1, "max": 809484.0},
        "cost": {"min": 50.0, "max": None},
    },
}


def rules() -> TradingRules:
    return TradingRules.from_market(BTC_MARKET)


def test_parses_filters_from_market():
    r = rules()
    assert r.tick_size == Decimal("0.1")
    assert r.step_size == Decimal("0.0001")
    assert r.min_qty == Decimal("0.0001")
    assert r.market_max_qty == Decimal("120.0")
    assert r.min_notional == Decimal("50.0")


def test_rejects_bad_step():
    problems = rules().validate(qty=Decimal("0.00015"), price=None,
                                order_type="market", reference_price=Decimal("47850"))
    assert any("步进" in p for p in problems)
    # 建议值必须是 0.0001，而不是四舍五入到 0.0002
    assert any("0.0001" in p for p in problems)


def test_rejects_below_min_notional():
    problems = rules().validate(qty=Decimal("0.001"), price=None,
                                order_type="market", reference_price=Decimal("47850"))
    assert any("最小要求 50" in p for p in problems)
    # 至少需要 0.0011（50/47850 向上取整到步进），不能直接给 0.001
    assert any("0.0011" in p for p in problems)


def test_rejects_market_qty_over_lot_cap():
    problems = rules().validate(qty=Decimal("121"), price=None,
                                order_type="market", reference_price=Decimal("47850"))
    assert any("市价单单笔上限" in p for p in problems)


def test_limit_price_must_match_tick():
    problems = rules().validate(qty=Decimal("0.0025"), price=Decimal("47850.05"),
                                order_type="limit", reference_price=None)
    assert any("最小变动 0.1" in p for p in problems)


def test_market_order_must_not_carry_price():
    problems = rules().validate(qty=Decimal("0.002"), price=Decimal("47850"),
                                order_type="market", reference_price=Decimal("47850"))
    assert any("市价单不应携带委托价" in p for p in problems)


def test_valid_order_has_no_problems():
    assert rules().validate(qty=Decimal("0.002"), price=None,
                            order_type="market",
                            reference_price=Decimal("47850")) == []


def test_rounding_is_conservative():
    r = rules()
    assert r.round_qty(Decimal("0.00019")) == Decimal("0.0001")   # 向下，不多下
    assert r.round_qty(Decimal("0.00104"), mode="up") == Decimal("0.0011")
    assert r.round_price(Decimal("47850.06")) == Decimal("47850.1")


def test_missing_limits_do_not_block():
    """交易所没给某条限制时不得当 0 处理，否则会把合法订单全拦掉。"""
    r = TradingRules.from_market({"symbol": "X", "precision": {}, "limits": {}})
    assert r.validate(qty=Decimal("1"), price=None, order_type="market",
                      reference_price=Decimal("10")) == []
