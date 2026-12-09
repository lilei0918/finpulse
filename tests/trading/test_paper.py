from __future__ import annotations

from decimal import Decimal

import pytest

from app.trading.adapters.paper import PaperAdapter
from app.trading.models import (MarginMode, OrderIntent, OrderType, Side,
                                TimeInForce)
from app.trading.repository import TradingRepository


def intent(side, qty, price=None, order_type=OrderType.MARKET):
    return OrderIntent(account_id="paper", exchange="paper", symbol="BTC/USDT:USDT",
                       side=side, order_type=order_type, qty=Decimal(qty),
                       price=None if price is None else Decimal(price),
                       margin_mode=MarginMode.CROSS, time_in_force=TimeInForce.GTC)


@pytest.mark.asyncio
async def test_paper_market_round_trip_and_persistence(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    mark = {"price": Decimal("100")}
    adapter = PaperAdapter(repo, lambda symbol: (mark["price"], 1),
                           initial_balance=Decimal("100000"))
    await adapter.create_order(intent(Side.BUY, "1"))
    positions = await adapter.fetch_positions()
    assert positions[0].qty == Decimal("1")
    account = await adapter.fetch_account()
    assert account.total_equity > 0
    mark["price"] = Decimal("110")
    await adapter.create_order(intent(Side.SELL, "1"))
    account = await adapter.fetch_account()
    # 10 gross profit minus 0.05 + 0.055 fees
    assert account.wallet_balance == Decimal("100009.895")
    assert len(await adapter.fetch_my_trades()) == 2
    await adapter.close()
    reloaded = PaperAdapter(repo, lambda symbol: (Decimal("100"), 1),
                            initial_balance=Decimal("100000"))
    assert (await reloaded.fetch_positions()) == []
    assert (await reloaded.fetch_my_trades())[0]["side"] == "buy"
    repo.close()


@pytest.mark.asyncio
async def test_paper_limit_waits_then_polls(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    adapter = PaperAdapter(repo, lambda symbol: (Decimal("100"), 1))
    raw = await adapter.create_order(intent(Side.BUY, "1", "90", OrderType.LIMIT))
    assert raw["status"] == "open"
    assert len(await adapter.fetch_open_orders()) == 1
    assert await adapter.poll_fills() == 0
    adapter.price_provider = lambda symbol: (Decimal("89"), 2)
    assert await adapter.poll_fills() == 1
    assert await adapter.fetch_open_orders() == []
    assert (await adapter.fetch_positions())[0].qty == Decimal("1")
    repo.close()


@pytest.mark.asyncio
async def test_local_conditional_triggers_paper_order(tmp_path):
    from app.trading.service import TradingService
    repo = TradingRepository(tmp_path / "t.db")
    price = Decimal("100")
    now_ms = int(__import__("time").time() * 1000)
    svc = TradingService(repo=repo, price_provider=lambda symbol: (price, now_ms))
    paper = PaperAdapter(repo, lambda symbol: (price, now_ms))
    svc.register_adapter(paper)
    row = await svc.create_conditional({
        "account_id": "paper", "symbol": "BTC/USDT:USDT", "side": "buy",
        "type": "market", "qty": "1", "trigger_price": "1", "direction": "above",
    })
    assert row["status"] == "ARMED"
    assert await svc.check_conditionals() == 1
    assert svc.conditionals("paper")[0]["status"] == "TRIGGERED"
    assert (await paper.fetch_positions())[0].qty == Decimal("1")
    repo.close()


@pytest.mark.asyncio
async def test_partial_close_paper_position(tmp_path):
    from app.trading.service import TradingService
    repo = TradingRepository(tmp_path / "t.db")
    price = Decimal("100")
    now_ms = int(__import__("time").time() * 1000)
    svc = TradingService(repo=repo, price_provider=lambda symbol: (price, now_ms))
    svc.register_adapter(PaperAdapter(repo, lambda symbol: (price, now_ms)))
    await svc.submit({"account_id": "paper", "symbol": "BTC/USDT:USDT",
                      "side": "buy", "type": "market", "qty": "2", "leverage": "1"})
    result = await svc.close_position({"account_id": "paper",
                                       "symbol": "BTC/USDT:USDT", "qty": "1"})
    assert result["order"]["status"] == "FILLED"
    assert (await svc.positions("paper"))[0]["qty"] == "1"
    repo.close()


@pytest.mark.asyncio
async def test_duplicate_inflight_order_is_blocked(tmp_path):
    from app.trading.service import TradingService, TradingServiceError
    repo = TradingRepository(tmp_path / "t.db")
    price = Decimal("100")
    now_ms = int(__import__("time").time() * 1000)
    svc = TradingService(repo=repo, price_provider=lambda symbol: (price, now_ms))
    svc.register_adapter(PaperAdapter(repo, lambda symbol: (price, now_ms)))
    payload = {"account_id": "paper", "symbol": "BTC/USDT:USDT", "side": "buy",
               "type": "limit", "qty": "1", "price": "1", "leverage": "1"}
    await svc.submit(payload)
    with pytest.raises(TradingServiceError, match="duplicate"):
        await svc.submit(payload)
    repo.close()


@pytest.mark.asyncio
async def test_local_conditional_risk_rejection_marks_failed(tmp_path):
    from app.trading.service import TradingService
    from app.trading.risk import RiskLimits
    repo = TradingRepository(tmp_path / "t.db")
    price = Decimal("100")
    now_ms = int(__import__("time").time() * 1000)
    svc = TradingService(repo=repo, limits=RiskLimits(emergency_stop=True),
                         price_provider=lambda symbol: (price, now_ms))
    svc.register_adapter(PaperAdapter(repo, lambda symbol: (price, now_ms)))
    await svc.create_conditional({
        "account_id": "paper", "symbol": "BTC/USDT:USDT", "side": "buy",
        "type": "market", "qty": "1", "trigger_price": "1", "direction": "above",
    })
    await svc.check_conditionals()
    row = svc.conditionals("paper")[0]
    assert row["status"] == "FAILED"
    assert "REJECTED" in row["error"]
    repo.close()


@pytest.mark.asyncio
async def test_resting_reduce_only_cannot_reverse_position(tmp_path):
    repo = TradingRepository(tmp_path / "paper.db")
    adapter = PaperAdapter(repo, lambda _: (Decimal("100"), 1))
    await adapter.create_order(intent(Side.BUY, "2"))
    stop = intent(Side.SELL, "2", "105", OrderType.LIMIT)
    stop.reduce_only = True
    raw = await adapter.create_order(stop)
    await adapter.create_order(intent(Side.SELL, "1"))
    adapter.price_provider = lambda _: (Decimal("106"), 2)
    await adapter.poll_fills()
    assert await adapter.fetch_positions() == []
    assert raw["filled"] == "1" and raw["status"] == "canceled"
    repo.close()
