"""Paper execution adapter using the same OMS/risk/persistence as live accounts."""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from decimal import Decimal
from typing import Any, Awaitable, Callable, Optional

from ..models import (AccountSnapshot, MarginMode, OrderIntent, OrderState,
                      OrderStatus, OrderType, PositionState, Side, dec)
from ..repository import TradingRepository
from .base import AdapterError, SubmitRejected

PriceProvider = Callable[[str], Any]


class PaperAdapter:
    def __init__(self, repo: TradingRepository, price_provider: PriceProvider,
                 *, account_id: str = "paper",
                 initial_balance: Decimal = Decimal("100000"),
                 fee_rate: Decimal = Decimal("0.0005")) -> None:
        self.repo = repo
        self.price_provider = price_provider
        self.account_id = account_id
        self.exchange = "paper"
        self.mode = "paper"
        self.read_only = False
        self.fee_rate = fee_rate
        self._meta_key = f"paper_state_v1:{account_id}"
        self.state = self._load(initial_balance)

    def _load(self, initial: Decimal) -> dict:
        raw = self.repo.get_meta(self._meta_key)
        if raw:
            try:
                return json.loads(raw)
            except json.JSONDecodeError as exc:
                raise AdapterError("stored paper account is unreadable") from exc
        return {"balance": str(initial), "initial_balance": str(initial),
                "realized": "0", "positions": {}, "open_orders": {},
                "orders": {}, "trades": []}

    def _save(self) -> None:
        self.repo.set_meta(self._meta_key, json.dumps(self.state, separators=(",", ":")))

    async def _price(self, symbol: str) -> tuple[Decimal, int]:
        result = self.price_provider(symbol)
        if asyncio.iscoroutine(result):
            result = await result
        if isinstance(result, dict):
            price = result.get("price")
            ts = int(result.get("ts") or time.time() * 1000)
        elif isinstance(result, (tuple, list)):
            price, ts = result[0], int(result[1] if len(result) > 1 else time.time() * 1000)
        else:
            price, ts = result, int(time.time() * 1000)
        value = dec(price)
        if value <= 0:
            raise AdapterError(f"paper price unavailable: {symbol}")
        return value, ts

    async def load_markets(self) -> dict:
        return {}

    def market(self, symbol: str) -> dict:
        return {"symbol": symbol, "contractSize": "1",
                "swap": symbol.endswith(":USDT"), "spot": ":" not in symbol}

    async def fetch_ticker(self, symbol: str) -> dict:
        price, ts = await self._price(symbol)
        return {"symbol": symbol, "last": float(price), "timestamp": ts}

    async def fetch_order_book(self, symbol: str, limit: int = 20) -> dict:
        """模拟盘没有真实盘口。

        返回**空簿**而不是拿最新价拼一个买卖档：合成深度会让用户以为有流动性、
        也会让"可交易探测"误判。这里只校验该品种是否有价格，没有就抛错
        （上层会返回 unsupported，前端据此判定不可交易）。
        """
        price, ts = await self._price(symbol)
        return {"bids": [], "asks": [], "timestamp": ts,
                "paper": True, "note": "模拟账户无盘口，按最新价成交",
                "last": float(price)}

    async def fetch_recent_trades(self, symbol: str, limit: int = 30) -> list[dict]:
        """模拟盘没有逐笔成交。"""
        return []

    async def fetch_account(self) -> AccountSnapshot:
        positions = await self.fetch_positions()
        balance = dec(self.state.get("balance"))
        unrealized = sum((p.unrealized_pnl or Decimal("0") for p in positions),
                         Decimal("0"))
        return AccountSnapshot(
            account_id=self.account_id, exchange=self.exchange, mode=self.mode,
            total_equity=balance + unrealized, wallet_balance=balance,
            available_balance=balance, used_margin=Decimal("0"),
            unrealized_pnl=unrealized, positions=positions, raw={"paper": True},
        )

    async def fetch_positions(self) -> list[PositionState]:
        out: list[PositionState] = []
        for symbol, row in (self.state.get("positions") or {}).items():
            qty = dec(row.get("qty"))
            if qty == 0:
                continue
            mark, _ = await self._price(symbol)
            entry = dec(row.get("avg"))
            out.append(PositionState(
                account_id=self.account_id, exchange=self.exchange, symbol=symbol,
                qty=qty, entry_price=entry, mark_price=mark,
                contract_size=Decimal("1"),
                leverage=dec(row.get("leverage") or 1),
                margin_mode=MarginMode.CROSS,
                unrealized_pnl=(mark - entry) * qty,
                liquidation_price=None, raw={"paper": True},
            ))
        return out

    async def fetch_open_orders(self, symbol: Optional[str] = None) -> list[dict]:
        rows = list((self.state.get("open_orders") or {}).values())
        return [r for r in rows if not symbol or r.get("symbol") == symbol]

    async def fetch_order(self, exchange_order_id: str, symbol: Optional[str] = None) -> dict:
        row = (self.state.get("orders") or {}).get(exchange_order_id)
        if row is None:
            raise AdapterError("paper order not found")
        return row

    def _apply_fill(self, order: dict, price: Decimal, qty: Decimal) -> None:
        symbol = order["symbol"]
        slot = self.state["positions"].setdefault(symbol, {"qty": "0", "avg": "0",
                                                           "leverage": order.get("leverage", "1")})
        current = dec(slot["qty"])
        signed = qty if order["side"] == "buy" else -qty
        if order.get("reduceOnly"):
            if current * signed >= 0:
                order["status"] = "canceled"
                self.state["open_orders"].pop(order["id"], None)
                return
            qty = min(qty, abs(current))
            signed = qty if signed > 0 else -qty
        fee = qty * price * self.fee_rate
        if current == 0 or (current > 0) == (signed > 0):
            self.state["balance"] = str(dec(self.state["balance"]) - fee)
            new_qty = current + signed
            if new_qty != 0:
                slot["avg"] = str((abs(current) * dec(slot["avg"]) + qty * price) / abs(new_qty))
            slot["qty"] = str(new_qty)
        else:
            closing = min(abs(current), abs(signed))
            direction = Decimal("1") if current > 0 else Decimal("-1")
            pnl = (price - dec(slot["avg"])) * closing * direction - fee
            self.state["balance"] = str(dec(self.state["balance"]) + pnl)
            self.state["realized"] = str(dec(self.state["realized"]) + pnl)
            slot["qty"] = str(current + signed)
            if dec(slot["qty"]) == 0:
                slot["avg"] = "0"
            elif closing < qty:
                slot["avg"] = str(price)
        trade = {"id": f"pfill-{uuid.uuid4().hex}", "order": order["id"],
                 "symbol": symbol, "side": order["side"], "amount": str(qty),
                 "price": str(price), "fee": {"cost": str(fee), "currency": "USDT"},
                 "timestamp": int(time.time() * 1000), "notional": str(qty * price),
                 "contract_size": "1"}
        self.state["trades"].append(trade)
        self.state["trades"] = self.state["trades"][-1000:]
        remainder = dec(order["amount"]) - qty
        order["status"] = "closed" if remainder == 0 else "canceled"
        order["filled"] = str(qty)
        order["average"] = str(price)
        order["remaining"] = str(remainder)
        self.state["orders"][order["id"]] = order
        self.state["open_orders"].pop(order["id"], None)

    async def create_order(self, intent: OrderIntent) -> dict:
        price = intent.price
        if price is None:
            price, _ = await self._price(intent.symbol)
        order_id = f"paper-{uuid.uuid4().hex}"
        order = {
            "id": order_id, "clientOrderId": intent.client_order_id,
            "symbol": intent.symbol, "side": intent.side.value,
            "type": intent.order_type.value, "amount": str(intent.qty),
            "price": str(price), "filled": "0", "average": None,
            "status": "open", "timestamp": int(time.time() * 1000),
            "leverage": str(intent.leverage), "reduceOnly": intent.reduce_only,
            "info": {"paper": True},
        }
        self.state["orders"][order_id] = order
        marketable = intent.order_type == OrderType.MARKET
        if intent.order_type == OrderType.LIMIT:
            current, _ = await self._price(intent.symbol)
            marketable = (intent.side == Side.BUY and current <= price) or (
                intent.side == Side.SELL and current >= price)
        if marketable:
            fill_price = price if intent.order_type == OrderType.LIMIT else (await self._price(intent.symbol))[0]
            self._apply_fill(order, fill_price, intent.qty)
        else:
            self.state["open_orders"][order_id] = order
        self._save()
        return order

    async def poll_fills(self) -> int:
        filled = 0
        for order in list((self.state.get("open_orders") or {}).values()):
            try:
                current, _ = await self._price(order["symbol"])
            except Exception:  # noqa: BLE001
                continue
            if order["id"] not in self.state["open_orders"]:
                continue
            price = dec(order["price"])
            if (order["side"] == "buy" and current <= price) or (
                    order["side"] == "sell" and current >= price):
                self._apply_fill(order, price, dec(order["amount"]))
                filled += 1
        if filled:
            self._save()
        return filled

    async def cancel_order(self, exchange_order_id: str, symbol: Optional[str] = None) -> dict:
        order = (self.state.get("orders") or {}).get(exchange_order_id)
        if order is None:
            raise AdapterError("paper order not found")
        if order["status"] != "open":
            return order
        order["status"] = "canceled"
        self.state["open_orders"].pop(exchange_order_id, None)
        self._save()
        return order

    async def edit_order(self, order: OrderState, *, price: Decimal,
                         qty: Decimal) -> dict:
        raw = (self.state.get("orders") or {}).get(order.exchange_order_id or "")
        if raw is None:
            raise AdapterError("paper order not found")
        raw["price"] = str(price)
        raw["amount"] = str(qty)
        self._save()
        return raw

    async def cancel_all_orders(self, symbol: Optional[str] = None) -> list[dict]:
        out = []
        for order in list((self.state.get("open_orders") or {}).values()):
            if symbol and order.get("symbol") != symbol:
                continue
            order["status"] = "canceled"
            out.append(order)
            self.state["open_orders"].pop(order["id"], None)
        self._save()
        return out

    async def fetch_my_trades(self, symbol: Optional[str] = None,
                              since: Optional[int] = None, limit: int = 100) -> list[dict]:
        rows = self.state.get("trades") or []
        if symbol:
            rows = [r for r in rows if r.get("symbol") == symbol]
        return rows[-limit:]

    async def close(self) -> None:
        self._save()
