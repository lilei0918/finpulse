"""OKX 算法单的 reduceOnly 兼容性。

线上症状：在持仓里设 -3% 止损，交易所回
`51205 Reduce Only is not available.`
原因：OKX 的算法单（trigger / move_order_stop）在**双向持仓**下不接受 reduceOnly，
必须改用 posSide 指定平哪个方向；单向持仓下若账户是组合保证金等其他情况，
同样可能拒绝。这里锁住两条路径：按模式构造参数、被拒后自动去掉 reduceOnly 重试。
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.trading.adapters.ccxt_adapter import CcxtAdapter
from app.trading.models import (MarginMode, OrderIntent, OrderType, PositionSide,
                                Side, TimeInForce, dec)


def intent(side=Side.SELL, position_side=PositionSide.BOTH) -> OrderIntent:
    return OrderIntent("okx-demo", "okx", "BTC/USDT:USDT", side, OrderType.MARKET,
                       dec("1"), reference_price=dec("47000"),
                       margin_mode=MarginMode.CROSS, time_in_force=TimeInForce.GTC,
                       reduce_only=True, position_side=position_side,
                       client_order_id="cond-1")


def adapter() -> CcxtAdapter:
    a = CcxtAdapter.__new__(CcxtAdapter)
    a.account_id = "okx-demo"
    a.exchange = "okx"
    a.mode = "demo"
    a._secrets = {"apiKey": "k", "secret": "s", "password": "p"}
    a._trade_permission = True          # 已确认有交易权限
    a._reconciled = True
    a._last_complete_sync = __import__("time").monotonic()
    return a


def test_single_side_mode_keeps_reduce_only():
    params = adapter().build_algo_params(intent(), "net")
    assert params["reduceOnly"] is True
    assert "positionSide" not in params


def test_hedge_mode_uses_position_side_and_drops_reduce_only():
    # 平多：side=sell + posSide=long，且不带 reduceOnly（OKX 在双向持仓下会拒）
    params = adapter().build_algo_params(intent(Side.SELL), "long_short")
    assert params["positionSide"] == "long"
    assert "reduceOnly" not in params

    # 平空：side=buy + posSide=short
    params = adapter().build_algo_params(intent(Side.BUY), "long_short")
    assert params["positionSide"] == "short"


@pytest.mark.asyncio
async def test_retry_without_reduce_only_on_51205():
    calls = []

    async def create_order(symbol, type_, side, amount, price, params):
        calls.append(dict(params))
        if "reduceOnly" in params:
            raise RuntimeError('okx {"code":"1","sCode":"51205","sMsg":"Reduce Only is not available."}')
        return {"id": "algo-1", "info": {"algoId": "algo-1"}}

    a = adapter()
    a.client = SimpleNamespace(create_order=create_order)
    result = await a.create_native_trigger(intent())
    assert result["id"] == "algo-1"
    assert len(calls) == 2, "应当只重试一次"
    assert calls[0]["reduceOnly"] is True
    assert "reduceOnly" not in calls[1]


@pytest.mark.asyncio
async def test_other_errors_are_not_retried():
    calls = []

    async def create_order(*_a, **_k):
        calls.append(1)
        raise RuntimeError('okx {"sCode":"51000","sMsg":"Parameter error"}')

    a = adapter()
    a.client = SimpleNamespace(create_order=create_order)
    with pytest.raises(RuntimeError):
        await a.create_native_trigger(intent())
    assert len(calls) == 1, "非 reduceOnly 的错误不能盲目重试（避免重复下单）"


@pytest.mark.asyncio
async def test_orphan_protection_canceled_when_position_gone(tmp_path):
    """仓位平掉后，还挂着的止损单必须被撤掉（否则触发会反手开仓）。"""
    import time as _time
    from app.trading.repository import TradingRepository
    from app.trading.service import TradingService

    repo = TradingRepository(tmp_path / "t.db")
    svc = TradingService(repo=repo)
    # 一条 5 分钟前创建、没有任何持仓的保护单
    repo.save_conditional({
        "id": "cond-orphan", "account_id": "okx-demo", "symbol": "BTC/USDT:USDT",
        "side": "sell", "qty": "1", "trigger_price": "47000", "trigger_direction": "below",
        "order_type": "market", "limit_price": None, "reduce_only": True,
        "status": "ARMED", "error": "", "created_at": int(_time.time() * 1000) - 300_000,
        "triggered_at": None, "native": 0, "algo_id": None, "kind": "trigger",
        "callback_ratio": None, "linked_local_id": None,
    })
    canceled = await svc.cancel_orphan_protection()
    assert canceled == 1
    assert repo.get_conditional("cond-orphan")["status"] == "CANCELED"
