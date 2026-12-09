"""「修改止损」必须是替换，不是追加。

线上症状：下单默认 -10% 止损，手动改成 -0.5% 后，OKX 网页上出现两条
（一条计划委托、一条止损）。两个独立原因：
1) attach_protection 只按 linked_local_id 去重，手动建的那条没有该字段，
   下一轮循环又把订单原来的 -10% 挂回来；
2) 前端先撤旧再建新，撤单失败被静默吞掉，于是新旧并存。
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.trading.repository import TradingRepository
from app.trading.service import TradingService


def cond(cid, trigger, direction="below", status="ARMED", side="sell", symbol="BTC/USDT:USDT"):
    return {
        "id": cid, "account_id": "okx-demo", "symbol": symbol, "side": side,
        "qty": "1", "trigger_price": trigger, "trigger_direction": direction,
        "order_type": "market", "limit_price": None, "reduce_only": True,
        "status": status, "error": "", "created_at": 1, "triggered_at": None,
        "native": 0, "algo_id": None, "kind": "trigger",
        "callback_ratio": None, "linked_local_id": None,
    }


@pytest.mark.asyncio
async def test_replace_cancels_same_kind_only(tmp_path):
    """替换只撤同类：多头止损(direction=below) 不能顺手把止盈(above)也删了。"""
    repo = TradingRepository(tmp_path / "t.db")
    svc = TradingService(repo=repo)
    repo.save_conditional(cond("cond-old-sl", "47000", direction="below"))
    repo.save_conditional(cond("cond-tp", "50000", direction="above"))

    canceled = await svc._cancel_same_kind("okx-demo", "BTC/USDT:USDT", "sell", "below", True)
    assert canceled == 1
    assert repo.get_conditional("cond-old-sl")["status"] == "CANCELED"
    assert repo.get_conditional("cond-tp")["status"] == "ARMED", "止盈不能被误删"


@pytest.mark.asyncio
async def test_attach_protection_does_not_recreate_after_manual_change(tmp_path):
    """手动改过止损后，attach_protection 不能再把订单原来的 -10% 挂回来。"""
    from app.trading.models import (MarginMode, OrderState, OrderStatus, OrderType,
                                    Side, TimeInForce, dec)

    repo = TradingRepository(tmp_path / "t.db")
    svc = TradingService(repo=repo)
    order = OrderState(
        local_id="ord-1", account_id="okx-demo", exchange="okx",
        symbol="BTC/USDT:USDT", client_order_id="c1", exchange_order_id="e1",
        side=Side.BUY, order_type=OrderType.MARKET, qty=dec("1"),
        price=dec("48000"), status=OrderStatus.FILLED, filled_qty=dec("1"),
        avg_price=dec("48000"), stop_loss=dec("43200"), take_profit=None,
        margin_mode=MarginMode.CROSS, time_in_force=TimeInForce.GTC,
    )
    repo.save_order(order)
    # 用户手动改成的 -0.5% 止损（没有 linked_local_id）已经挂在交易所上
    repo.save_conditional(cond("cond-manual", "47760", direction="below"))

    class Adapter:
        account_id = "okx-demo"; exchange = "okx"; mode = "demo"
        capabilities = {"native_trigger": False}
        async def load_markets(self): return {}

    svc.adapters["okx-demo"] = Adapter()
    created = await svc.attach_protection()
    assert created == 0, "已经有一条止损了，不该再挂 -10%"
    armed = [c for c in repo.list_conditionals(account_id="okx-demo")
             if c["status"] == "ARMED"]
    assert len(armed) == 1 and armed[0]["id"] == "cond-manual"
