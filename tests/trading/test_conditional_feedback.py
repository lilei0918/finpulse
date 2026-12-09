"""条件单（止盈止损）必须把失败如实告诉调用方。

背景：交易所拒绝时后端曾把状态存成 UNKNOWN 就正常返回，前端拿不到 error，
于是提示「已设置」，用户以为挂上了止损，实际仓位是裸的。
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.trading.adapters.ccxt_adapter import CcxtAdapter
from app.trading.repository import TradingRepository
from app.trading.service import TradingService, TradingServiceError


class RejectingAdapter(CcxtAdapter):
    """继承真实适配器：服务端用 isinstance 判断是否支持原生条件单。"""

    """模拟交易所拒绝（例如 InvalidOrder）。"""

    account_id = "okx-demo"
    exchange = "okx"
    mode = "demo"
    read_only = False
    capabilities = {"native_trigger": True, "native_trailing": True}

    def __init__(self):
        pass

    async def load_markets(self):
        return {}

    async def fetch_account(self):
        from app.trading.models import AccountSnapshot
        return AccountSnapshot(account_id="okx-demo", exchange="okx", mode="demo",
                               total_equity=Decimal("100000"),
                               available_balance=Decimal("100000"))

    async def fetch_positions(self):
        from app.trading.models import PositionState
        return [PositionState(account_id="okx-demo", exchange="okx",
                              symbol="BTC/USDT:USDT", qty=Decimal("1"),
                              entry_price=Decimal("48000"), contract_size=Decimal("1"))]

    async def fetch_open_orders(self):
        return []

    def market(self, symbol):
        return {"contract": True, "contractSize": Decimal("1")}

    async def fetch_ticker(self, symbol):
        import time
        return {"last": "48000", "timestamp": int(time.time() * 1000)}

    async def set_leverage(self, symbol, leverage, margin_mode):
        return None

    async def create_native_trigger(self, intent):
        raise RuntimeError("InvalidOrder: 51000 参数错误")

    async def create_native_trailing(self, intent, ratio):
        raise RuntimeError("InvalidOrder: trailing")


@pytest.mark.asyncio
async def test_exchange_rejection_raises_instead_of_silent_unknown(tmp_path):
    svc = TradingService(repo=TradingRepository(tmp_path / "t.db"))
    # 默认限额下 48000 的名义会被风控拦掉，这里放宽到只为验证「交易所拒绝」这条路径
    svc.risk.limits.max_order_notional = Decimal("1000000")
    svc.risk.limits.max_position_notional = Decimal("10000000")
    svc.register_adapter(RejectingAdapter())
    with pytest.raises(TradingServiceError) as exc:
        await svc.create_conditional({
            "account_id": "okx-demo", "symbol": "BTC/USDT:USDT", "side": "sell",
            "type": "market", "qty": "1", "trigger_price": "47000",
            "direction": "below", "reduce_only": False, "leverage": "10",
            "margin_mode": "cross", "native": True, "kind": "trigger",
        })
    assert "交易所拒绝该条件单" in str(exc.value)
    assert "InvalidOrder" in str(exc.value)

    # 失败的行仍然要留在库里（可对账），但状态绝不能是 ARMED
    rows = svc.repo.list_conditionals(account_id="okx-demo")
    assert rows, "失败的条件单也要留痕"
    assert all(r["status"] != "ARMED" for r in rows)
    assert any(r["error"] for r in rows), "要记录交易所的错误原因"
