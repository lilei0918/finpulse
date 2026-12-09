"""Decimal-based trading domain models and the order state machine."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Any, Optional


def dec(value: Any, default: str = "0") -> Decimal:
    if value is None or value == "":
        return Decimal(default)
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def utc_ms() -> int:
    return int(time.time() * 1000)


class Side(str, Enum):
    BUY = "buy"
    SELL = "sell"


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"


class TimeInForce(str, Enum):
    GTC = "GTC"
    IOC = "IOC"
    FOK = "FOK"
    POST_ONLY = "PostOnly"


class MarginMode(str, Enum):
    CROSS = "cross"
    ISOLATED = "isolated"


class PositionSide(str, Enum):
    BOTH = "both"
    LONG = "long"
    SHORT = "short"


class OrderStatus(str, Enum):
    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    SUBMITTING = "SUBMITTING"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    OPEN = "OPEN"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCEL_PENDING = "CANCEL_PENDING"
    CANCELED = "CANCELED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"


TERMINAL = {OrderStatus.FILLED, OrderStatus.CANCELED, OrderStatus.REJECTED,
            OrderStatus.EXPIRED}

# Explicit transitions; any edge not listed is rejected by the OMS.
TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.CREATED: {OrderStatus.VALIDATING, OrderStatus.REJECTED, OrderStatus.UNKNOWN},
    OrderStatus.VALIDATING: {OrderStatus.SUBMITTING, OrderStatus.REJECTED, OrderStatus.UNKNOWN},
    OrderStatus.SUBMITTING: {OrderStatus.ACKNOWLEDGED, OrderStatus.OPEN,
                              OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED,
                              OrderStatus.CANCELED, OrderStatus.EXPIRED,
                              OrderStatus.REJECTED, OrderStatus.UNKNOWN},
    OrderStatus.ACKNOWLEDGED: {OrderStatus.OPEN, OrderStatus.PARTIALLY_FILLED,
                                OrderStatus.FILLED, OrderStatus.CANCEL_PENDING,
                                OrderStatus.CANCELED, OrderStatus.REJECTED,
                                OrderStatus.EXPIRED, OrderStatus.UNKNOWN},
    OrderStatus.OPEN: {OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED,
                        OrderStatus.CANCEL_PENDING, OrderStatus.CANCELED,
                        OrderStatus.EXPIRED, OrderStatus.UNKNOWN},
    OrderStatus.PARTIALLY_FILLED: {OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED,
                                    OrderStatus.CANCEL_PENDING, OrderStatus.CANCELED,
                                    OrderStatus.EXPIRED, OrderStatus.UNKNOWN},
    OrderStatus.CANCEL_PENDING: {OrderStatus.CANCELED, OrderStatus.PARTIALLY_FILLED,
                                  OrderStatus.FILLED, OrderStatus.UNKNOWN},
    # UNKNOWN can only be resolved by exchange reconciliation.
    OrderStatus.UNKNOWN: {OrderStatus.ACKNOWLEDGED, OrderStatus.OPEN,
                          OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED,
                          OrderStatus.CANCELED, OrderStatus.REJECTED,
                          OrderStatus.EXPIRED, OrderStatus.UNKNOWN},
    OrderStatus.CANCELED: set(),
    OrderStatus.FILLED: set(),
    OrderStatus.REJECTED: set(),
    OrderStatus.EXPIRED: set(),
}


def can_transition(current: OrderStatus, nxt: OrderStatus) -> bool:
    return nxt in TRANSITIONS.get(current, set())


@dataclass
class OrderIntent:
    account_id: str
    exchange: str
    symbol: str
    side: Side
    order_type: OrderType
    qty: Decimal
    price: Optional[Decimal] = None
    leverage: Decimal = Decimal("1")
    margin_mode: MarginMode = MarginMode.CROSS
    position_side: PositionSide = PositionSide.BOTH
    reduce_only: bool = False
    time_in_force: TimeInForce = TimeInForce.GTC
    stop_loss: Optional[Decimal] = None
    take_profit: Optional[Decimal] = None
    client_order_id: str = ""
    strategy_tag: str = ""
    reason: str = ""
    reference_price: Optional[Decimal] = None
    quote_ts: Optional[int] = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def ensure_client_id(self) -> str:
        if not self.client_order_id:
            self.client_order_id = f"fp-{uuid.uuid4().hex}"
        return self.client_order_id


@dataclass
class OrderState:
    local_id: str
    account_id: str
    exchange: str
    symbol: str
    client_order_id: str
    side: Side
    order_type: OrderType
    qty: Decimal
    price: Optional[Decimal]
    status: OrderStatus = OrderStatus.CREATED
    exchange_order_id: Optional[str] = None
    filled_qty: Decimal = Decimal("0")
    avg_price: Optional[Decimal] = None
    leverage: Decimal = Decimal("1")
    margin_mode: MarginMode = MarginMode.CROSS
    reduce_only: bool = False
    time_in_force: TimeInForce = TimeInForce.GTC
    stop_loss: Optional[Decimal] = None
    take_profit: Optional[Decimal] = None
    strategy_tag: str = ""
    reason: str = ""
    created_at: int = field(default_factory=utc_ms)
    updated_at: int = field(default_factory=utc_ms)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def remaining_qty(self) -> Decimal:
        return max(Decimal("0"), self.qty - self.filled_qty)

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL


@dataclass
class Fill:
    order_local_id: str
    exchange_fill_id: str
    qty: Decimal
    price: Decimal
    fee: Decimal = Decimal("0")
    fee_currency: str = ""
    contract_size: Decimal = Decimal("1")
    notional: Decimal = Decimal("0")
    ts: int = field(default_factory=utc_ms)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class PositionState:
    account_id: str
    exchange: str
    symbol: str
    qty: Decimal
    entry_price: Decimal
    mark_price: Optional[Decimal] = None
    contract_size: Decimal = Decimal("1")
    leverage: Decimal = Decimal("1")
    margin_mode: MarginMode = MarginMode.CROSS
    unrealized_pnl: Optional[Decimal] = None
    liquidation_price: Optional[Decimal] = None
    position_side: str = "both"
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class AccountSnapshot:
    account_id: str
    exchange: str
    mode: str
    total_equity: Decimal = Decimal("0")
    wallet_balance: Decimal = Decimal("0")
    available_balance: Decimal = Decimal("0")
    used_margin: Decimal = Decimal("0")
    maintenance_margin: Decimal = Decimal("0")
    margin_ratio: Optional[Decimal] = None
    unrealized_pnl: Decimal = Decimal("0")
    positions: list[PositionState] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    ts: int = field(default_factory=utc_ms)
