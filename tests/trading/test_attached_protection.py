"""撤销条件单必须真的在交易所生效。

线上症状：FP 里点撤销止盈提示成功，OKX 网页上还在。
两个原因：
1) 下单时把 SL/TP 传给了交易所（attachAlgoOrds），OKX 另挂了一组；
   我们撤销的是自己那条本地条件单，交易所那组没人管；
2) OKX 撤单失败也返回 HTTP 200，只有 data[].sCode 非 0 才算失败，
   旧实现直接当成功。
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.trading.adapters.ccxt_adapter import CcxtAdapter
from app.trading.models import (AccountSnapshot, MarginMode, OrderState, OrderStatus,
                                OrderType, Side, TimeInForce, dec)
from app.trading.oms import OrderManager
from app.trading.repository import TradingRepository
from app.trading.risk import RiskEngine, RiskLimits
from app.trading.service import TradingService, TradingServiceError


def _adapter():
    a = CcxtAdapter.__new__(CcxtAdapter)
    a.account_id = "okx-demo"
    a.exchange = "okx"
    a.mode = "demo"
    a._trade_permission = True
    a._last_complete_sync = __import__("time").monotonic()
    return a


@pytest.mark.asyncio
async def test_cancel_native_algo_raises_when_okx_refuses():
    """OKX 返回 sCode!=0（撤单被拒）时必须抛错，不能标成功。"""
    from app.trading.adapters.base import AdapterError

    a = _adapter()

    class Client:
        apiKey = "k"

        async def privatePostTradeCancelAlgos(self, body):
            return {"code": "1", "data": [{"sCode": "51400", "sMsg": "Order does not exist"}]}

    a.client = Client()
    with pytest.raises(AdapterError) as info:
        await a.cancel_native_algo("BTC-USDT-SWAP", "123")
    assert "51400" in str(info.value)


@pytest.mark.asyncio
async def test_cancel_local_conditional_also_clears_exchange_attached_algo(tmp_path):
    """本地条件单撤销时，要顺带撤掉交易所上订单附带的止盈止损。"""
    repo = TradingRepository(tmp_path / "t.db")
    svc = TradingService(repo=repo)
    a = _adapter()
    calls = []

    class Adapter:
        account_id = "okx-demo"
        exchange = "okx"
        mode = "demo"

        async def cancel_order_attached_algo(self, symbol, exchange_order_id, kind):
            calls.append((symbol, exchange_order_id, kind))
            return "algo-1"

    svc.adapters["okx-demo"] = Adapter()
    repo.save_order(OrderState(
        local_id="ord-1", account_id="okx-demo", exchange="okx", symbol="BTC/USDT:USDT",
        client_order_id="c1", exchange_order_id="e1", side=Side.BUY,
        order_type=OrderType.MARKET, qty=dec("1"), price=None, status=OrderStatus.FILLED,
        margin_mode=MarginMode.CROSS, time_in_force=TimeInForce.GTC))
    repo.save_conditional({
        "id": "cond-tp", "account_id": "okx-demo", "symbol": "BTC/USDT:USDT",
        "side": "sell", "qty": "1", "trigger_price": "50000", "trigger_direction": "above",
        "order_type": "market", "limit_price": None, "reduce_only": True,
        "status": "ARMED", "error": "", "created_at": 1, "triggered_at": None,
        "native": 0, "algo_id": None, "kind": "trigger", "callback_ratio": None,
        "linked_local_id": "ord-1",
    })
    await svc.cancel_conditional("cond-tp")
    assert calls == [("BTC/USDT:USDT", "e1", "take")]
    assert repo.get_conditional("cond-tp")["status"] == "CANCELED"


@pytest.mark.asyncio
async def test_cancel_failure_keeps_conditional_armed(tmp_path):
    """交易所撤不掉时，本地状态必须保持 ARMED（否则又是"界面说撤了、实际还在"）。"""
    repo = TradingRepository(tmp_path / "t.db")
    svc = TradingService(repo=repo)

    class Adapter:
        account_id = "okx-demo"
        exchange = "okx"
        mode = "demo"

        async def cancel_order_attached_algo(self, *a):
            raise RuntimeError("51400: Order does not exist")

    svc.adapters["okx-demo"] = Adapter()
    repo.save_order(OrderState(
        local_id="ord-1", account_id="okx-demo", exchange="okx", symbol="BTC/USDT:USDT",
        client_order_id="c1", exchange_order_id="e1", side=Side.BUY,
        order_type=OrderType.MARKET, qty=dec("1"), price=None, status=OrderStatus.FILLED,
        margin_mode=MarginMode.CROSS, time_in_force=TimeInForce.GTC))
    repo.save_conditional({
        "id": "cond-x", "account_id": "okx-demo", "symbol": "BTC/USDT:USDT",
        "side": "sell", "qty": "1", "trigger_price": "50000", "trigger_direction": "above",
        "order_type": "market", "limit_price": None, "reduce_only": True,
        "status": "ARMED", "error": "", "created_at": 1, "triggered_at": None,
        "native": 0, "algo_id": None, "kind": "trigger", "callback_ratio": None,
        "linked_local_id": "ord-1",
    })
    with pytest.raises(TradingServiceError):
        await svc.cancel_conditional("cond-x")
    assert repo.get_conditional("cond-x")["status"] == "ARMED"


@pytest.mark.asyncio
async def test_create_order_no_longer_sends_stop_loss_params():
    """下单不得再把 SL/TP 传给交易所（否则生成 attachAlgoOrds 与我们的条件单并存）。"""
    from app.trading.models import OrderIntent

    a = _adapter()
    seen = {}

    class Client:
        apiKey = "k"

        async def create_order(self, symbol, type_, side, amount, price, params):
            seen.update(params)
            return {"id": "x", "symbol": symbol, "status": "open", "clientOrderId": params.get("clientOrderId")}

    a.client = Client()
    intent = OrderIntent("okx-demo", "okx", "BTC/USDT:USDT", Side.BUY, OrderType.LIMIT,
                         dec("1"), price=dec("43000"), leverage=dec("10"),
                         margin_mode=MarginMode.CROSS, time_in_force=TimeInForce.GTC,
                         stop_loss=dec("42000"), take_profit=dec("45000"))
    await a.create_order(intent)
    assert "stopLoss" not in seen and "takeProfit" not in seen
