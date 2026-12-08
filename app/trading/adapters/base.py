from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol

from ..models import AccountSnapshot, OrderIntent, OrderState, PositionState


class AdapterError(RuntimeError):
    pass


class SubmitRejected(AdapterError):
    """Exchange definitely rejected the order (safe to mark REJECTED)."""


class SubmitUnknown(AdapterError):
    """Submission outcome is unknown; OMS must reconcile, never resubmit blindly."""


class Adapter(Protocol):
    account_id: str
    exchange: str
    mode: str

    async def fetch_account(self) -> AccountSnapshot: ...
    async def fetch_positions(self) -> list[PositionState]: ...
    async def fetch_open_orders(self, symbol: Optional[str] = None) -> list[dict]: ...
    async def fetch_order(self, exchange_order_id: str,
                          symbol: Optional[str] = None) -> dict: ...
    async def create_order(self, intent: OrderIntent) -> dict: ...
    async def cancel_order(self, exchange_order_id: str,
                           symbol: Optional[str] = None) -> dict: ...
    async def close(self) -> None: ...
