"""币安模拟交易接入的边界条件。

线上易错点都在这几条：
- Demo Mode 与 testnet 是两个环境，端点不能混用（混用会拿到与实盘不一致的报价）
- 模拟盘与实盘的密钥前缀必须分开（用错环境=真金白银）
- 币安盘口只接受固定档位，传 3 会直接 4021
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app.trading.adapters.ccxt_adapter import CcxtAdapter  # noqa: E402
from app.trading.service import TradingService  # noqa: E402


def test_demo_uses_documented_hosts_not_testnet():
    adapter = CcxtAdapter("binance-demo", "binance", mode="demo")
    urls = adapter.client.urls["api"]
    fapi = " ".join(str(v) for k, v in urls.items() if k.startswith("fapi"))
    assert "demo-fapi.binance.com" in fapi
    assert "testnet.binancefuture.com" not in fapi
    # 现货侧同样走 demo 域名
    assert "demo-api.binance.com" in str(urls.get("public", ""))


def test_testnet_mode_keeps_testnet_hosts():
    adapter = CcxtAdapter("binance-testnet", "binance", mode="testnet")
    urls = adapter.client.urls["api"]
    joined = " ".join(str(v) for k, v in urls.items() if k.startswith("fapi"))
    assert "testnet.binancefuture.com" in joined
    # 绝不能同时写着 demo 域名
    assert "demo-fapi.binance.com" not in joined


def test_default_account_is_binance_demo(monkeypatch):
    """用户要求：OMS 启动即币安模拟交易 —— 未设环境变量时默认账户必须是 binance-demo。"""
    for key in ("FINPULSE_TRADING_BINANCE_MODE", "TRADING_BINANCE_MODE"):
        monkeypatch.delenv(key, raising=False)
    specs = TradingService._default_account_specs(price_provider=object())
    by_id = {spec["account_id"]: spec for spec in specs}
    assert "binance-demo" in by_id, by_id.keys()
    assert by_id["binance-demo"]["mode"] == "demo"
    # 只读账户不应再出现
    assert "binance-readonly" not in by_id


def test_credential_prefix_is_per_account():
    assert TradingService._env_prefix("binance", "binance-demo") == "BINANCE_DEMO"
    assert TradingService._env_prefix("binance", "binance-testnet") == "BINANCE_TESTNET"
    # 实盘/只读仍用 BINANCE_*
    assert TradingService._env_prefix("binance", "binance-live") == "BINANCE"
    assert TradingService._env_prefix("okx", "okx-demo") == "OKX"


def test_binance_depth_limit_is_snapped():
    """币安只认 5/10/20/50/100/500/1000；传 3 会被拒（-4021）。"""
    adapter = CcxtAdapter("binance-demo", "binance", mode="demo")
    steps = adapter.BINANCE_DEPTH_STEPS
    for raw, want in ((3, 5), (7, 10), (15, 20), (40, 50), (900, 1000)):
        snapped = next((step for step in steps if step >= max(1, raw)), steps[-1])
        assert snapped == want, (raw, snapped)


def test_demo_account_cannot_be_live_mode():
    """守卫：binance-demo 只允许 demo 模式，避免把实盘账户伪装成模拟盘。"""
    try:
        CcxtAdapter("binance-demo", "binance", mode="live")
    except Exception as exc:  # noqa: BLE001
        assert "conflict" in str(exc) or "disabled" in str(exc)
    else:
        raise AssertionError("binance-demo 不应该接受 live 模式")


class _StubClient:
    """替代 ccxt 客户端：只回放我们需要的方法。"""

    # create_order 会校验 client.apiKey（真实 ccxt 客户端才有该属性）
    apiKey = "stub-key"

    def __init__(self, *, can_trade: bool = True, sapi_supported: bool = False):
        self.can_trade = can_trade
        self.sapi_supported = sapi_supported
        self.calls: list[str] = []

    async def fapiPrivateV2GetAccount(self):
        self.calls.append("fapi.v2.account")
        return {"canTrade": self.can_trade, "totalWalletBalance": "0.00000000"}

    async def sapiGetAccountApiRestrictions(self):
        self.calls.append("sapi.restrictions")
        if not self.sapi_supported:
            raise RuntimeError("NotSupported: binanceusdm does not have a testnet/sandbox URL for sapi")
        return {"enableFutures": True}


@pytest.mark.asyncio
async def test_demo_permission_uses_futures_account_not_spot_sapi():
    """币安 Demo 没有 sapi 端点：perm 判定必须走合约账户，否则账户永远是只读。

    这是接 Demo 时踩到的真实问题——`sapiGetAccountApiRestrictions` 在 demo 上抛
    NotSupported，`_trade_permission` 恒为 False，界面显示"可交易：否"。
    """
    import asyncio

    adapter = CcxtAdapter("binance-demo", "binance", mode="demo")
    stub = _StubClient(can_trade=True, sapi_supported=False)
    adapter.client = stub
    info = await adapter.fetch_permissions()
    assert adapter._trade_permission is True
    assert info.get("source") == "fapi.v2.account"
    assert "sapi.restrictions" not in stub.calls


@pytest.mark.asyncio
async def test_demo_permission_false_when_can_trade_false():
    import asyncio

    adapter = CcxtAdapter("binance-demo", "binance", mode="demo")
    adapter.client = _StubClient(can_trade=False)
    await adapter.fetch_permissions()
    assert adapter._trade_permission is False


class _FillClient(_StubClient):
    """create_order 不给 average，fetch_order 才有的场景（币安市价单就这样）。"""

    def __init__(self):
        super().__init__(can_trade=True)
        self.fetched = False

    async def create_order(self, symbol, type_, side, amount, price, params):
        return {"id": "28726713818", "symbol": symbol, "status": "closed",
                "filled": amount, "average": None, "price": None}

    async def fetch_order(self, order_id, symbol):
        self.fetched = True
        return {"id": order_id, "symbol": symbol, "status": "closed",
                "filled": 0.002, "average": 47882.2, "price": 47882.2}


@pytest.mark.asyncio
async def test_market_fill_backfills_average_price():
    """币安市价单 create 响应里 avgPrice 为 0，必须回查，否则界面显示"成交价 —"。"""
    from app.trading.adapters.ccxt_adapter import OrderIntent  # noqa: F401

    adapter = CcxtAdapter("binance-demo", "binance", mode="demo")
    stub = _FillClient()
    adapter.client = stub
    adapter._trade_permission = True
    adapter._last_complete_sync = __import__("time").monotonic()

    class _Intent:
        symbol = "BTC/USDT:USDT"
        order_type = type("T", (), {"value": "market"})()
        side = type("S", (), {"value": "buy"})()
        qty = 0.002
        price = None
        margin_mode = type("M", (), {"value": "cross"})()
        reduce_only = False
        time_in_force = type("F", (), {"value": "GTC"})()
        def ensure_client_id(self): return "fp-test"

    order = await adapter.create_order(_Intent())
    assert stub.fetched is True
    assert float(order["average"]) == 47882.2
