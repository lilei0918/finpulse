"""Startup/runtime reconciliation against exchange REST snapshots.

The exchange is the final source of truth.  Local positions/orders are updated
from REST snapshots, external orders are imported, and UNKNOWN orders are
resolved only by a matching exchange order.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Optional

from .adapters.base import Adapter, SubmitUnknown
from .adapters.ccxt_adapter import CcxtAdapter
from .events import EventBus, TradingEvent
from .models import (MarginMode, OrderState, OrderStatus, OrderType, Side,
                     TimeInForce, dec)
from .oms import OrderManager, _exchange_status
from .repository import TradingRepository
from .risk import RiskEngine

log = logging.getLogger(__name__)

OPEN_STATUSES = [OrderStatus.CREATED, OrderStatus.VALIDATING, OrderStatus.SUBMITTING,
                 OrderStatus.ACKNOWLEDGED, OrderStatus.OPEN,
                 OrderStatus.PARTIALLY_FILLED, OrderStatus.CANCEL_PENDING,
                 OrderStatus.UNKNOWN]


class ReconciliationEngine:
    def __init__(self, repo: TradingRepository, adapters: dict[str, Adapter],
                 risk: RiskEngine, bus: Optional[EventBus] = None,
                 interval_s: float = 30.0) -> None:
        self.repo = repo
        self.adapters = adapters
        self.risk = risk
        self.bus = bus
        self.interval_s = max(5.0, interval_s)
        self._task: Optional[asyncio.Task] = None
        self.last_report: dict = {"runs": 0, "last_error": "", "accounts": {}}

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop(), name="trading-reconciler")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            try:
                await self.reconcile_all()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.last_report["last_error"] = f"{type(exc).__name__}: {exc}"
                log.warning("交易对账失败: %s", exc)
            await asyncio.sleep(self.interval_s)

    async def reconcile_all(self) -> dict:
        results = {}
        for account_id, adapter in tuple(self.adapters.items()):
            try:
                results[account_id] = await self.reconcile_account(account_id)
            except Exception as exc:  # noqa: BLE001
                if isinstance(adapter, CcxtAdapter):
                    adapter.record_reconciliation(False)
                results[account_id] = {"quality": "error", "error": type(exc).__name__}
        self.last_report.update({
            "runs": int(self.last_report.get("runs", 0)) + 1,
            "last_run_ts": int(time.time() * 1000),
            "accounts": results,
        })
        return results

    async def reconcile_account(self, account_id: str) -> dict:
        adapter = self.adapters.get(account_id)
        if adapter is None:
            return {"quality": "error", "error": "unknown account"}
        report = {"quality": "ok", "account_id": account_id, "positions": 0,
                  "open_orders": 0, "imported_external": 0, "resolved": 0,
                  "unresolved": [], "errors": []}
        if isinstance(adapter, CcxtAdapter):
            await adapter.fetch_permissions()
        snapshot = await adapter.fetch_account()
        self.repo.record_balance(snapshot)
        self.repo.save_positions(account_id, adapter.exchange, snapshot.positions)
        report["positions"] = len(snapshot.positions)

        open_orders = await adapter.fetch_open_orders()
        report["open_orders"] = len(open_orders)
        open_by_id = {str(o.get("id")): o for o in open_orders if o.get("id")}
        manager = OrderManager(self.repo, adapter, self.risk, self.bus)

        local_orders = self.repo.list_orders(account_id=account_id,
                                             statuses=[s.value for s in OPEN_STATUSES],
                                             limit=1000)
        local_by_exchange = {o.exchange_order_id: o for o in local_orders if o.exchange_order_id}
        for local in local_orders:
            if local.exchange_order_id and local.exchange_order_id in open_by_id:
                try:
                    manager.apply_exchange_order(local, open_by_id[local.exchange_order_id],
                                                 reason="reconcile snapshot")
                    report["resolved"] += 1
                except Exception as exc:  # noqa: BLE001
                    report["errors"].append({"local_id": local.local_id, "error": str(exc)})
                continue
            if not local.exchange_order_id:
                try:
                    if (local.status not in (OrderStatus.UNKNOWN, OrderStatus.SUBMITTING)
                            or not hasattr(adapter, "fetch_by_client_id")):
                        raise SubmitUnknown("missing exchange id")
                    raw = await adapter.fetch_by_client_id(local.client_order_id, local.symbol)
                    manager.apply_exchange_order(local, raw, reason="client id reconciliation")
                    local_by_exchange[local.exchange_order_id] = local
                    report["resolved"] += 1
                except Exception as exc:
                    report["unresolved"].append({"local_id": local.local_id,
                                                 "reason": type(exc).__name__})
                continue
            try:
                raw = await adapter.fetch_order(local.exchange_order_id, local.symbol)
                manager.apply_exchange_order(local, raw, reason="reconcile fetch")
                report["resolved"] += 1
            except SubmitUnknown as exc:
                report["unresolved"].append({"local_id": local.local_id, "reason": str(exc)})
            except Exception as exc:  # noqa: BLE001 - keep UNKNOWN, do not guess
                report["unresolved"].append({"local_id": local.local_id, "reason": str(exc)})

        for exchange_id, raw in open_by_id.items():
            if exchange_id in local_by_exchange:
                continue
            self._import_external(account_id, adapter.exchange, raw)
            report["imported_external"] += 1

        if report["errors"] or report["unresolved"]:
            report["quality"] = "partial"
        if isinstance(adapter, CcxtAdapter):
            adapter.record_reconciliation(report["quality"] == "ok")
        self.repo.record_audit("trading.reconcile", target=account_id,
                               detail="account snapshot reconciled",
                               payload={"open_orders": report["open_orders"],
                                        "imported_external": report["imported_external"],
                                        "resolved": report["resolved"]})
        return report

    def _import_external(self, account_id: str, exchange: str, raw: dict) -> None:
        exchange_id = str(raw.get("id") or "")
        if not exchange_id:
            return
        existing = self.repo.get_by_exchange_id(account_id, exchange_id)
        if existing is not None:
            return
        side = Side(str(raw.get("side") or "buy").lower())
        otype = OrderType(str(raw.get("type") or "limit").lower())
        qty = dec(raw.get("amount") or raw.get("filled") or 0)
        price = dec(raw.get("price")) if raw.get("price") is not None else None
        placeholder = OrderState(
            local_id=f"ext-{uuid.uuid4().hex}", account_id=account_id,
            exchange=exchange, symbol=str(raw.get("symbol") or ""),
            client_order_id=f"external-{exchange_id}", exchange_order_id=exchange_id,
            side=side, order_type=otype, qty=qty, price=price,
            status=OrderStatus.ACKNOWLEDGED,
            filled_qty=dec(raw.get("filled") or 0),
            avg_price=dec(raw.get("average")) if raw.get("average") is not None else None,
            strategy_tag="external", reason="imported from exchange reconciliation",
            raw=raw,
        )
        placeholder.status = _exchange_status(raw, placeholder)
        if placeholder.status == OrderStatus.OPEN:
            placeholder.status = OrderStatus.ACKNOWLEDGED
        self.repo.save_order(placeholder)
        self.repo.add_event(placeholder.local_id, None, placeholder.status.value,
                            reason="external order imported", data={"raw": raw})
        if self.bus is not None:
            self.bus.publish(TradingEvent("order.external", {
                "local_id": placeholder.local_id, "exchange_id": exchange_id,
                "symbol": placeholder.symbol}))
        self.repo.record_audit("trading.external_order", target=placeholder.local_id,
                               detail="imported external exchange order",
                               payload={"exchange_id": exchange_id,
                                        "symbol": placeholder.symbol})
