"""FP 综合参考价测试。

规则：中位数 + 离群剔除 + 按有效来源数标可信度。
3 家=normal，2 家=degraded，1 家=single（不得称综合指数）。
"""
from __future__ import annotations

from app.market_data.composite import Component, compute


def _c(venue: str, price: float) -> Component:
    return Component(venue=venue, price=price)


def test_three_sources_is_normal_median():
    out = compute("BTC", [_c("binance", 48000), _c("okx", 48040), _c("hyperliquid", 48020)])
    assert out.state == "normal" and out.count == 3
    assert out.price == 48020, "中位数，不是均值"


def test_two_sources_is_degraded():
    out = compute("BTC", [_c("binance", 48000), _c("okx", 48040)])
    assert out.state == "degraded"
    assert out.price == 48020


def test_single_source_is_labelled_not_composite():
    out = compute("BTC", [_c("binance", 48000)])
    assert out.state == "single"
    assert "单一市场参考" in out.to_dict()["note"]


def test_outlier_is_rejected_not_averaged_in():
    """某家插针 20%：必须剔除，不能把中位数带偏。"""
    out = compute("BTC", [_c("binance", 48000), _c("okx", 48050),
                          _c("hyperliquid", 58000)])
    assert out.state == "degraded"
    assert out.price == 48025
    assert any(r["venue"] == "hyperliquid" for r in out.rejected)


def test_three_way_disagreement_falls_back_to_single():
    """三家互相差一个数量级：中位数自成一档，另两家被判离群。

    结果必须是 single（不能伪装成 normal 综合指数），且把离群明细列出来。
    """
    out = compute("BTC", [_c("a", 100), _c("b", 1000), _c("c", 2000)])
    assert out.state == "single"
    assert out.price == 1000
    assert len(out.rejected) == 2


def test_no_sources_is_unavailable():
    assert compute("BTC", []).state == "unavailable"
    assert compute("BTC", [_c("x", 0)]).state == "unavailable"


def test_dispersion_reported():
    out = compute("BTC", [_c("a", 100), _c("b", 101), _c("c", 102)])
    assert out.dispersion_bps is not None and out.dispersion_bps > 0
