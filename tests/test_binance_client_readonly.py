"""真实币安客户端必须始终保持正式网只读。"""

from __future__ import annotations

import pytest

from app.binance_client import BinanceClient, BinanceRealTradingDisabledError


def test_real_env_flag_cannot_enable_trading(monkeypatch):
    monkeypatch.setenv("BINANCE_REAL_TRADING", "true")
    monkeypatch.setenv("BINANCE_FUTURES_TESTNET", "false")
    client = BinanceClient("key", "secret", real_trading=True)
    assert client.real_trading is False
    assert client.mode_label == "real-readonly"
    with pytest.raises(BinanceRealTradingDisabledError):
        client._require_trading_allowed()


def test_testnet_is_separate_from_real_account():
    client = BinanceClient("key", "secret", testnet=True)
    assert client.mode_label == "testnet"
    client._require_trading_allowed()
