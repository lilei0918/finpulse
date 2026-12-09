from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from app.trading.adapters.base import SubmitRejected, SubmitUnknown
from app.trading.models import (AccountSnapshot, Fill, MarginMode, OrderIntent,
                                OrderState, OrderStatus, OrderType, PositionSide,
                                PositionState, Side, TimeInForce, can_transition, dec)
from app.trading.oms import OrderManager
from app.trading.repository import TradingRepository
from app.trading.risk import RiskContext, RiskEngine, RiskLimits


def ctx(equity="1000", mode="demo"):
    acct = AccountSnapshot(account_id="a1", exchange="okx", mode=mode,
                           total_equity=dec(equity), available_balance=dec(equity))
    return RiskContext(account=acct, quote_price=Decimal("100"), quote_ts=None,
                       positions=[])


def intent(**overrides):
    base = dict(account_id="a1", exchange="okx", symbol="BTC/USDT:USDT",
                side=Side.BUY, order_type=OrderType.LIMIT, qty=Decimal("1"),
                price=Decimal("100"), leverage=Decimal("10"),
                margin_mode=MarginMode.CROSS, position_side=PositionSide.BOTH,
                time_in_force=TimeInForce.GTC)
    base.update(overrides)
    return OrderIntent(**base)


class FakeAdapter:
    account_id = "a1"
    exchange = "okx"
    mode = "demo"

    def __init__(self, behavior="open"):
        self.behavior = behavior
        self.calls = []

    async def create_order(self, order_intent):
        self.calls.append(order_intent)
        if self.behavior == "timeout":
            await asyncio.sleep(3600)
        if self.behavior == "reject":
            raise SubmitRejected("bad order")
        if self.behavior == "unknown":
            raise SubmitUnknown("network ambiguous")
        return {"id": "ex-1", "status": "open", "filled": "0",
                "average": None, "symbol": order_intent.symbol}

    async def fetch_order(self, exchange_order_id, symbol=None):
        return {"id": exchange_order_id, "status": "closed", "filled": "1",
                "average": "100", "symbol": symbol}

    async def cancel_order(self, exchange_order_id, symbol=None):
        return {"id": exchange_order_id, "status": "canceled", "filled": "0"}

    async def fetch_account(self):
        return ctx().account

    async def fetch_positions(self):
        return []

    async def fetch_open_orders(self, symbol=None):
        return []

    async def close(self):
        pass


def test_state_machine_rejects_illegal_edges():
    assert can_transition(OrderStatus.CREATED, OrderStatus.VALIDATING)
    assert can_transition(OrderStatus.UNKNOWN, OrderStatus.FILLED)
    assert not can_transition(OrderStatus.FILLED, OrderStatus.OPEN)
    assert not can_transition(OrderStatus.REJECTED, OrderStatus.SUBMITTING)


