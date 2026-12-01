"""模拟交易引擎测试。"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.config import AppConfig, DisplayGroup, DisplayItem
from app.models import Tick
from app.paper_trading import (
    DEFAULT_BALANCE,
    OrderSide,
    OrderStatus,
    OrderType,
    PaperTradingEngine,
)
from app.store import SnapshotStore


def _update_price(store: SnapshotStore, key: str, price: float) -> None:
    item = store.config.items[key]
    store.update_tick(
        Tick(
            key=key,
            source="binance_futures",
            symbol=item.symbol,
            market=item.market,
            price=price,
            change_pct=0.0,
            session="24x7",
            quality="realtime",
            ts_recv=1_700_000_000_000,
            extra={},
        )
    )


def _fake_store(prices: dict[str, float]) -> SnapshotStore:
    cfg = AppConfig()
    cfg.groups.append(DisplayGroup(id="crypto", title="Crypto", market="crypto"))
    for key, price in prices.items():
        item = DisplayItem(
            key=key,
            label=key,
            market="crypto",
            source="binance_futures",
            symbol=key,
        )
        cfg.items[key] = item
        cfg.groups[0].keys.append(key)
    store = SnapshotStore(cfg)
    for key, price in prices.items():
        _update_price(store, key, price)
    return store


@pytest.fixture
def engine(tmp_path: Path):
    store = _fake_store({"BTCUSDT": 100_000.0, "ETHUSDT": 2_000.0})
    state = tmp_path / "paper.json"
    yield PaperTradingEngine(store, state)


def test_account_load_save(tmp_path: Path):
    store = _fake_store({"BTCUSDT": 100_000.0})
    state = tmp_path / "paper.json"
    engine = PaperTradingEngine(store, state)
    summary = engine.account_summary()
    assert summary["balance"] == DEFAULT_BALANCE
    assert summary["initial_balance"] == DEFAULT_BALANCE

    engine.place_order(OrderSide.BUY, "BTCUSDT", 0.1)
    engine2 = PaperTradingEngine(store, state)
    assert len(engine2.positions()) == 1


def test_market_buy_fill(engine: PaperTradingEngine):
    order = engine.place_order(OrderSide.BUY, "BTCUSDT", 0.1)
    assert order.status == OrderStatus.FILLED
    assert order.filled_price == 100_000.0
    summary = engine.account_summary()
    # 1x 杠杆：锁定全额名义价值作为保证金
    assert summary["balance"] == DEFAULT_BALANCE - 10_000.0
    assert summary["locked_margin"] == 10_000.0
    assert summary["equity"] == DEFAULT_BALANCE - 10_000.0
    pos = engine.positions()[0]
    assert pos["qty"] == 0.1
    assert pos["avg_price"] == 100_000.0
    assert pos["margin"] == 10_000.0


def test_market_sell_short(engine: PaperTradingEngine):
    order = engine.place_order(OrderSide.SELL, "ETHUSDT", 2.0)
    assert order.status == OrderStatus.FILLED
    summary = engine.account_summary()
    assert summary["balance"] == DEFAULT_BALANCE - 4_000.0
    assert summary["locked_margin"] == 4_000.0
    pos = next(p for p in engine.positions() if p["symbol"] == "ETHUSDT")
    assert pos["side"] == OrderSide.SELL
    assert pos["qty"] == -2.0


def test_close_long(engine: PaperTradingEngine):
    engine.place_order(OrderSide.BUY, "BTCUSDT", 0.1)
    _update_price(engine.store, "BTCUSDT", 110_000.0)
    order = engine.place_order(OrderSide.SELL, "BTCUSDT", 0.1)
    assert order.status == OrderStatus.FILLED
    assert order.filled_price == 110_000.0
    summary = engine.account_summary()
    assert summary["balance"] == DEFAULT_BALANCE + 1_000.0
    assert summary["realized_pnl"] == 1_000.0
    assert len(engine.positions()) == 0


def test_reject_invalid_qty(engine: PaperTradingEngine):
    order = engine.place_order(OrderSide.BUY, "BTCUSDT", -1)
    assert order.status == OrderStatus.REJECTED


def test_limit_order_fill(engine: PaperTradingEngine):
    order = engine.place_order(OrderSide.BUY, "BTCUSDT", 0.1, OrderType.LIMIT, 99_000.0)
    assert order.status == OrderStatus.PENDING
    engine.update_limit_orders()
    assert order.status == OrderStatus.PENDING
    _update_price(engine.store, "BTCUSDT", 98_000.0)
    engine.update_limit_orders()
    assert order.status == OrderStatus.FILLED
    assert order.filled_price == 98_000.0


def test_cancel_limit_order(engine: PaperTradingEngine):
    order = engine.place_order(OrderSide.SELL, "BTCUSDT", 0.1, OrderType.LIMIT, 110_000.0)
    cancelled = engine.cancel_order(order.id)
    assert cancelled is not None
    assert cancelled.status == OrderStatus.CANCELLED


def test_reset(engine: PaperTradingEngine):
    engine.place_order(OrderSide.BUY, "BTCUSDT", 0.1)
    engine.reset(50_000.0)
    summary = engine.account_summary()
    assert summary["balance"] == 50_000.0
    assert summary["initial_balance"] == 50_000.0
    assert len(engine.positions()) == 0


def test_pnl_calculation(engine: PaperTradingEngine):
    engine.place_order(OrderSide.BUY, "BTCUSDT", 0.1)
    _update_price(engine.store, "BTCUSDT", 110_000.0)
    summary = engine.account_summary()
    assert summary["unrealized_pnl"] == 1_000.0
    pos = next(p for p in engine.positions() if p["symbol"] == "BTCUSDT")
    assert pos["unrealized_pnl"] == 1_000.0


def test_close_position(engine: PaperTradingEngine):
    engine.place_order(OrderSide.BUY, "BTCUSDT", 0.1)
    _update_price(engine.store, "BTCUSDT", 110_000.0)
    order = engine.close_position("BTCUSDT")
    assert order is not None
    assert order.status == OrderStatus.FILLED
    assert order.side == OrderSide.SELL
    assert order.qty == 0.1
    assert len(engine.positions()) == 0
    summary = engine.account_summary()
    assert summary["realized_pnl"] == 1_000.0


def test_close_position_partial(engine: PaperTradingEngine):
    engine.place_order(OrderSide.BUY, "BTCUSDT", 0.1)
    order = engine.close_position("BTCUSDT", 0.04)
    assert order is not None
    assert order.qty == 0.04
    pos = next(p for p in engine.positions() if p["symbol"] == "BTCUSDT")
    assert abs(pos["qty"] - 0.06) < 1e-12


def test_close_short(engine: PaperTradingEngine):
    engine.place_order(OrderSide.SELL, "ETHUSDT", 2.0)
    _update_price(engine.store, "ETHUSDT", 1_800.0)
    order = engine.close_position("ETHUSDT")
    assert order is not None
    assert order.side == OrderSide.BUY
    assert order.qty == 2.0
    summary = engine.account_summary()
    assert summary["realized_pnl"] == 400.0


def test_close_no_position(engine: PaperTradingEngine):
    assert engine.close_position("BTCUSDT") is None


def test_leverage_reduces_margin(engine: PaperTradingEngine):
    engine.set_leverage(10.0)
    engine.place_order(OrderSide.BUY, "BTCUSDT", 0.1)
    summary = engine.account_summary()
    assert summary["leverage"] == 10.0
    assert summary["locked_margin"] == 1_000.0
    assert summary["balance"] == DEFAULT_BALANCE - 1_000.0


def test_insufficient_margin_rejected(engine: PaperTradingEngine):
    engine.set_leverage(1.0)
    order = engine.place_order(OrderSide.BUY, "BTCUSDT", 2.0)
    assert order.status == OrderStatus.REJECTED
    assert "保证金" in order.reason
