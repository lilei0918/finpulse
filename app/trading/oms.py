"""Order Management System: idempotent submission, state machine and recovery."""
from __future__ import annotations

import asyncio
import logging
import uuid
from decimal import Decimal
from typing import Optional

from .adapters.base import Adapter, SubmitRejected, SubmitUnknown
from .events import EventBus, TradingEvent
from .models import (OrderIntent, OrderState, OrderStatus, OrderType, PositionSide,
                     Side, can_transition, dec, utc_ms)
from .repository import TradingRepository
from .risk import RiskContext, RiskDecision, RiskEngine

log = logging.getLogger(__name__)


class OrderManagerError(RuntimeError):
    pass


def _exchange_status(raw: dict, order: OrderState) -> OrderStatus:
    status = str(raw.get("status") or "").lower()
    filled = max(order.filled_qty, dec(raw.get("filled")))
    if status in ("closed", "filled"):
        return OrderStatus.FILLED
    if status in ("canceled", "cancelled"):
        return OrderStatus.CANCELED
    if status in ("expired",):
        return OrderStatus.EXPIRED
    if status in ("rejected",):
        return OrderStatus.REJECTED
    if filled > 0 and filled < order.qty:
        return OrderStatus.PARTIALLY_FILLED
    if status in ("open", "new"):
        return OrderStatus.OPEN
    return OrderStatus.ACKNOWLEDGED


