"""跨交易所合约映射表测试。

核心约束（来自官方接口实测）：
- OKX BTC-USDT-SWAP 1 张 = 0.01 BTC；Binance BTCUSDT 1 张 = 1 BTC → 差 100 倍
- Hyperliquid 以 USD 计价、USDC 结算 → 与 USDT 合约"可比较但不等同"
"""
from __future__ import annotations

from app.market_data.instruments_map import (
    InstrumentMap,
    compare,
    comparable_price,
)


def _map() -> InstrumentMap:
    return InstrumentMap.from_snapshot()


def test_snapshot_covers_all_three_venues():
    m = _map()
    report = m.coverage(["BTC", "ETH", "SOL", "HYPE"])
    assert all(row["complete"] for row in report), report
    for row in report:
        assert row["missing"] == []


def test_contract_size_differs_between_binance_and_okx():
    m = _map()
    bn = m.get("BTC", "binance_usdm")
    okx = m.get("BTC", "okx_swap")
    assert bn.contract_size == 1.0
    assert okx.contract_size == 0.01
    # 100 张 OKX = 1 BTC = 1 张 Binance
    assert okx.to_base_qty(100) == bn.to_base_qty(1)


def test_quantity_conversion_is_the_only_correct_comparison():
    m = _map()
    okx = m.get("ETH", "okx_swap")
    assert okx.to_base_qty(10) == 1.0          # 10 张 × 0.1 ETH
    assert okx.to_contracts(1.0) == 10.0
    assert okx.notional(10, 2000) == 2000.0


def test_compare_flags_settlement_and_size_differences():
    m = _map()
    eq = compare(m.get("BTC", "binance_usdm"), m.get("BTC", "okx_swap"))
    assert eq.same_base and eq.comparable
    assert eq.contract_size_ratio == 100.0
    assert any("面值不同" in r for r in eq.reasons)
    assert not eq.identical


def test_hyperliquid_is_comparable_but_not_identical():
    m = _map()
    eq = compare(m.get("BTC", "binance_usdm"), m.get("BTC", "hyperliquid"))
    assert eq.comparable, "同为 BTC 永续，价格可比"
    assert not eq.same_settle, "USDT vs USDC 结算不同"
    assert any("结算资产不同" in r for r in eq.reasons)
    assert not eq.identical, "不得把 Hyperliquid 当成 Binance 合约"


def test_compare_rejects_different_assets():
    m = _map()
    eq = compare(m.get("BTC", "binance_usdm"), m.get("ETH", "binance_usdm"))
    assert not eq.same_base and not eq.comparable


def test_price_spread_in_bps():
    m = _map()
    bn, okx = m.get("BTC", "binance_usdm"), m.get("BTC", "okx_swap")
    assert comparable_price(bn, okx, 48000.0, 48048.0) == 10.0
    # 不可比的组合返回 None，不猜
    assert comparable_price(bn, m.get("ETH", "okx_swap"), 48000, 2000) is None


def test_unknown_base_has_no_coverage_and_no_guess():
    m = _map()
    report = m.coverage(["DOGE"])[0]
    assert report["venues"] == []
    assert report["complete"] is False
    assert m.get("DOGE", "okx_swap") is None
