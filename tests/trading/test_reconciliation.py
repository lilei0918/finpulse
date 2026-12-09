from __future__ import annotations

from decimal import Decimal

import pytest

from app.trading.models import (AccountSnapshot, OrderState, OrderStatus,
                                OrderType, Side, dec)
from app.trading.reconciliation import ReconciliationEngine
from app.trading.repository import TradingRepository
from app.trading.risk import RiskEngine, RiskLimits


class FakeAdapter:
    account_id = "a1"
    exchange = "okx"
    mode = "demo"

    def __init__(self):
        self.orders = {
            "ex1": {"id": "ex1", "status": "open", "symbol": "BTC/USDT:USDT",
                    "side": "buy", "type": "limit", "amount": "1",
                    "price": "100", "filled": "0"},
            "ex2": {"id": "ex2", "status": "open", "symbol": "ETH/USDT:USDT",
                    "side": "sell", "type": "limit", "amount": "2",
                    "price": "200", "filled": "0"},
        }

    async def fetch_account(self):
        return AccountSnapshot(account_id="a1", exchange="okx", mode="demo",
                               total_equity=dec("1000"),
                               available_balance=dec("1000"))

    async def fetch_positions(self):
        return []

    async def fetch_open_orders(self, symbol=None):
        return list(self.orders.values())

    async def fetch_order(self, exchange_id, symbol=None):
        return self.orders[exchange_id]

    async def cancel_order(self, *args, **kwargs):
        return {}

    async def close(self):
        pass


@pytest.mark.asyncio
async def test_reconcile_updates_local_and_imports_external(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    local = OrderState(local_id="local1", account_id="a1", exchange="okx",
                       symbol="BTC/USDT:USDT", client_order_id="c1",
                       exchange_order_id="ex1", side=Side.BUY,
                       order_type=OrderType.LIMIT, qty=Decimal("1"),
                       price=Decimal("100"), status=OrderStatus.ACKNOWLEDGED)
    repo.save_order(local)
    engine = ReconciliationEngine(
        repo, {"a1": FakeAdapter()},
        RiskEngine(RiskLimits(max_order_notional=Decimal("10000"))))
    report = await engine.reconcile_account("a1")
    assert report["quality"] == "ok"
    assert report["imported_external"] == 1
    updated = repo.get_order("local1")
    assert updated.status == OrderStatus.OPEN
    external = repo.list_orders(account_id="a1")
    assert any(o.strategy_tag == "external" and o.exchange_order_id == "ex2"
               for o in external)
    assert repo.health()["counts"]["orders"] == 2
    repo.close()


@pytest.mark.asyncio
async def test_unknown_after_restart_recovers_by_client_id(tmp_path):
    repo = TradingRepository(tmp_path / "trading.db")
    order = OrderState(local_id="o1", account_id="a1", exchange="okx", symbol="BTC/USDT:USDT",
                       client_order_id="stable", side=Side.BUY, order_type=OrderType.LIMIT,
                       qty=dec("1"), price=dec("1"), status=OrderStatus.UNKNOWN)
    repo.save_order(order)
    repo.close()
    repo = TradingRepository(tmp_path / "trading.db")

    class Accepted(FakeAdapter):
        async def fetch_by_client_id(self, client_id, symbol):
            assert (client_id, symbol) == ("stable", order.symbol)
            return self.orders["ex1"]

    report = await ReconciliationEngine(repo, {"a1": Accepted()}, RiskEngine(RiskLimits())).reconcile_account("a1")
    assert repo.get_order("o1").exchange_order_id == "ex1"
    assert report["resolved"] == 1 and report["imported_external"] == 1
    repo.close()


def test_position_snapshot_rollback_and_delta(tmp_path):
    import sqlite3
    from app.trading.models import PositionState

    repo = TradingRepository(tmp_path / "positions.db")
    btc = PositionState(account_id="a1", exchange="okx", symbol="BTC", qty=dec("1"), entry_price=dec("10"))
    eth = PositionState(account_id="a1", exchange="okx", symbol="ETH", qty=dec("2"), entry_price=dec("20"))
    repo.save_positions("a1", "okx", [btc, eth])
    with pytest.raises(sqlite3.IntegrityError):
        repo.save_positions("a1", "okx", [btc, btc])
    assert len(repo.list_positions("a1")) == 2
    repo.save_positions("a1", "okx", [], updated_symbols={"BTC"})
    assert [r["symbol"] for r in repo.list_positions("a1")] == ["ETH"]
    repo.close()
