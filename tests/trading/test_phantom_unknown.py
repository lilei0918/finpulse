"""幽灵 UNKNOWN 订单必须能收敛，否则会永久锁死下单。

线上实测链路（2026-12-09 12:29–12:30，okx-demo）：

1. DOGE 下单 → ccxt 抛通用 `ExchangeError`（OKX 业务错误码 51008 类）
2. 我们把它当成「状态未知」→ UNKNOWN，且没有 exchange_order_id
3. 对账按 client id 查不到（订单确实不存在）→ 记 unresolved
4. `record_reconciliation(False)` → `can_submit=False`
5. 之后每一笔开仓在 set_leverage 处被自己拦住 → "set leverage failed: SubmitRejected"

结果：一笔从来没进过交易所的单，让整个账户永久不能开仓，界面上还只显示一个类名。
"""
from __future__ import annotations

import time
from decimal import Decimal

import ccxt
import pytest

from app.trading.adapters.ccxt_adapter import CcxtAdapter
from app.trading.models import (AccountSnapshot, OrderState, OrderStatus,
                               OrderType, Side, dec)
from app.trading.oms import OrderManager
from app.trading.reconciliation import PHANTOM_GRACE_MS, ReconciliationEngine
from app.trading.repository import TradingRepository
from app.trading.risk import RiskEngine, RiskLimits


class NotFoundAdapter:
    """交易所明确没有这笔单。"""

    account_id = "a1"
    exchange = "okx"
    mode = "demo"

    async def fetch_account(self):
        return AccountSnapshot(account_id="a1", exchange="okx", mode="demo",
                               total_equity=dec("1000"), available_balance=dec("1000"))

    async def fetch_open_orders(self, symbol=None):
        return []

    async def fetch_by_client_id(self, client_id, symbol):
        raise ccxt.OrderNotFound("okx {\"code\":\"51603\",\"msg\":\"Order does not exist\"}")

    async def fetch_order(self, exchange_id, symbol=None):
        raise ccxt.OrderNotFound("Order does not exist")

    async def cancel_order(self, *args, **kwargs):
        raise ccxt.OrderNotFound("Order does not exist")

    async def close(self):
        pass


def _phantom(repo: TradingRepository, age_ms: int) -> OrderState:
    created = int(time.time() * 1000) - age_ms
    order = OrderState(local_id="phantom1", account_id="a1", exchange="okx",
                       symbol="DOGE/USDT:USDT", client_order_id="c-doge",
                       side=Side.BUY, order_type=OrderType.LIMIT,
                       qty=Decimal("2578"), price=Decimal("0.04817"),
                       status=OrderStatus.UNKNOWN)
    order.created_at = created
    repo.save_order(order)
    repo.add_event(order.local_id, None, OrderStatus.UNKNOWN.value, reason="ExchangeError")
    return order


@pytest.mark.asyncio
async def test_reconcile_expires_phantom_and_recovers_quality(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    _phantom(repo, PHANTOM_GRACE_MS + 30_000)
    engine = ReconciliationEngine(repo, {"a1": NotFoundAdapter()},
                                  RiskEngine(RiskLimits(max_daily_loss=Decimal("1e9"))))
    report = await engine.reconcile_account("a1")
    assert report["quality"] == "ok", report
    assert report["expired_phantom"] == 1
    assert report["unresolved"] == []
    assert repo.get_order("phantom1").status == OrderStatus.EXPIRED
    repo.close()


@pytest.mark.asyncio
async def test_grace_window_protects_in_flight_submission(tmp_path):
    """刚提交不久的单不能判死：请求可能还在路上。"""
    repo = TradingRepository(tmp_path / "t.db")
    _phantom(repo, 5_000)
    engine = ReconciliationEngine(repo, {"a1": NotFoundAdapter()},
                                  RiskEngine(RiskLimits(max_daily_loss=Decimal("1e9"))))
    report = await engine.reconcile_account("a1")
    assert report["expired_phantom"] == 0
    assert repo.get_order("phantom1").status == OrderStatus.UNKNOWN
    assert report["quality"] == "partial"
    repo.close()


@pytest.mark.asyncio
async def test_cancel_phantom_resolves_instead_of_staying_unknown(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    _phantom(repo, PHANTOM_GRACE_MS + 30_000)
    manager = OrderManager(repo, NotFoundAdapter(),
                           RiskEngine(RiskLimits(max_daily_loss=Decimal("1e9"))))
    order = await manager.cancel("phantom1")
    assert order.status == OrderStatus.EXPIRED
    repo.close()


def test_exchange_business_error_is_rejected_not_unknown():
    """OKX 业务错误码必须判「明确拒绝」，不能进 UNKNOWN。"""
    exc = ccxt.ExchangeError(
        'okx {"code":"51008","data":[],"msg":"Order failed. Insufficient USDT margin in account"}')
    assert CcxtAdapter.is_definitive_rejection(exc) is True
    detail = CcxtAdapter.describe_error(exc)
    assert "51008" in detail and "Insufficient" in detail


def test_network_timeout_stays_unknown():
    assert CcxtAdapter.is_definitive_rejection(ccxt.RequestTimeout("timeout")) is False


@pytest.mark.asyncio
async def test_locked_reconciliation_says_why(tmp_path, monkeypatch):
    """被对账闸门拦住时，消息必须说明原因，而不是只抛一个类名。"""
    client = type("C", (), {})()
    adapter = CcxtAdapter("a1", "okx")
    adapter.client = client
    adapter._trade_permission = True
    adapter._last_complete_sync = None  # 未对账
    intent = type("I", (), {"symbol": "BTC/USDT:USDT", "leverage": Decimal("30"),
                            "margin_mode": type("M", (), {"value": "cross"})})()
    with pytest.raises(Exception) as excinfo:
        await adapter.set_leverage("BTC/USDT:USDT", Decimal("30"), "cross")
    assert "对账未确认" in str(excinfo.value)


class NoClientIdAdapter:
    """paper 这类没有 client id 查询通道的适配器。"""

    account_id = "p1"
    exchange = "paper"
    mode = "paper"

    async def fetch_account(self):
        return AccountSnapshot(account_id="p1", exchange="paper", mode="paper",
                               total_equity=dec("1000"), available_balance=dec("1000"))

    async def fetch_open_orders(self, symbol=None):
        return []

    async def close(self):
        pass


@pytest.mark.asyncio
async def test_paper_phantom_without_client_id_channel_also_expires(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    created = int(time.time() * 1000) - PHANTOM_GRACE_MS - 30_000
    order = OrderState(local_id="p-phantom", account_id="p1", exchange="paper",
                       symbol="BTC/USDT:USDT", client_order_id="c1",
                       side=Side.BUY, order_type=OrderType.LIMIT,
                       qty=Decimal("1"), price=Decimal("100"),
                       status=OrderStatus.UNKNOWN)
    order.created_at = created
    repo.save_order(order)
    engine = ReconciliationEngine(repo, {"p1": NoClientIdAdapter()},
                                  RiskEngine(RiskLimits(max_daily_loss=Decimal("1e9"))))
    report = await engine.reconcile_account("p1")
    assert report["quality"] == "ok"
    assert repo.get_order("p-phantom").status == OrderStatus.EXPIRED
    repo.close()
