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
from .oms import OrderManager, _exchange_status, _is_not_found
from .repository import TradingRepository
from .risk import RiskEngine

log = logging.getLogger(__name__)

OPEN_STATUSES = [OrderStatus.CREATED, OrderStatus.VALIDATING, OrderStatus.SUBMITTING,
                 OrderStatus.ACKNOWLEDGED, OrderStatus.OPEN,
                 OrderStatus.PARTIALLY_FILLED, OrderStatus.CANCEL_PENDING,
                 OrderStatus.UNKNOWN]

# 提交后多久仍「按 client id 查无此单」才判定为从未到达交易所。
# 太短会把「请求还在路上」误判成不存在；60s 远大于一次提交的 RTT。
PHANTOM_GRACE_MS = 60_000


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
                  "expired_phantom": 0, "unresolved": [], "errors": []}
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
                age_ms = int(time.time() * 1000) - local.created_at
                if (not hasattr(adapter, "fetch_by_client_id")
                        and local.status == OrderStatus.UNKNOWN
                        and age_ms > PHANTOM_GRACE_MS):
                    # 没有 client id 查询通道（如 paper）且长期停在 UNKNOWN：
                    # 本地模拟单在创建时就该拿到 id，拿不到说明它从未成立。
                    manager.expire(local.local_id,
                                   f"本地订单无交易所 id（{age_ms // 1000}s），无通道可核对")
                    report["expired_phantom"] += 1
                    report["resolved"] += 1
                    continue
                try:
                    if (local.status not in (OrderStatus.UNKNOWN, OrderStatus.SUBMITTING)
                            or not hasattr(adapter, "fetch_by_client_id")):
                        raise SubmitUnknown("missing exchange id")
                    raw = await adapter.fetch_by_client_id(local.client_order_id, local.symbol)
                    manager.apply_exchange_order(local, raw, reason="client id reconciliation")
                    local_by_exchange[local.exchange_order_id] = local
                    report["resolved"] += 1
                except Exception as exc:
                    if (_is_not_found(exc) and local.status == OrderStatus.UNKNOWN
                            and age_ms > PHANTOM_GRACE_MS):
                        # 交易所明确说没有这笔单 → 它从未被受理（典型是提交时被
                        # 业务错误拒绝，却被误判成 UNKNOWN）。留着会让账户对账
                        # 永远 partial，进而永久禁止下单。
                        manager.expire(
                            local.local_id,
                            f"交易所查无此单（client id，{age_ms // 1000}s）：{exc}")
                        report["expired_phantom"] = int(report.get("expired_phantom", 0)) + 1
                        report["resolved"] += 1
                    else:
                        report["unresolved"].append({
                            "local_id": local.local_id, "reason": type(exc).__name__,
                            "age_ms": age_ms})
                continue
            try:
                raw = await adapter.fetch_order(local.exchange_order_id, local.symbol)
                manager.apply_exchange_order(local, raw, reason="reconcile fetch")
                report["resolved"] += 1
            except SubmitUnknown as exc:
                report["unresolved"].append({
                    "local_id": local.local_id, "reason": str(exc),
                    "age_ms": int(time.time() * 1000) - local.created_at})
            except Exception as exc:  # noqa: BLE001 - keep UNKNOWN, do not guess
                report["unresolved"].append({
                    "local_id": local.local_id, "reason": str(exc),
                    "age_ms": int(time.time() * 1000) - local.created_at})

        for exchange_id, raw in open_by_id.items():
            if exchange_id in local_by_exchange:
                continue
            self._import_external(account_id, adapter.exchange, raw)
            report["imported_external"] += 1

        if report["errors"] or report["unresolved"]:
            report["quality"] = "partial"
        # 刚提交的单在交易所可能还没索引到（按 client id 查不到），这属于正常时序，
        # 不该把下单闸门关掉——否则连下两单就必然撞上「对账未确认」。
        # 只有「超过宽限期（60s）仍卡住」或本地应用出错，才算真的不完整。
        blocking = [u for u in report["unresolved"]
                    if int(u.get("age_ms") or 0) >= PHANTOM_GRACE_MS]
        report["pending"] = len(report["unresolved"]) - len(blocking)
        if isinstance(adapter, CcxtAdapter):
            complete = (report["quality"] == "ok"
                        or (not report["errors"] and not blocking))
            adapter.record_reconciliation(complete)
            if not complete and blocking:
                # 对账不完整会直接关掉下单闸门；必须说清是哪几笔卡住了，
                # 否则用户只看到「对账未确认」，运维也查不到。
                log.warning("[%s] 对账不完整（%d 笔超过 %ds 仍未知），暂停下单：%s",
                            account_id, len(blocking), PHANTOM_GRACE_MS // 1000,
                            ", ".join(item.get("local_id", "?")[:14]
                                      for item in blocking[:5]))
            elif report["unresolved"]:
                # 只是时序问题：等下一轮对账即可，保持闸门开启。
                log.info("[%s] 对账等待交易所索引（%d 笔，仍在宽限期内）",
                         account_id, len(report["unresolved"]))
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
