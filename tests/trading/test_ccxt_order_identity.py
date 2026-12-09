from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.trading.adapters.ccxt_adapter import CcxtAdapter
from app.trading.adapters.base import AdapterError
from app.trading.models import OrderIntent, OrderType, Side, TimeInForce, dec


@pytest.mark.asyncio
async def test_verified_permissions_and_stable_exchange_identity(monkeypatch):
    client = SimpleNamespace(apiKey="mock", set_sandbox_mode=lambda _: None,
                             privateGetAccountConfig=AsyncMock(return_value={"data": [{"perm": "read,trade"}]}),
                             create_order=AsyncMock(), fetch_order=AsyncMock())
    monkeypatch.setattr(CcxtAdapter, "_make_client", staticmethod(lambda *_: client))
    adapter = CcxtAdapter("okx-demo", "okx")
    assert adapter.read_only
    await adapter.fetch_permissions()
    assert not adapter.read_only
    assert not adapter.can_submit
    adapter.record_reconciliation(True)
    assert adapter.can_submit
    intent = OrderIntent("okx-demo", "okx", "BTC/USDT:USDT", Side.BUY, OrderType.LIMIT,
                         dec("1"), price=dec("100"), client_order_id="ui-click-1")
    await adapter.create_order(intent)
    key = client.create_order.await_args.args[-1]["clientOrderId"]
    assert key.isalnum() and len(key) == 32
    client.fetch_order.return_value = {"clientOrderId": key, "id": "ex1", "symbol": intent.symbol}
    await adapter.fetch_by_client_id("ui-click-1", intent.symbol)
    client.fetch_order.assert_awaited_once_with(None, intent.symbol, {"clientOrderId": key})
    client.privateGetAccountConfig.side_effect = TimeoutError()
    await adapter.fetch_permissions()
    assert adapter.read_only
    with pytest.raises(AdapterError):
        CcxtAdapter("binance-readonly", "binance", allow_live=True)


@pytest.mark.asyncio
async def test_okx_limit_ioc_sends_ioc_ordtype_with_price(monkeypatch):
    """IOC 限价单必须带 px 且 ordType=ioc —— 这是「点一下就按当前盘口成交」的唯一可靠方式。

    GTC 限价单在价格跑掉时会留在盘口，用户以为平了其实没成交；IOC 由交易所把
    未成交部分直接撤销，不会留下幽灵挂单。
    """
    import ccxt.async_support as ccxt

    client = ccxt.okx()
    symbol = "BTC/USDT:USDT"
    client.set_markets([dict(id="BTC-USDT-SWAP", symbol=symbol, type="swap", swap=True,
                             contract=True, linear=True, spot=False, future=False, option=False,
                             base="BTC", quote="USDT", settle="USDT", contractSize=0.01,
                             precision={"amount": 1, "price": 0.1})])
    client.apiKey = "mock-key"
    monkeypatch.setattr(CcxtAdapter, "_make_client", staticmethod(lambda *_: client))
    adapter = CcxtAdapter("okx-demo", "okx")
    client.privateGetAccountConfig = AsyncMock(return_value={"data": [{"perm": "trade"}]})
    await adapter.fetch_permissions()
    adapter.record_reconciliation(True)
    client.create_order = AsyncMock(side_effect=client.create_order_request)

    def intent(tif):
        return OrderIntent("okx-demo", "okx", symbol, Side.BUY, OrderType.LIMIT,
                           dec("1"), price=dec("47205.8"), time_in_force=tif,
                           client_order_id=f"ui-{tif.value}")

    ioc = await adapter.create_order(intent(TimeInForce.IOC))
    gtc = await adapter.create_order(intent(TimeInForce.GTC))
    assert ioc["ordType"] == "ioc"
    assert float(ioc["px"]) == pytest.approx(47205.8)
    assert ioc["sz"] == "1"
    assert gtc["ordType"] == "limit"
    assert float(gtc["px"]) == pytest.approx(47205.8)
    await adapter.close()


@pytest.mark.asyncio
async def test_okx_native_orders_build_expected_wire_fields(monkeypatch):
    import ccxt.async_support as ccxt

    client = ccxt.okx()
    symbol = "BTC/USDT:USDT"
    client.set_markets([dict(id="BTC-USDT-SWAP", symbol=symbol, type="swap", swap=True,
                             contract=True, linear=True, spot=False, future=False, option=False,
                             base="BTC", quote="USDT", settle="USDT", contractSize=0.01,
                             precision={"amount": 1, "price": 0.1})])
    monkeypatch.setattr(CcxtAdapter, "_make_client", staticmethod(lambda *_: client))
    adapter = CcxtAdapter("okx-demo", "okx")
    client.privateGetAccountConfig = AsyncMock(return_value={"data": [{"perm": "trade"}]})
    await adapter.fetch_permissions()
    adapter.record_reconciliation(True)
    client.create_order = AsyncMock(side_effect=client.create_order_request)
    req = OrderIntent("okx-demo", "okx", symbol, Side.SELL, OrderType.MARKET,
                      dec("1"), reference_price=dec("99"), client_order_id="demo")
    trigger = await adapter.create_native_trigger(req)
    trailing = await adapter.create_native_trailing(req, 0.05)
    assert (trigger["ordType"], trigger["triggerPx"], str(trigger["orderPx"])) == ("trigger", "99", "-1")
    assert (trailing["ordType"], trailing["callbackRatio"]) == ("move_order_stop", "0.05")
    assert trigger["algoClOrdId"] == trailing["algoClOrdId"] == adapter.exchange_client_id("okx-demo", "demo")
    await adapter.close()
