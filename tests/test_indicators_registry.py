"""指标注册表构建与能力判定测试。"""

import pytest

from app.indicators.registry import REGISTRY, RegistryEntry, capability
from app.indicators.vwap import VWAP


def test_vwap_registry_build_default_params():
    """VWAP 使用默认参数时应成功构建，market 为空字符串不再导致 ValueError。"""
    entry = REGISTRY["vwap"]
    assert isinstance(entry, RegistryEntry)
    indicator = entry.build({})
    assert isinstance(indicator, VWAP)
    assert indicator.mode == "day_utc"
    assert indicator.market is None


def test_vwap_registry_build_with_market():
    """显式指定市场日历时应正确传递。"""
    entry = REGISTRY["vwap"]
    indicator = entry.build({"mode": "session", "market": "us"})
    assert indicator.mode == "session"
    assert indicator.market == "us"


def test_registry_capability_supported():
    status, _reason = capability("sma", "crypto_perp", "binance-contract")
    assert status == "SUPPORTED"


def test_registry_capability_unsupported_for_stocks():
    status, _reason = capability("cvd", "us_stock", "yahoo")
    assert status == "UNSUPPORTED"


def test_registry_capability_cvd_supported_on_binance():
    status, reason = capability("cvd", "crypto_perp", "binance-contract")
    assert status == "SUPPORTED"
    assert reason == ""


def test_registry_payload_has_no_duplicate_names():
    from app.indicators.registry import registry_payload, PLANNED

    assert "cvd" not in PLANNED
    names = [item["name"] for item in registry_payload()]
    assert len(names) == len(set(names))