def test_repository_order_fill_idempotency_and_health(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    order = OrderState(local_id="o1", account_id="a1", exchange="okx",
                       symbol="BTC/USDT:USDT", client_order_id="c1",
                       side=Side.BUY, order_type=OrderType.LIMIT,
                       qty=Decimal("1"), price=Decimal("100"))
    repo.save_order(order)
    assert repo.get_by_client_id("a1", "c1").local_id == "o1"
    fill = Fill(order_local_id="o1", exchange_fill_id="f1", qty=Decimal("0.5"),
                price=Decimal("100"))
    assert repo.add_fill(fill) is True
    assert repo.add_fill(fill) is False  # duplicate exchange fill
    assert len(repo.list_fills("o1")) == 1
    assert repo.health()["counts"]["orders"] == 1
    repo.close()


@pytest.mark.asyncio
async def test_oms_idempotent_submit_does_not_send_twice(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    adapter = FakeAdapter("open")
    om = OrderManager(repo, adapter, RiskEngine(RiskLimits(max_order_notional=Decimal("10000"))))
    req = intent(client_order_id="same-id")
    first = await om.submit(req, ctx())
    second = await om.submit(req, ctx())
    assert first.local_id == second.local_id
    assert len(adapter.calls) == 1


@pytest.mark.asyncio
async def test_oms_timeout_is_unknown_and_not_retried(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    adapter = FakeAdapter("timeout")
    om = OrderManager(repo, adapter, RiskEngine(RiskLimits(max_order_notional=Decimal("10000"))))
    req = intent(client_order_id="unknown-1")
    # Make the OMS timeout short for the test.
    import app.trading.oms as oms_mod
    old = oms_mod.asyncio.wait_for
    async def fast_wait(coro, timeout):
        return await old(coro, timeout=0.01)
    oms_mod.asyncio.wait_for = fast_wait
    try:
        order = await om.submit(req, ctx())
    finally:
        oms_mod.asyncio.wait_for = old
    assert order.status == OrderStatus.UNKNOWN
    assert len(adapter.calls) == 1
    again = await om.submit(intent(client_order_id="unknown-1"), ctx())
    assert again.status == OrderStatus.UNKNOWN
    assert len(adapter.calls) == 1


@pytest.mark.asyncio
async def test_oms_rejects_when_risk_denies(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    adapter = FakeAdapter("open")
    om = OrderManager(repo, adapter, RiskEngine(RiskLimits(max_order_notional=Decimal("10"))))
    order = await om.submit(intent(), ctx())
    assert order.status == OrderStatus.REJECTED
    assert adapter.calls == []


def test_repository_filters_and_export(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    order = OrderState(local_id="o1", account_id="a1", exchange="okx",
                       symbol="BTC/USDT:USDT", client_order_id="c1",
                       side=Side.BUY, order_type=OrderType.LIMIT,
                       qty=Decimal("1"), price=Decimal("100"))
    repo.save_order(order)
    repo.add_fill(Fill(order_local_id="o1", exchange_fill_id="f1",
                       qty=Decimal("1"), price=Decimal("100"),
                       fee=Decimal("0.1"), fee_currency="USDT", ts=1234))
    assert len(repo.list_orders(symbol="BTC/USDT:USDT")) == 1
    assert repo.list_orders(symbol="ETH/USDT:USDT") == []
    fills = repo.list_account_fills("a1", symbol="BTC/USDT:USDT", since=1000, until=2000)
    assert len(fills) == 1 and fills[0]["exchange_fill_id"] == "f1"
    from app.trading.service import TradingService
    svc = TradingService(repo=repo)
    csv_text, media, name = svc.export("a1", kind="fills", fmt="csv")
    assert "exchange_fill_id" in csv_text and "f1" in csv_text
    assert media.startswith("text/csv") and name.endswith(".csv")
    json_text, _, _ = svc.export("a1", kind="orders", fmt="json")
    assert "o1" in json_text
    repo.close()


@pytest.mark.asyncio
async def test_oms_modify_updates_local_limit_price(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    adapter = FakeAdapter("open")
    async def edit_order(order, *, price, qty):
        return {"id": order.exchange_order_id, "status": "open", "price": str(price),
                "amount": str(qty), "filled": "0"}
    adapter.edit_order = edit_order
    om = OrderManager(repo, adapter, RiskEngine(RiskLimits(max_order_notional=Decimal("10000"))))
    created = await om.submit(intent(client_order_id="mod-1"), ctx())
    # bring the acknowledged order to OPEN before modifying
    created.status = OrderStatus.OPEN
    repo.save_order(created)
    updated = await om.modify(created.local_id, price=Decimal("90"), qty=Decimal("1"))
    assert updated.price == Decimal("90")
    assert repo.get_order(created.local_id).price == Decimal("90")
    events = repo.list_events(created.local_id)
    assert any(e["reason"] == "modified" for e in events)


def test_risk_rejects_wrong_side_stop_and_take_profit():
    engine = RiskEngine(RiskLimits(max_order_notional=Decimal("10000")))
    bad_stop = intent(stop_loss=Decimal("110"))
    assert engine.check(bad_stop, ctx()).allowed is False
    assert engine.check(bad_stop, ctx()).rule == "stop_loss"
    good_stop = intent(stop_loss=Decimal("90"), take_profit=Decimal("120"))
    assert engine.check(good_stop, ctx()).allowed is True
    bad_tp = intent(take_profit=Decimal("90"))
    assert engine.check(bad_tp, ctx()).allowed is False
    assert engine.check(bad_tp, ctx()).rule == "take_profit"


def test_trade_note_roundtrip(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    repo.save_note("o1", note="review", reason="breakout", tags=["a", "b"],
                   screenshot="/tmp/x.png")
    note = repo.get_note("o1")
    assert note["note"] == "review" and note["tags"] == ["a", "b"]
    assert repo.list_notes()[0]["local_id"] == "o1"
    repo.close()


def test_tag_performance_attribution(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    order = OrderState(local_id="o1", account_id="a1", exchange="okx",
                       symbol="BTC/USDT:USDT", client_order_id="c1",
                       side=Side.BUY, order_type=OrderType.MARKET,
                       qty=Decimal("1"), price=Decimal("100"))
    repo.save_order(order)
    repo.add_fill(Fill(order_local_id="o1", exchange_fill_id="f1",
                       qty=Decimal("1"), price=Decimal("100"),
                       fee=Decimal("0.1"), fee_currency="USDT",
                       notional=Decimal("100")))
    repo.save_note("o1", note="breakout", tags=["trend", "btc"])
    from app.trading.service import TradingService
    svc = TradingService(repo=repo)
    report = svc.tag_performance("a1")
    tags = {row["tag"]: row for row in report["tags"]}
    assert tags["trend"]["fills"] == 1
    assert tags["btc"]["volume_usdt"] == "100"
    repo.close()


def test_fill_note_roundtrip_and_tag_attribution(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    buy = OrderState(local_id="b1", account_id="a1", exchange="okx",
                     symbol="BTC/USDT:USDT", client_order_id="cb",
                     side=Side.BUY, order_type=OrderType.MARKET,
                     qty=Decimal("1"), price=Decimal("100"))
    sell = OrderState(local_id="s1", account_id="a1", exchange="okx",
                      symbol="BTC/USDT:USDT", client_order_id="cs",
                      side=Side.SELL, order_type=OrderType.MARKET,
                      qty=Decimal("1"), price=Decimal("110"))
    repo.save_order(buy); repo.save_order(sell)
    repo.add_fill(Fill(order_local_id="b1", exchange_fill_id="fb", qty=Decimal("1"),
                       price=Decimal("100"), notional=Decimal("100"), fee_currency="USDT"))
    repo.add_fill(Fill(order_local_id="s1", exchange_fill_id="fs", qty=Decimal("1"),
                       price=Decimal("110"), notional=Decimal("110"), fee_currency="USDT"))
    repo.save_note("s1", note="exit", tags=["order-tag"])
    repo.save_fill_note("fs", note="exit leg", tags=["fill-tag"])
    from app.trading.service import TradingService
    svc = TradingService(repo=repo)
    tags = {row["tag"]: row for row in svc.tag_performance("a1")["tags"]}
    assert "fill-tag" in tags
    assert "order-tag" not in tags
    assert Decimal(tags["fill-tag"]["realized_pnl"]) > 0
    repo.close()


@pytest.mark.asyncio
async def test_external_fill_creates_local_order(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    from app.trading.service import TradingService
    svc = TradingService(repo=repo)

    class FakeAdapter:
        account_id = "a1"
        exchange = "okx"
        mode = "demo"
        read_only = False

        async def load_markets(self):
            return {}

        def market(self, symbol):
            return {"contractSize": "1"}

        async def fetch_my_trades(self, limit=100):
            return [{"id": "tf1", "order": "ex-fill-1", "symbol": "BTC/USDT:USDT",
                     "side": "buy", "amount": "1", "price": "100",
                     "fee": {"cost": "0.1", "currency": "USDT"}, "timestamp": 1234}]

    svc.register_adapter(FakeAdapter())
    written = await svc.sync_fills("a1")
    assert written == 1
    order = repo.get_by_exchange_id("a1", "ex-fill-1")
    assert order is not None and order.strategy_tag == "external"
    assert order.status == OrderStatus.FILLED
    assert repo.list_account_fills("a1")[0]["exchange_fill_id"] == "tf1"
    repo.close()


def test_risk_daily_loss_blocks_new_orders_in_live():
    """实盘：亏损触顶必须拦住开仓。"""
    engine = RiskEngine(RiskLimits(max_order_notional=Decimal("10000"),
                                   max_daily_loss=Decimal("500")))
    context = ctx(mode="live")
    context.realized_pnl_today = Decimal("-600")
    decision = engine.check(intent(), context)
    assert decision.allowed is False
    assert decision.rule == "daily_loss"


def test_risk_daily_loss_only_warns_in_simulated_accounts():
    """模拟盘：亏损触顶只提示，不限制开仓（用户明确要求）。"""
    engine = RiskEngine(RiskLimits(max_order_notional=Decimal("10000"),
                                   max_daily_loss=Decimal("500"),
                                   max_daily_loss_pct=Decimal("0")))
    for mode in ("demo", "paper", "testnet"):
        context = ctx(mode=mode)
        context.realized_pnl_today = Decimal("-600")
        decision = engine.check(intent(), context)
        assert decision.allowed is True, f"{mode} 不该拦开仓"
        assert decision.rule == "daily_loss_warn"
        assert decision.warnings, f"{mode} 必须给出提示"
        assert "不限制开仓" in decision.warnings[0]
        assert "500" in decision.warnings[0]


def test_risk_daily_loss_never_blocks_closing():
    """亏损时更要允许减仓：拦平仓只会把风险锁死在账户里。"""
    engine = RiskEngine(RiskLimits(max_order_notional=Decimal("10000"),
                                   max_daily_loss=Decimal("500")))
    for mode in ("live", "demo"):
        context = ctx(mode=mode)
        context.realized_pnl_today = Decimal("-600")
        context.positions = [PositionState(account_id="a1", exchange="okx",
                                           symbol="BTC/USDT:USDT", qty=Decimal("1"),
                                           entry_price=Decimal("100"),
                                           contract_size=Decimal("1"))]
        decision = engine.check(intent(side=Side.SELL, reduce_only=True), context)
        assert decision.allowed is True, f"{mode} 平仓被拦了"
        assert decision.rule != "daily_loss"


@pytest.mark.asyncio
async def test_portfolio_aggregates_accounts(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    from app.trading.service import TradingService
    svc = TradingService(repo=repo)

    class Fake:
        def __init__(self, aid, eq):
            self.account_id = aid
            self.exchange = "okx"
            self.mode = "demo"
            self.eq = eq
        async def fetch_account(self):
            return AccountSnapshot(account_id=self.account_id, exchange=self.exchange,
                                   mode=self.mode, total_equity=dec(self.eq),
                                   available_balance=dec(self.eq))
    svc.register_adapter(Fake("a1", "100"))
    svc.register_adapter(Fake("a2", "50"))
    out = await svc.portfolio()
    assert out["quality"] == "ok"
    assert out["totals"]["total_equity"] == "150"
    repo.close()



def test_emergency_stop_allows_reduce_only():
    engine = RiskEngine(RiskLimits(max_order_notional=Decimal("10000"),
                                   emergency_stop=True))
    assert engine.check(intent(), ctx()).rule == "emergency_stop"
    reduce_only = intent(reduce_only=True)
    context = ctx()
    assert engine.check(reduce_only, context).rule == "reduce_only"
    context.positions = [PositionState("a1", "okx", reduce_only.symbol, dec("-1"), dec("100"))]
    assert engine.check(reduce_only, context).allowed


def test_risk_position_notional_uses_contract_size():
    engine = RiskEngine(RiskLimits(max_order_notional=Decimal("1000"),
                                   max_position_notional=Decimal("150")))
    context = ctx()
    context.positions = [PositionState(account_id="a", exchange="okx",
                                       symbol="BTC/USDT:USDT", qty=Decimal("100"),
                                       entry_price=Decimal("100"),
                                       mark_price=Decimal("100"),
                                       contract_size=Decimal("0.01"))]
    decision = engine.check(intent(qty=Decimal("10"), price=Decimal("100")), context)
    assert decision.allowed is False
    assert decision.rule == "position_notional"


@pytest.mark.asyncio
async def test_leverage_set_after_risk_allowed(tmp_path):
    class LevAdapter(FakeAdapter):
        def __init__(self):
            super().__init__("ok")
            self.leverage_calls = []
            self.created = 0
        async def set_leverage(self, symbol, leverage, margin_mode="cross"):
            self.leverage_calls.append((symbol, leverage, margin_mode))
        async def create_order(self, intent):
            self.created += 1
            return {"id": "x1", "status": "open", "filled": "0"}
    repo = TradingRepository(tmp_path / "t.db")
    adapter = LevAdapter()
    om = OrderManager(repo, adapter, RiskEngine(RiskLimits(max_order_notional=Decimal("1000"))))
    order = await om.submit(intent(), ctx())
    assert order.status != OrderStatus.REJECTED
    assert adapter.leverage_calls
    assert adapter.created == 1
    repo.close()


@pytest.mark.asyncio
async def test_consistency_detects_exchange_only_order(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    from app.trading.service import TradingService

    class Fake:
        account_id = "a1"
        exchange = "okx"
        mode = "demo"
        read_only = False
        allow_live = False

        async def fetch_open_orders(self, symbol=None):
            return [{"id": "ex-only"}]

    svc = TradingService(repo=repo)
    svc.register_adapter(Fake())
    out = await svc.consistency("a1")
    assert out["consistent"] is False
    assert out["exchange_not_local"] == ["ex-only"]
    ready = await svc.live_readiness()
    assert ready["ready"] is False
    assert "live adapter not enabled" in ready["blockers"]
    repo.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("reply", "expected"), [
    ({"id": "ex-1"}, OrderStatus.CANCEL_PENDING),
    ({"id": "ex-1", "status": "closed", "filled": "1"}, OrderStatus.FILLED),
])
async def test_cancel_requires_exchange_confirmation(tmp_path, reply, expected):
    adapter = FakeAdapter()
    async def cancel(exchange_id, symbol):
        return reply
    adapter.cancel_order = cancel
    repo = TradingRepository(tmp_path / "orders.db")
    om = OrderManager(repo, adapter, RiskEngine(RiskLimits()))
    order = await om.submit(intent(), ctx())
    await om.cancel(order.local_id)
    assert repo.get_order(order.local_id).status == expected
    repo.close()


@pytest.mark.asyncio
async def test_partial_fills_persist_and_never_decrease(tmp_path):
    repo = TradingRepository(tmp_path / "orders.db")
    om = OrderManager(repo, FakeAdapter(), RiskEngine(RiskLimits()))
    order = await om.submit(intent(), ctx())
    for filled in ("0.2", "0.6", "0.3"):
        om.apply_exchange_order(order, {"status": "open", "filled": filled})
    assert repo.get_order(order.local_id).filled_qty == Decimal("0.6")
    repo.close()


def test_hedge_positions_persist_both_sides(tmp_path):
    repo = TradingRepository(tmp_path / "t.db")
    long = PositionState(account_id="a", exchange="okx", symbol="BTC/USDT:USDT",
                         qty=Decimal("1"), entry_price=Decimal("100"),
                         position_side="long")
    short = PositionState(account_id="a", exchange="okx", symbol="BTC/USDT:USDT",
                          qty=Decimal("-1"), entry_price=Decimal("110"),
                          position_side="short")
    repo.save_positions("a", "okx", [long, short])
    rows = repo.list_positions("a")
    assert {r["position_side"] for r in rows} == {"long", "short"}
    assert len(rows) == 2
    repo.save_positions("a", "okx", [long])
    assert [r["position_side"] for r in repo.list_positions("a")] == ["long"]
    repo.close()


def test_risk_daily_loss_uses_20_percent_of_equity_by_default():
    engine = RiskEngine(RiskLimits(max_order_notional=Decimal("10000"),
                                   max_daily_loss=Decimal("500"),
                                   max_daily_loss_pct=Decimal("0.20")))
    context = ctx("1000", mode="live")
    context.realized_pnl_today = Decimal("-150")
    assert engine.check(intent(), context).allowed is True
    context.realized_pnl_today = Decimal("-250")
    decision = engine.check(intent(), context)
    assert decision.allowed is False
    assert decision.rule == "daily_loss"
