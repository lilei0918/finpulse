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


def _error_text(exc: BaseException) -> str:
    """异常的可读描述：优先用我们包装过的消息，退化到类名。"""
    text = str(exc).strip()
    return text or type(exc).__name__


def _is_not_found(exc: BaseException) -> bool:
    """交易所明确表示「没有这笔订单」（而不是网络失败）。"""
    name = type(exc).__name__.lower()
    if "ordernotfound" in name:
        return True
    text = str(exc).lower()
    return any(token in text for token in (
        "order not found", "order does not exist", "does not exist",
        "no such order", "51603", "51400"))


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
                                    "reason": reason,
                                    # 通知需要「这是什么单」的上下文：只有 local_id 时
                                    # 前端还得再查一次订单表，断线/关面板时就查不到。
                                    "account_id": order.account_id,
                                    "symbol": order.symbol,
                                    "side": order.side.value,
                                    "order_type": order.order_type.value,
                                    "qty": str(order.qty),
                                    "price": str(order.price) if order.price is not None else None,
                                    "filled_qty": str(order.filled_qty),
                                    "reduce_only": bool(order.reduce_only),
                                    "avg_price": (str(order.avg_price)
                                                  if order.avg_price is not None else None)})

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
                # 必须带上真实原因：只写类名时，用户看到的就是
                # 「set leverage failed: SubmitRejected」，无从判断是权限、
                # 对账过期还是交易所拒绝。
                self._transition(order, OrderStatus.REJECTED,
                                 f"set leverage failed: {_error_text(exc)}")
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
            # 只打类型根本查不出问题（线上就吃过一次 AttributeError 的亏），
            # 这里连堆栈一起记，UNKNOWN 单才能被追到底。
            log.warning("order submission failed: %s: %s", type(exc).__name__, exc,
                        exc_info=True)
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
        if order.status == OrderStatus.CANCEL_PENDING:
            return order
        if not order.exchange_order_id:
            # 没有交易所 id 的订单无法直接撤。先按 client id 去交易所找：
            # 找到就补回真实状态再撤；交易所明确说没有，就判 EXPIRED。
            # 历史实现这里直接 return，界面于是永远停在「状态未知」。
            order = await self._resolve_missing_id(order)
            if order.is_terminal or not order.exchange_order_id:
                return order
        if can_transition(order.status, OrderStatus.CANCEL_PENDING):
            self._transition(order, OrderStatus.CANCEL_PENDING, "cancel requested")
        try:
            raw = await self.adapter.cancel_order(order.exchange_order_id or "",
                                                  order.symbol)
        except Exception as exc:
            latest = self.repo.get_order(local_id) or order
            if latest.is_terminal:
                return latest
            if _is_not_found(exc):
                # 已经不在交易所（成交/已撤）：去查真实状态，不要留 UNKNOWN。
                return await self._settle_gone_order(latest, exc)
            self._transition(latest, OrderStatus.UNKNOWN,
                             f"cancel: {_error_text(exc)}")
            return latest
        self._apply_exchange_order(order, raw or {}, reason="cancel response")
        return order

    def expire(self, local_id: str, reason: str) -> Optional[OrderState]:
        """把「交易所确认不存在」的订单收敛为 EXPIRED（终态）。

        只在有明确证据（按 client id 查无此单）时调用；不能用它掩盖网络错误。
        """
        order = self.repo.get_order(local_id)
        if order is None or order.is_terminal:
            return order
        if can_transition(order.status, OrderStatus.EXPIRED):
            self._transition(order, OrderStatus.EXPIRED, reason)
        return self.repo.get_order(local_id) or order

    async def _resolve_missing_id(self, order: OrderState) -> OrderState:
        """没有交易所 id 时，按 client id 找一次；明确查无此单则判 EXPIRED。"""
        fetch = getattr(self.adapter, "fetch_by_client_id", None)
        if fetch is None or not order.client_order_id:
            return order
        try:
            raw = await fetch(order.client_order_id, order.symbol)
        except Exception as exc:  # noqa: BLE001
            if _is_not_found(exc) and can_transition(order.status, OrderStatus.EXPIRED):
                self._transition(order, OrderStatus.EXPIRED,
                                 f"交易所查无此单（client id）：{_error_text(exc)}")
                return self.repo.get_order(order.local_id) or order
            return self.repo.get_order(order.local_id) or order
        self.apply_exchange_order(order, raw, reason="recovered by client id")
        return self.repo.get_order(order.local_id) or order

    async def _settle_gone_order(self, order: OrderState,
                                 exc: BaseException) -> OrderState:
        """撤单时被告知订单不存在：以交易所查询结果为准，查不到才判 EXPIRED。"""
        try:
            raw = await self.adapter.fetch_order(order.exchange_order_id or "",
                                                 order.symbol)
        except Exception as inner:  # noqa: BLE001
            if _is_not_found(inner) and can_transition(order.status, OrderStatus.EXPIRED):
                self._transition(order, OrderStatus.EXPIRED,
                                 f"撤单时交易所查无此单：{_error_text(exc)}")
            else:
                self._transition(order, OrderStatus.UNKNOWN,
                                 f"cancel: {_error_text(inner)}")
            return self.repo.get_order(order.local_id) or order
        self.apply_exchange_order(order, raw, reason="cancel: order already gone")
        return self.repo.get_order(order.local_id) or order

    def list_orders(self, **kwargs) -> list[OrderState]:
        return self.repo.list_orders(**kwargs)