class OrderManager:
    def __init__(self, repo: TradingRepository, adapter: Adapter, risk: RiskEngine,
                 bus: Optional[EventBus] = None) -> None:
        self.repo = repo
        self.adapter = adapter
        self.risk = risk
        self.bus = bus

    def _emit(self, event_type: str, payload: dict) -> None:
        if self.bus is not None:
            self.bus.publish(TradingEvent(event_type, payload))
        self.repo.record_audit(event_type, target=payload.get("local_id", ""),
                               payload=payload)

    def _transition(self, order: OrderState, nxt: OrderStatus, reason: str = "",
                    data: Optional[dict] = None) -> None:
        if order.status == nxt:
            return
        if not can_transition(order.status, nxt):
            raise OrderManagerError(
                f"非法订单状态迁移 {order.status.value} -> {nxt.value}")
        previous = order.status
        order.status = nxt
        if reason:
            order.reason = reason
        order.updated_at = utc_ms()
        self.repo.save_order(order)
        self.repo.add_event(order.local_id, previous.value, nxt.value,
                            reason=reason, data=data)
        self._emit("order.status", {"local_id": order.local_id,
                                    "from": previous.value, "to": nxt.value,
                                    "reason": reason})

    async def submit(self, intent: OrderIntent, ctx: RiskContext) -> OrderState:
        client_id = intent.ensure_client_id()
        existing = self.repo.get_by_client_id(intent.account_id, client_id)
        if existing is not None:
            # Idempotent retry: never send the same client order twice.
            return existing
        order = OrderState(
            local_id=f"ord-{uuid.uuid4().hex}", account_id=intent.account_id,
            exchange=intent.exchange, symbol=intent.symbol,
            client_order_id=client_id, side=intent.side,
            order_type=intent.order_type, qty=intent.qty, price=intent.price,
            leverage=intent.leverage, margin_mode=intent.margin_mode,
            reduce_only=intent.reduce_only, time_in_force=intent.time_in_force,
            stop_loss=intent.stop_loss, take_profit=intent.take_profit,
            strategy_tag=intent.strategy_tag, reason=intent.reason,
        )
        self.repo.save_order(order)
        self.repo.add_event(order.local_id, None, OrderStatus.CREATED.value, reason="created")
        self._emit("order.created", {"local_id": order.local_id, "symbol": order.symbol})

        self._transition(order, OrderStatus.VALIDATING)
        decision = self.risk.check(intent, ctx)
        self.repo.record_risk_event(intent.account_id, intent.symbol,
                                    decision.allowed, decision.rule, decision.detail,
                                    decision.to_dict())
        if not decision.allowed:
            self._transition(order, OrderStatus.REJECTED, decision.detail,
                             decision.to_dict())
            return order

        if not intent.reduce_only and hasattr(self.adapter, "set_leverage"):
            try:
                await self.adapter.set_leverage(intent.symbol, intent.leverage,
                                                intent.margin_mode.value)
            except Exception as exc:  # noqa: BLE001
                self._transition(order, OrderStatus.REJECTED,
                                 f"set leverage failed: {type(exc).__name__}")
                return order

        self._transition(order, OrderStatus.SUBMITTING)
        try:
            raw = await asyncio.wait_for(self.adapter.create_order(intent), timeout=20)
        except asyncio.TimeoutError:
            # The exchange may have accepted it.  Enter UNKNOWN, never resubmit.
            self._transition(order, OrderStatus.UNKNOWN, "submission timeout")
            return order
        except SubmitUnknown as exc:
            self._transition(order, OrderStatus.UNKNOWN, str(exc))
            return order
        except SubmitRejected as exc:
            self._transition(order, OrderStatus.REJECTED, str(exc))
            return order
        except Exception as exc:  # noqa: BLE001 - adapter must not leave local state guessing
            log.warning("order submission failed: %s", type(exc).__name__)
            self._transition(order, OrderStatus.UNKNOWN, type(exc).__name__)
            return order

        self._apply_exchange_order(order, raw, reason="submitted")
        return order

    def apply_exchange_order(self, order: OrderState, raw: dict, reason: str = "") -> None:
        self._apply_exchange_order(order, raw, reason)

    def _apply_exchange_order(self, order: OrderState, raw: dict, reason: str = "") -> None:
        # REST and private-stream updates can complete in either order.
        latest = self.repo.get_order(order.local_id)
        if latest is not None:
            order.__dict__.update(vars(latest))
        nxt = _exchange_status(raw, order)
        if order.is_terminal and nxt != order.status:
            return
        if order.status == OrderStatus.CANCEL_PENDING and nxt in (
                OrderStatus.OPEN, OrderStatus.ACKNOWLEDGED):
            nxt = OrderStatus.CANCEL_PENDING
        order.exchange_order_id = str(raw.get("id") or raw.get("orderId") or order.exchange_order_id or "") or None
        previous_data = (order.raw, order.filled_qty, order.avg_price,
                         latest.exchange_order_id if latest else None)
        filled = dec(raw.get("filled") or 0)
        if filled < order.filled_qty and nxt == order.status:
            return
        order.raw = raw
        order.filled_qty = max(order.filled_qty, filled)
        avg = raw.get("average") or raw.get("avgPrice")
        if avg is not None and filled >= order.filled_qty:
            order.avg_price = dec(avg)
        if order.status == OrderStatus.SUBMITTING:
            nxt = OrderStatus.ACKNOWLEDGED if nxt in (OrderStatus.OPEN, OrderStatus.ACKNOWLEDGED) else nxt
        if order.status == nxt:
            if previous_data != (order.raw, order.filled_qty, order.avg_price, order.exchange_order_id):
                order.updated_at = utc_ms()
                self.repo.save_order(order)
            return
        self._transition(order, nxt, reason, {"raw": raw})

    async def modify(self, local_id: str, *, price: Decimal,
                     qty: Decimal) -> OrderState:
        order = self.repo.get_order(local_id)
        if order is None or order.account_id != self.adapter.account_id:
            raise OrderManagerError("order not found")
        if order.is_terminal:
            raise OrderManagerError("terminal order cannot be modified")
        if order.order_type != OrderType.LIMIT:
            raise OrderManagerError("only limit orders can be modified")
        try:
            raw = await self.adapter.edit_order(order, price=price, qty=qty)
        except SubmitUnknown as exc:
            self._transition(order, OrderStatus.UNKNOWN, f"modify unknown: {exc}")
            return order
        except Exception as exc:  # noqa: BLE001
            raise OrderManagerError(f"modify rejected: {exc}") from exc
        order.price = price
        order.qty = qty
        order.raw = raw or order.raw
        order.updated_at = utc_ms()
        self.repo.save_order(order)
        self.repo.add_event(order.local_id, order.status.value, order.status.value,
                            reason="modified", data={"price": str(price), "qty": str(qty)})
        self._emit("order.modified", {"local_id": order.local_id,
                                      "price": str(price), "qty": str(qty)})
        return order

    async def reconcile(self, local_id: str) -> OrderState:
        order = self.repo.get_order(local_id)
        if order is None or order.account_id != self.adapter.account_id:
            raise OrderManagerError("order not found")
        if not order.exchange_order_id:
            # UNKNOWN without exchange id requires account/open-order reconciliation.
            return order
        raw = await self.adapter.fetch_order(order.exchange_order_id, order.symbol)
        self._apply_exchange_order(order, raw, reason="reconcile")
        return order

    async def cancel(self, local_id: str) -> OrderState:
        order = self.repo.get_order(local_id)
        if order is None or order.account_id != self.adapter.account_id:
            raise OrderManagerError("order not found")
        if order.is_terminal:
            return order
        if not order.exchange_order_id or order.status == OrderStatus.CANCEL_PENDING:
            return order
        if can_transition(order.status, OrderStatus.CANCEL_PENDING):
            self._transition(order, OrderStatus.CANCEL_PENDING, "cancel requested")
        try:
            raw = await self.adapter.cancel_order(order.exchange_order_id or "",
                                                  order.symbol)
        except Exception as exc:
            latest = self.repo.get_order(local_id) or order
            if not latest.is_terminal:
                self._transition(latest, OrderStatus.UNKNOWN, f"cancel: {type(exc).__name__}")
            return latest
        self._apply_exchange_order(order, raw or {}, reason="cancel response")
        return order

    def list_orders(self, **kwargs) -> list[OrderState]:
        return self.repo.list_orders(**kwargs)
