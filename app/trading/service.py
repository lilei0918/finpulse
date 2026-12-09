"""Trading service facade: adapters + OMS + risk + repository."""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import os
import time
import uuid
from decimal import Decimal
from typing import Any, Optional

from ..paths import data_dir, env
from .adapters.ccxt_adapter import CcxtAdapter, positions_from_ccxt
from .adapters.paper import PaperAdapter
from .capabilities import capabilities_for
from .credentials import CredentialManager, CredentialSet
from .liquidation import (estimate_cross_liquidation,
                           estimate_cross_portfolio_shock,
                           estimate_isolated_liquidation, pick_tier)
from .margin import aggregate_maintenance, margin_ratio
from .events import EventBus
from .models import (Fill, OrderIntent, OrderState, OrderStatus, OrderType, MarginMode,
                     PositionSide, Side, TimeInForce, dec)
from .oms import OrderManager
from .reconciliation import ReconciliationEngine
from .streams import PrivateOrderStream
from .repository import TradingRepository
from .risk import RiskContext, RiskEngine, RiskLimits
from .stats import closed_legs, max_drawdown, realized_pnl

log = logging.getLogger(__name__)


class TradingServiceError(RuntimeError):
    pass


class TradingService:
    def __init__(self, repo: Optional[TradingRepository] = None,
                 limits: Optional[RiskLimits] = None, price_provider=None) -> None:
        self.repo = repo or TradingRepository(data_dir() / "trading.db")
        self.limits = limits or RiskLimits(
            max_order_notional=Decimal(env("TRADING_MAX_ORDER_NOTIONAL", "1000")),
            max_position_notional=Decimal(env("TRADING_MAX_POSITION_NOTIONAL", "5000")),
            max_leverage=Decimal(env("TRADING_MAX_LEVERAGE", "30")),
            max_open_orders=int(env("TRADING_MAX_OPEN_ORDERS", "20")),
            max_positions=int(env("TRADING_MAX_POSITIONS", "5")),
            max_daily_loss=Decimal(env("TRADING_MAX_DAILY_LOSS", "500")),
            max_margin_usage=Decimal(env("TRADING_MAX_MARGIN_USAGE", "0.8")),
            emergency_stop=env("TRADING_EMERGENCY_STOP", "0") in ("1", "true", "yes"),
        )
        stored_stop = self.repo.get_meta("emergency_stop")
        if stored_stop in ("0", "1"):
            self.limits.emergency_stop = stored_stop == "1"
        self.risk = RiskEngine(self.limits)
        self.price_provider = price_provider
        self.bus = EventBus()
        self.adapters: dict[str, CcxtAdapter] = {}
        self.reconciler: Optional[ReconciliationEngine] = None
        try:
            self.credentials = CredentialManager()
        except Exception as exc:  # noqa: BLE001 - env fallback may still exist
            log.warning("OS credential backend unavailable: %s", exc)
            self.credentials = None
        self.streams: dict[str, PrivateOrderStream] = {}
        self._paper_task: Optional[asyncio.Task] = None
        self._conditional_task: Optional[asyncio.Task] = None
        self._started = False

    def register_adapter(self, adapter: CcxtAdapter) -> None:
        self.adapters[adapter.account_id] = adapter
        self.repo.save_account(adapter.account_id, adapter.exchange,
                               label=adapter.account_id, mode=adapter.mode)

    @classmethod
    def from_env(cls, price_provider=None) -> "TradingService":
        svc = cls(price_provider=price_provider)
        if (price_provider is not None
                and env("TRADING_PAPER", "1").lower() not in ("0", "false", "no", "off")):
            svc.register_adapter(PaperAdapter(
                svc.repo, price_provider,
                initial_balance=Decimal(env("TRADING_PAPER_BALANCE", "100000")),
            ))
        # Only demo/testnet adapters are created by default.
        okx_mode = env("TRADING_OKX_MODE", "demo").lower()
        okx_creds = (svc.credentials.get("okx-demo", env_prefix="OKX")
                     if svc.credentials is not None else None)
        if okx_creds is None and os.environ.get("OKX_API_KEY"):
            okx_creds = CredentialSet(os.environ.get("OKX_API_KEY", ""),
                                      os.environ.get("OKX_API_SECRET", ""),
                                      os.environ.get("OKX_API_PASSPHRASE", ""))
        if okx_creds and okx_creds.configured:
            svc.register_adapter(CcxtAdapter(
                "okx-demo", "okx", mode=okx_mode,
                credentials=okx_creds.to_dict(),
            ))
        binance_mode = env("TRADING_BINANCE_MODE", "readonly").lower()
        binance_account = ("binance-testnet" if binance_mode in ("demo", "testnet")
                           else "binance-readonly")
        binance_creds = (svc.credentials.get(binance_account, env_prefix="BINANCE")
                         if svc.credentials is not None else None)
        if binance_creds is None and os.environ.get("BINANCE_API_KEY"):
            binance_creds = CredentialSet(os.environ.get("BINANCE_API_KEY", ""),
                                          os.environ.get("BINANCE_API_SECRET", ""))
        if binance_creds and binance_creds.configured:
            svc.register_adapter(CcxtAdapter(
                binance_account, "binance", mode=binance_mode,
                credentials=binance_creds.to_dict(),
            ))
        return svc

    async def start(self) -> None:
        if self._started:
            return
        await self.bus.start()
        self.reconciler = ReconciliationEngine(
            self.repo, self.adapters, self.risk, self.bus, interval_s=30)
        await self.reconciler.start()
        if env("TRADING_PRIVATE_WS", "1").lower() not in ("0", "false", "no", "off"):
            for adapter in self.adapters.values():
                if not isinstance(adapter, CcxtAdapter):
                    continue
                try:
                    stream = PrivateOrderStream(adapter, self._on_private_order,
                                                self._on_private_positions)
                    await stream.start()
                    self.streams[adapter.account_id] = stream
                except Exception as exc:  # noqa: BLE001
                    log.warning("private stream %s 启动失败: %s", adapter.account_id, exc)
        if any(isinstance(a, PaperAdapter) for a in self.adapters.values()):
            self._paper_task = asyncio.create_task(self._paper_loop(), name="paper-matching")
        if self.price_provider is not None:
            self._conditional_task = asyncio.create_task(
                self._conditional_loop(), name="conditional-monitor")
        self._started = True
        self.repo.record_audit("trading_service.start", detail="trading v1 started")

    async def stop(self) -> None:
        if not self._started:
            return
        for stream in self.streams.values():
            await stream.stop()
        self.streams.clear()
        if self._paper_task is not None:
            self._paper_task.cancel()
            await asyncio.gather(self._paper_task, return_exceptions=True)
            self._paper_task = None
        if self._conditional_task is not None:
            self._conditional_task.cancel()
            await asyncio.gather(self._conditional_task, return_exceptions=True)
            self._conditional_task = None
        if self.reconciler is not None:
            await self.reconciler.stop()
            self.reconciler = None
        await self.bus.stop()
        for adapter in self.adapters.values():
            await adapter.close()
        self.repo.close()
        self._started = False

    def audit_log(self, limit: int = 200, action: str = "") -> list[dict]:
        return self.repo.list_audit(limit, action)

    def risk_events(self, account_id: Optional[str] = None,
                    limit: int = 200) -> list[dict]:
        return self.repo.list_risk_events(account_id, limit)

    def status(self) -> dict:
        return {
            "quality": "ok",
            "enabled": bool(self.adapters),
            "accounts": [
                {"account_id": a.account_id, "exchange": a.exchange,
                 "mode": a.mode, "read_only": a.read_only}
                for a in self.adapters.values()
            ],
            "risk_limits": self.limits.to_dict(),
            "emergency_stop": self.limits.emergency_stop,
            "repository": self.repo.health(),
            "event_bus": self.bus.stats(),
            "reconciliation": self.reconciler.last_report if self.reconciler else None,
            "credentials": self.credentials.status() if self.credentials else
            {"backend": "unavailable", "available": False, "env_fallback": True},
            "streams": {aid: s.status for aid, s in self.streams.items()},
        }

    def _adapter(self, account_id: str) -> CcxtAdapter:
        adapter = self.adapters.get(account_id)
        if adapter is None:
            raise TradingServiceError(f"unknown account: {account_id}")
        return adapter

    async def consistency(self, account_id: str) -> dict:
        adapter = self._adapter(account_id)
        local = self.repo.list_orders(
            account_id=account_id,
            statuses=["CREATED", "VALIDATING", "SUBMITTING", "ACKNOWLEDGED", "OPEN",
                      "PARTIALLY_FILLED", "CANCEL_PENDING", "UNKNOWN"], limit=500)
        local_ids = {o.exchange_order_id for o in local if o.exchange_order_id}
        try:
            exchange = await adapter.fetch_open_orders(None)
        except Exception as exc:  # noqa: BLE001
            return {"quality": "error", "account_id": account_id,
                    "error": f"{type(exc).__name__}: {exc}"}
        exchange_ids = {str(o.get("id") or o.get("orderId") or "") for o in exchange}
        exchange_ids.discard("")
        unknown_local = sorted(local_ids - exchange_ids)
        external = sorted(exchange_ids - local_ids)
        return {
            "quality": "ok", "account_id": account_id,
            "local_open": len(local), "exchange_open": len(exchange_ids),
            "local_not_on_exchange": unknown_local,
            "exchange_not_local": external,
            "consistent": not unknown_local and not external,
            "note": "read-only comparison; reconciliation is the resolver",
        }

    async def live_readiness(self) -> dict:
        checks = []
        blockers = []
        checks.append({"name": "live_adapter", "ok": False,
                       "detail": "no live adapter is constructed by TradingService"})
        blockers.append("live adapter not enabled")
        authorized = env("TRADING_LIVE_AUTHORIZED", "0").lower() in (
            "1", "true", "yes", "on")
        checks.append({"name": "explicit_authorization", "ok": authorized,
                       "detail": "TRADING_LIVE_AUTHORIZED"})
        if not authorized:
            blockers.append("explicit live authorization flag missing")
        checks.append({"name": "emergency_stop_off", "ok": not self.limits.emergency_stop,
                       "detail": "emergency stop must be off only after review"})
        if self.limits.emergency_stop:
            blockers.append("emergency stop is on")
        checks.append({"name": "reconciliation", "ok": self.reconciler is not None,
                       "detail": "reconciliation engine"})
        if self.reconciler is None:
            blockers.append("reconciliation not started")
        checks.append({"name": "credentials", "ok": bool(self.credentials),
                       "detail": "OS credential backend"})
        if self.credentials is None:
            blockers.append("credential backend unavailable")
        # Permissions are advisory: live readiness must not be inferred from a key alone.
        for account_id, adapter in self.adapters.items():
            if getattr(adapter, "allow_live", False):
                blockers.append(f"live adapter present: {account_id}")
        return {"quality": "ok", "ready": False, "blockers": blockers,
                "checks": checks,
                "note": "Live order submission is intentionally not implemented; "
                        "this endpoint never enables trading."}

    async def test_credentials(self, account_id: str) -> dict:
        adapter = self._adapter(account_id)
        snapshot = await adapter.fetch_account()
        permissions = await adapter.fetch_permissions() if hasattr(adapter, "fetch_permissions") else {}
        warnings = []
        perm = str(permissions.get("perm") or "")
        if "withdraw" in perm:
            warnings.append("API key has withdraw permission; remove it")
        if permissions.get("enableWithdrawals"):
            warnings.append("API key has withdrawal permission; remove it")
        if permissions.get("enableFutures") is False:
            warnings.append("Binance API key has no futures trading permission")
        if self.credentials is None:
            warnings.append("OS credential backend unavailable; using env fallback")
        return {
            "quality": "ok", "account_id": account_id,
            "exchange": adapter.exchange, "mode": adapter.mode,
            "read_only": adapter.read_only,
            "total_equity": str(snapshot.total_equity),
            "available_balance": str(snapshot.available_balance),
            "permissions": permissions, "warnings": warnings,
        }

    async def portfolio_risk(self, account_id: str) -> dict:
        adapter = self._adapter(account_id)
        snapshot = await adapter.fetch_account()
        await adapter.load_markets()
        positions = []
        tiers: dict[str, list[dict]] = {}
        marks: dict[str, Decimal] = {}
        for pos in snapshot.positions:
            if not pos.symbol:
                continue
            try:
                market = adapter.market(pos.symbol)
                contract = dec(market.get("contractSize") or 1)
            except Exception:  # noqa: BLE001
                contract = Decimal("1")
            qty_base = pos.qty * contract
            mark = pos.mark_price or pos.entry_price
            marks[pos.symbol] = mark
            positions.append({"symbol": pos.symbol, "qty": str(pos.qty),
                              "qty_base": str(qty_base), "mark_price": str(mark)})
            if isinstance(adapter, CcxtAdapter):
                try:
                    tiers[pos.symbol] = await adapter.fetch_position_tiers(
                        pos.symbol, pos.margin_mode.value)
                except Exception:  # noqa: BLE001
                    tiers[pos.symbol] = []
        aggregated = aggregate_maintenance(positions, tiers, marks)
        ratio = margin_ratio(aggregated["maintenance_margin"], snapshot.total_equity)
        by_symbol = {p["symbol"]: p for p in positions}
        total_mm = aggregated["maintenance_margin"]
        for row in aggregated["positions"]:
            pos = by_symbol.get(row["symbol"])
            if pos is None:
                continue
            own = dec(row["maintenance_margin"])
            try:
                estimate = estimate_cross_portfolio_shock(
                    dec(pos["mark_price"]), dec(pos["qty_base"]),
                    snapshot.total_equity, max(Decimal("0"), total_mm - own),
                    dec(row["mmr"]))
                row["liquidation_estimate"] = None if estimate is None else str(estimate)
                row["liquidation_method"] = (
                    "cross-portfolio-shock (other positions held constant; "
                    "fees/funding excluded)")
            except Exception:  # noqa: BLE001
                row["liquidation_estimate"] = None
                row["liquidation_method"] = "unavailable"
        return {
            "quality": "ok" if aggregated["complete"] else "partial",
            "account_id": account_id, "equity": str(snapshot.total_equity),
            "maintenance_margin": str(total_mm),
            "margin_ratio": None if ratio is None else str(ratio),
            "positions": aggregated["positions"],
            "missing": aggregated["missing"],
            "note": "maintenance margin from exchange tiers; fees/funding excluded; "
                    "per-position liquidation is a one-symbol shock estimate",
        }

    async def portfolio(self) -> dict:
        rows = []
        total_equity = Decimal("0")
        available = Decimal("0")
        used = Decimal("0")
        unrealized = Decimal("0")
        for account_id, adapter in self.adapters.items():
            try:
                snapshot = await asyncio.wait_for(adapter.fetch_account(), timeout=20)
                self.repo.record_balance(snapshot)
                self.repo.save_positions(account_id, adapter.exchange, snapshot.positions)
                positions = [self._position_dict(p) for p in snapshot.positions]
                rows.append({
                    "account_id": account_id, "exchange": adapter.exchange,
                    "mode": adapter.mode, "quality": "ok",
                    "total_equity": str(snapshot.total_equity),
                    "wallet_balance": str(snapshot.wallet_balance),
                    "available_balance": str(snapshot.available_balance),
                    "used_margin": str(snapshot.used_margin),
                    "maintenance_margin": str(snapshot.maintenance_margin),
                    "margin_ratio": None if snapshot.margin_ratio is None
                    else str(snapshot.margin_ratio),
                    "unrealized_pnl": str(snapshot.unrealized_pnl),
                    "positions": positions,
                })
                total_equity += snapshot.total_equity
                available += snapshot.available_balance
                used += snapshot.used_margin
                unrealized += snapshot.unrealized_pnl
            except Exception as exc:  # noqa: BLE001
                rows.append({"account_id": account_id, "exchange": adapter.exchange,
                             "mode": adapter.mode, "quality": "error",
                             "error": f"{type(exc).__name__}: {exc}", "positions": []})
        return {
            "quality": "ok" if all(r.get("quality") == "ok" for r in rows) else "partial",
            "ts": int(time.time() * 1000), "accounts": rows,
            "totals": {"total_equity": str(total_equity),
                       "available_balance": str(available),
                       "used_margin": str(used),
                       "unrealized_pnl": str(unrealized),
                       "positions": sum(len(r.get("positions") or []) for r in rows)},
        }

    async def account(self, account_id: str) -> dict:
        adapter = self._adapter(account_id)
        snap = await adapter.fetch_account()
        self.repo.record_balance(snap)
        self.repo.save_positions(account_id, adapter.exchange, snap.positions)
        return {"quality": "ok", "account_id": account_id,
                "exchange": adapter.exchange, "mode": adapter.mode,
                "total_equity": str(snap.total_equity),
                "available_balance": str(snap.available_balance),
                "used_margin": str(snap.used_margin),
                "maintenance_margin": str(snap.maintenance_margin),
                "margin_ratio": None if snap.margin_ratio is None else str(snap.margin_ratio),
                "unrealized_pnl": str(snap.unrealized_pnl),
                "positions": [self._position_dict(p) for p in snap.positions]}

    @staticmethod
    def _position_dict(p) -> dict:
        mark = p.mark_price or p.entry_price
        notional = abs(p.qty) * (p.contract_size or Decimal("1")) * mark
        margin = notional / max(Decimal("1"), p.leverage)
        pnl = p.unrealized_pnl
        roe = None
        if pnl is not None and margin > 0:
            roe = pnl / margin
        return {"symbol": p.symbol, "qty": str(p.qty), "entry_price": str(p.entry_price),
                "mark_price": None if p.mark_price is None else str(p.mark_price),
                "contract_size": str(p.contract_size),
                "leverage": str(p.leverage), "margin_mode": p.margin_mode.value,
                "notional": str(notional), "margin": str(margin),
                "roe": None if roe is None else str(roe),
                "unrealized_pnl": None if p.unrealized_pnl is None else str(p.unrealized_pnl),
                "liquidation_price": None if p.liquidation_price is None else str(p.liquidation_price)}

    async def positions(self, account_id: str) -> list[dict]:
        adapter = self._adapter(account_id)
        rows = await adapter.fetch_positions()
        self.repo.save_positions(account_id, adapter.exchange, rows)
        return [self._position_dict(p) for p in rows]

    async def orders(self, account_id: str, limit: int = 100, *,
                     symbol: Optional[str] = None, since: Optional[int] = None,
                     until: Optional[int] = None) -> list[dict]:
        return [self._order_dict(o) for o in self.repo.list_orders(
            account_id=account_id, limit=limit, symbol=symbol,
            since=since, until=until)]

    @staticmethod
    def _order_dict(order) -> dict:
        return {
            "local_id": order.local_id, "account_id": order.account_id,
            "exchange": order.exchange, "symbol": order.symbol,
            "client_order_id": order.client_order_id,
            "exchange_order_id": order.exchange_order_id,
            "side": order.side.value, "type": order.order_type.value,
            "status": order.status.value, "qty": str(order.qty),
            "price": None if order.price is None else str(order.price),
            "filled_qty": str(order.filled_qty),
            "avg_price": None if order.avg_price is None else str(order.avg_price),
            "leverage": str(order.leverage), "margin_mode": order.margin_mode.value,
            "reduce_only": order.reduce_only,
            "strategy_tag": order.strategy_tag,
            "reason": order.reason,
            "stop_loss": None if order.stop_loss is None else str(order.stop_loss),
            "take_profit": None if order.take_profit is None else str(order.take_profit),
            "created_at": order.created_at, "updated_at": order.updated_at,
        }

    def _parse_intent(self, payload: dict) -> tuple[CcxtAdapter, OrderIntent]:
        account_id = str(payload.get("account_id") or "okx-demo")
        adapter = self._adapter(account_id)
        try:
            side = Side(str(payload.get("side") or "").lower())
            order_type = OrderType(str(payload.get("type") or "limit").lower())
            qty = dec(payload.get("qty"))
            price = dec(payload.get("price")) if payload.get("price") not in (None, "") else None
            leverage = dec(payload.get("leverage") or 1)
            margin_mode = MarginMode(str(payload.get("margin_mode") or "cross"))
            stop_loss = dec(payload.get("stop_loss")) if payload.get("stop_loss") not in (None, "") else None
            take_profit = dec(payload.get("take_profit")) if payload.get("take_profit") not in (None, "") else None
        except ValueError as exc:
            raise TradingServiceError(f"invalid order parameter: {exc}") from exc
        if not payload.get("symbol"):
            raise TradingServiceError("symbol required")
        intent = OrderIntent(
            account_id=account_id, exchange=adapter.exchange,
            symbol=str(payload["symbol"]), side=side, order_type=order_type,
            qty=qty, price=price, leverage=leverage, margin_mode=margin_mode,
            position_side=PositionSide.BOTH,
            reduce_only=bool(payload.get("reduce_only", False)),
            time_in_force=TimeInForce(str(payload.get("time_in_force") or "GTC")),
            stop_loss=stop_loss, take_profit=take_profit,
            client_order_id=str(payload.get("client_order_id") or ""),
            strategy_tag=str(payload.get("strategy_tag") or ""),
            reason=str(payload.get("reason") or ""),
        )
        return adapter, intent

    async def _risk_context(self, adapter: CcxtAdapter, intent: OrderIntent) -> RiskContext:
        await adapter.load_markets()
        market = adapter.market(intent.symbol)
        if market.get("contract") and not market.get("contractSize"):
            raise TradingServiceError("contract size unavailable")
        intent.metadata["contract_size"] = str(market.get("contractSize") or 1)
        account = await adapter.fetch_account()
        positions = account.positions
        open_orders = await adapter.fetch_open_orders()
        quote_price = intent.price
        quote_ts = None
        if quote_price is None:
            ticker = await adapter.fetch_ticker(intent.symbol)
            quote_price = dec(ticker.get("last"))
            quote_ts = ticker.get("timestamp")
            if quote_ts is None:
                raise TradingServiceError("quote timestamp unavailable")
        today_start = int((time.time() // 86400) * 86400 * 1000)
        try:
            today_fills = [f for f in self.repo.list_account_fills(
                intent.account_id, limit=5000) if int(f.get("ts") or 0) >= today_start]
            realized_today = sum((leg["pnl"] for leg in closed_legs(today_fills)),
                                 Decimal("0"))
        except Exception as exc:
            raise TradingServiceError("daily risk history unavailable") from exc
        return RiskContext(account=account, quote_price=quote_price,
                           quote_ts=quote_ts, open_orders=len(open_orders),
                           positions=positions, realized_pnl_today=realized_today)

    async def market_depth(self, account_id: str, symbol: str, limit: int = 15) -> dict:
        adapter = self._adapter(account_id)
        try:
            await adapter.load_markets()
            book = await adapter.fetch_order_book(symbol, limit=limit)
            trades = await adapter.fetch_recent_trades(symbol, limit=min(limit, 30))
            market = adapter.market(symbol)
            return {
                "quality": "ok", "account_id": account_id, "symbol": symbol,
                "contract_size": str(market.get("contractSize") or 1),
                "bids": [[str(level[0]), str(level[1])]
                         for level in (book.get("bids") or [])[:limit]],
                "asks": [[str(level[0]), str(level[1])]
                         for level in (book.get("asks") or [])[:limit]],
                "trades": [{"price": str(t.get("price")), "amount": str(t.get("amount")),
                            "side": t.get("side"), "ts": t.get("timestamp")}
                           for t in (trades or [])[:30]],
                "ts": max(int(book.get("timestamp") or 0), int((trades[0] if trades else {}).get("timestamp") or 0)) or None,
            }
        except Exception as exc:  # noqa: BLE001
            return {"quality": "unsupported", "account_id": account_id,
                    "symbol": symbol, "error": f"{type(exc).__name__}: {exc}"}

    async def preview(self, payload: dict) -> dict:
        adapter, intent = self._parse_intent(payload)
        ctx = await self._risk_context(adapter, intent)
        decision = self.risk.check(intent, ctx)
        fee_rate = Decimal("0.0005")
        stop_loss_risk = None
        if intent.stop_loss is not None and ctx.quote_price is not None:
            contract_size = dec(intent.metadata.get("contract_size") or 1)
            stop_loss_risk = str(abs(ctx.quote_price - intent.stop_loss)
                                 * intent.qty * contract_size)
        liquidation_price = None
        liquidation_method = ""
        mmr_rate = None
        if (decision.allowed and ctx.quote_price is not None
                and getattr(adapter, "exchange", "") == "okx"):
            try:
                contract_size = dec(intent.metadata.get("contract_size") or 1)
                tiers = await adapter.fetch_position_tiers(
                    intent.symbol, intent.margin_mode.value)
                tier = pick_tier(tiers, intent.qty)
                if tier is not None:
                    mmr_rate = dec(tier.get("mmr"))
                    if intent.margin_mode == MarginMode.ISOLATED:
                        liquidation_price = str(estimate_isolated_liquidation(
                            ctx.quote_price, intent.qty, contract_size, intent.leverage,
                            intent.side.value, mmr_rate))
                        liquidation_method = "isolated-tier-mm-estimate (fees/funding excluded)"
                    elif not ctx.positions:
                        qty_base = intent.qty * contract_size
                        cross = estimate_cross_liquidation(
                            ctx.quote_price, qty_base, ctx.account.total_equity,
                            intent.side.value, mmr_rate)
                        liquidation_price = None if cross is None else str(cross)
                        liquidation_method = ("cross-tier-mm-estimate (one position; "
                                              "fees/funding/other positions excluded)"
                                              if cross is not None
                                              else "no liquidation at this leverage")
                    else:
                        liquidation_method = ("unavailable: cross margin with existing "
                                              "positions requires full portfolio model")
            except Exception as exc:  # noqa: BLE001
                liquidation_method = f"unavailable: {type(exc).__name__}"
        if liquidation_price is None and not liquidation_method:
            liquidation_method = "unavailable: maintenance-margin tier/cross-margin model required"
        return {"quality": "ok", "decision": decision.to_dict(),
                "symbol": intent.symbol, "side": intent.side.value,
                "qty": str(intent.qty), "price": None if intent.price is None else str(intent.price),
                "quote_price": None if ctx.quote_price is None else str(ctx.quote_price),
                "open_orders": ctx.open_orders,
                "positions": len(ctx.positions),
                "estimated_taker_fee": str(decision.notional * fee_rate),
                "estimated_stop_loss": stop_loss_risk,
                "available_balance": str(ctx.account.available_balance),
                "used_margin": str(ctx.account.used_margin),
                "maintenance_margin": str(ctx.account.maintenance_margin),
                "margin_ratio": None if ctx.account.margin_ratio is None
                else str(ctx.account.margin_ratio),
                "liquidation_price": liquidation_price,
                "liquidation_method": liquidation_method,
                "maintenance_margin_rate": None if mmr_rate is None else str(mmr_rate),
                "realized_pnl_today": str(ctx.realized_pnl_today),
                "max_daily_loss": str(self.limits.max_daily_loss)}

    def _check_duplicate(self, intent: OrderIntent) -> None:
        try:
            window_ms = int(env("TRADING_DUPLICATE_WINDOW_MS", "2000"))
        except ValueError:
            window_ms = 2000
        if window_ms <= 0:
            return
        now = int(time.time() * 1000)
        open_states = ["CREATED", "VALIDATING", "SUBMITTING", "ACKNOWLEDGED",
                       "OPEN", "PARTIALLY_FILLED", "CANCEL_PENDING", "UNKNOWN"]
        rows = self.repo.list_orders(account_id=intent.account_id,
                                     statuses=open_states, limit=100)
        for row in rows:
            if now - row.created_at > window_ms:
                continue
            if (row.symbol == intent.symbol and row.side == intent.side
                    and row.order_type == intent.order_type
                    and row.qty == intent.qty and row.price == intent.price
                    and row.reduce_only == intent.reduce_only):
                raise TradingServiceError(
                    "duplicate order blocked: identical order is already in flight")

    async def submit(self, payload: dict) -> dict:
        adapter, intent = self._parse_intent(payload)
        ctx = await self._risk_context(adapter, intent)
        if self._adapter(intent.account_id) is not adapter:
            raise TradingServiceError("account changed during risk evaluation")
        if not self.repo.get_by_client_id(intent.account_id, intent.client_order_id):
            self._check_duplicate(intent)
        om = OrderManager(self.repo, adapter, self.risk, self.bus)
        order = await om.submit(intent, ctx)
        quality = ("rejected" if order.status == OrderStatus.REJECTED
                   else "unknown" if order.status == OrderStatus.UNKNOWN else "ok")
        return {"quality": quality, "order": self._order_dict(order)}

    def capabilities(self) -> list[dict]:
        return [capabilities_for(a.exchange, a.mode) for a in self.adapters.values()]

    async def modify_order(self, account_id: str, local_id: str, payload: dict) -> dict:
        adapter = self._adapter(account_id)
        order = self.repo.get_order(local_id)
        if order is None or order.account_id != account_id:
            raise TradingServiceError("order not found")
        try:
            price = dec(payload.get("price") or order.price)
            qty = dec(payload.get("qty") or order.qty)
        except ValueError as exc:
            raise TradingServiceError("price/qty must be numeric") from exc
        intent = OrderIntent(
            account_id=account_id, exchange=adapter.exchange, symbol=order.symbol,
            side=order.side, order_type=order.order_type, qty=qty, price=price,
            leverage=order.leverage, margin_mode=order.margin_mode,
            reduce_only=order.reduce_only, time_in_force=order.time_in_force,
            client_order_id=f"modify-{order.local_id}", reason="modify",
        )
        ctx = await self._risk_context(adapter, intent)
        decision = self.risk.check(intent, ctx)
        self.repo.record_risk_event(account_id, order.symbol, decision.allowed,
                                    decision.rule, decision.detail, decision.to_dict())
        if not decision.allowed:
            raise TradingServiceError(f"risk rejected: {decision.detail}")
        om = OrderManager(self.repo, adapter, self.risk, self.bus)
        updated = await om.modify(local_id, price=price, qty=qty)
        return {"quality": "ok", "order": self._order_dict(updated)}

    async def cancel_all(self, account_id: str, symbol: Optional[str] = None) -> dict:
        adapter = self._adapter(account_id)
        rows = []
        try:
            rows = await adapter.cancel_all_orders(symbol)
        except Exception as exc:  # noqa: BLE001 - fall back to per-order cancel
            log.info("exchange cancel_all unsupported, using per-order: %s", exc)
        local_orders = self.repo.list_orders(
            account_id=account_id,
            symbol=symbol, statuses=["ACKNOWLEDGED", "OPEN", "PARTIALLY_FILLED", "CANCEL_PENDING"])
        om = OrderManager(self.repo, adapter, self.risk, self.bus)
        for order in local_orders:
            if order.exchange_order_id:
                try:
                    await om.cancel(order.local_id)
                except Exception as exc:  # noqa: BLE001
                    log.warning("cancel all local %s: %s", order.local_id, exc)
        return {"quality": "ok", "canceled": len(rows or [])}

    async def close_position(self, payload: dict) -> dict:
        account_id = str(payload.get("account_id") or "okx-demo")
        symbol = str(payload.get("symbol") or "")
        adapter = self._adapter(account_id)
        await adapter.load_markets()
        positions = await adapter.fetch_positions()
        pos = next((p for p in positions if p.symbol == symbol), None)
        if pos is None or pos.qty == 0:
            raise TradingServiceError(f"no open position: {symbol}")
        total = abs(pos.qty)
        try:
            fraction = dec(payload.get("fraction", 1))
            explicit = payload.get("qty")
            qty = dec(explicit) if explicit not in (None, "") else total * fraction
        except ValueError as exc:
            raise TradingServiceError("qty/fraction must be numeric") from exc
        if qty <= 0 or qty > total:
            raise TradingServiceError(f"close qty must be in (0,{total}]")
        side = Side.SELL if pos.qty > 0 else Side.BUY
        close_intent = {
            "account_id": account_id, "symbol": symbol, "side": side.value,
            "type": "market", "qty": str(qty), "leverage": str(pos.leverage),
            "margin_mode": pos.margin_mode.value, "reduce_only": True,
            "client_order_id": str(payload.get("client_order_id") or ""),
            "reason": "close_position" + ("" if qty == total else " partial"),
        }
        return await self.submit(close_intent)

    async def cancel(self, account_id: str, local_id: str) -> dict:
        adapter = self._adapter(account_id)
        om = OrderManager(self.repo, adapter, self.risk, self.bus)
        order = await om.cancel(local_id)
        return {"quality": "ok", "order": self._order_dict(order)}

    async def _on_private_order(self, account_id: str, raw: dict) -> None:
        exchange_id = str(raw.get("id") or raw.get("orderId") or "")
        if not exchange_id:
            return
        local = self.repo.get_by_exchange_id(account_id, exchange_id)
        adapter = self._adapter(account_id)
        if local is not None:
            manager = OrderManager(self.repo, adapter, self.risk, self.bus)
            manager.apply_exchange_order(local, raw, reason="private websocket")
            return
        # An order created outside FinPulse: import via REST reconciliation.
        # The periodic reconciler imports external orders in one account snapshot.

    async def _on_private_positions(self, account_id: str, rows: list[dict]) -> None:
        adapter = self._adapter(account_id)
        valid_rows = [row for row in rows if row.get("symbol")
                      and row.get("contracts", row.get("amount")) not in (None, "")]
        positions = positions_from_ccxt(account_id, adapter.exchange, valid_rows)
        self.repo.save_positions(account_id, adapter.exchange, positions,
                                 updated_symbols={row["symbol"] for row in valid_rows})

    def _ensure_external_order(self, account_id: str, trade: dict) -> Optional[str]:
        exchange_id = str(trade.get("order") or "")
        if not exchange_id:
            return None
        local = self.repo.get_by_exchange_id(account_id, exchange_id)
        if local is not None:
            return local.local_id
        adapter = self._adapter(account_id)
        symbol = str(trade.get("symbol") or "")
        amount = dec(trade.get("amount"))
        price = dec(trade.get("price"))
        side = Side(str(trade.get("side") or "buy").lower())
        order = OrderState(
            local_id=f"ext-{uuid.uuid4().hex}", account_id=account_id,
            exchange=adapter.exchange, symbol=symbol,
            client_order_id=f"external-{exchange_id}", exchange_order_id=exchange_id,
            side=side, order_type=OrderType("market"),
            qty=amount, price=price, status=OrderStatus.FILLED,
            filled_qty=amount, avg_price=price,
            strategy_tag="external", reason="external fill import", raw=trade,
        )
        self.repo.save_order(order)
        self.repo.add_event(order.local_id, None, OrderStatus.FILLED.value,
                            reason="external fill imported", data={"trade_id": trade.get("id")})
        self.repo.record_audit("trading.external_fill", target=order.local_id,
                               payload={"exchange_id": exchange_id, "symbol": symbol})
        return order.local_id

    async def sync_fills(self, account_id: str, limit: int = 100) -> int:
        adapter = self._adapter(account_id)
        await adapter.load_markets()
        # OKX accepts limit <= 100; callers may ask for more local fills.
        trades = await adapter.fetch_my_trades(limit=max(1, min(int(limit), 100)))
        written = 0
        for trade in trades:
            order_id = str(trade.get("order") or "")
            if not order_id:
                continue
            local_id = self._ensure_external_order(account_id, trade)
            if local_id is None:
                continue
            local = self.repo.get_order(local_id)
            if local is None:
                continue
            fee = trade.get("fee") or {}
            qty = dec(trade.get("amount"))
            price = dec(trade.get("price"))
            try:
                market = adapter.market(str(trade.get("symbol") or local.symbol))
                contract_size = dec(market.get("contractSize") or 1)
            except Exception:  # noqa: BLE001
                contract_size = Decimal("1")
            fill = Fill(
                order_local_id=local.local_id,
                exchange_fill_id=str(trade.get("id") or ""),
                qty=qty, price=price,
                fee=dec(fee.get("cost") or 0),
                fee_currency=str(fee.get("currency") or ""),
                contract_size=contract_size,
                notional=qty * contract_size * price,
                ts=int(trade.get("timestamp") or 0),
                raw=trade,
            )
            if fill.exchange_fill_id and self.repo.add_fill(fill):
                written += 1
        return written

    def tag_performance(self, account_id: Optional[str] = None) -> dict:
        notes_by_order = {n["local_id"]: n for n in self.repo.list_notes(limit=2000)}
        fill_notes = {n["exchange_fill_id"]: n for n in self.repo.list_fill_notes(limit=5000)}
        orders = self.repo.list_orders(account_id=account_id, limit=5000)
        order_by_id = {o.local_id: o for o in orders}
        if account_id:
            fills = self.repo.list_account_fills(account_id, limit=5000)
        else:
            fills = []
            for order in orders:
                for fill in self.repo.list_fills(order.local_id):
                    fill["local_id"] = order.local_id
                    fill["account_id"] = order.account_id
                    fill["symbol"] = order.symbol
                    fill["side"] = fill.get("side") or order.side.value
                    fills.append(fill)
        tags: dict[str, dict] = {}
        order_sets: dict[str, set] = {}

        def tags_for(fill: dict) -> list[str]:
            direct = fill_notes.get(str(fill.get("exchange_fill_id") or ""))
            if direct is not None:
                return [str(t) for t in direct.get("tags") or []]
            note = notes_by_order.get(str(fill.get("local_id") or ""))
            return [str(t) for t in (note.get("tags") if note else []) or []]

        for fill in fills:
            order = order_by_id.get(str(fill.get("local_id") or ""))
            if order is None:
                continue
            notional = (dec(fill["notional"]) if fill.get("notional")
                        and dec(fill["notional"]) > 0
                        else dec(fill["qty"]) * dec(fill["price"]))
            fee = abs(dec(fill.get("fee") or 0)) if fill.get("fee_currency") == "USDT" else Decimal("0")
            for tag in tags_for(fill):
                slot = tags.setdefault(tag, {
                    "tag": tag, "orders": 0, "fills": 0,
                    "volume_usdt": Decimal("0"), "fees_usdt": Decimal("0"),
                    "realized_pnl": Decimal("0"), "wins": 0, "losses": 0,
                    "symbols": set(),
                })
                slot["fills"] += 1
                slot["volume_usdt"] += notional
                slot["fees_usdt"] += fee
                slot["symbols"].add(order.symbol)
                order_sets.setdefault(tag, set()).add(order.local_id)

        for leg in closed_legs(fills):
            fill = next((f for f in fills
                         if f.get("exchange_fill_id") == leg.get("exchange_fill_id")), None)
            if fill is None:
                continue
            pnl = leg["pnl"]
            for tag in tags_for(fill):
                slot = tags.get(tag)
                if slot is None:
                    continue
                slot["realized_pnl"] += pnl
                if pnl > 0:
                    slot["wins"] += 1
                elif pnl < 0:
                    slot["losses"] += 1

        rows = []
        for tag, slot in tags.items():
            slot["orders"] = len(order_sets.get(tag, set()))
            slot["symbols"] = sorted(slot["symbols"])
            slot["volume_usdt"] = str(slot["volume_usdt"])
            slot["fees_usdt"] = str(slot["fees_usdt"])
            slot["realized_pnl"] = str(slot["realized_pnl"])
            closed = slot["wins"] + slot["losses"]
            slot["win_rate"] = (slot["wins"] / closed) if closed else None
            rows.append(slot)
        rows.sort(key=lambda r: (r["fills"], r["orders"]), reverse=True)
        return {"quality": "ok", "tags": rows, "count": len(rows),
                "note": "fill-level tags override order-level tags; PnL on closing leg"}

    def fill_note(self, exchange_fill_id: str) -> Optional[dict]:
        return self.repo.get_fill_note(exchange_fill_id)

    def save_fill_note(self, exchange_fill_id: str, payload: dict) -> dict:
        if self.repo.get_fill(exchange_fill_id) is None:
            raise TradingServiceError("fill not found")
        tags = payload.get("tags") or []
        if not isinstance(tags, list):
            tags = [str(tags)]
        self.repo.save_fill_note(exchange_fill_id,
                                note=str(payload.get("note") or ""),
                                tags=[str(t) for t in tags])
        return self.repo.get_fill_note(exchange_fill_id) or {}

    def stats(self, account_id: str) -> dict:
        orders = self.repo.list_orders(account_id=account_id, limit=5000)
        fills = self.repo.list_account_fills(account_id, limit=5000)
        balances = self.repo.list_balances(account_id, limit=5000)
        by_status: dict[str, int] = {}
        for o in orders:
            by_status[o.status.value] = by_status.get(o.status.value, 0) + 1
        volume = Decimal("0")
        fees = Decimal("0")
        buy_volume = Decimal("0")
        sell_volume = Decimal("0")
        for f in fills:
            notional = dec(f.get("notional") or 0)
            if notional <= 0:
                notional = dec(f["qty"]) * dec(f["price"])
            volume += notional
            if f["fee_currency"] == "USDT":
                fees += abs(dec(f["fee"]))
            if f["side"] == "buy":
                buy_volume += notional
            else:
                sell_volume += notional
        first_equity = dec(balances[0]["total_equity"]) if balances else None
        last_equity = dec(balances[-1]["total_equity"]) if balances else None
        positions = self.repo.list_positions(account_id)
        pnl = realized_pnl(fills)
        equities = [dec(b["total_equity"]) for b in balances]
        dd = max_drawdown(equities) if equities else Decimal("0")
        return {
            "quality": "ok", "account_id": account_id,
            "orders": len(orders), "orders_by_status": by_status,
            "fills": len(fills),
            "volume_usdt": str(volume),
            "fees_usdt": str(fees),
            "buy_volume_usdt": str(buy_volume),
            "sell_volume_usdt": str(sell_volume),
            "positions": len(positions),
            "equity_first": None if first_equity is None else str(first_equity),
            "equity_last": None if last_equity is None else str(last_equity),
            "equity_change": None if first_equity is None or last_equity is None
            else str(last_equity - first_equity),
            "equity_points": len(balances),
            "latest_balance_ts": balances[-1]["ts"] if balances else None,
            "realized_pnl": str(pnl["realized_pnl"]),
            "closed_trades": pnl["closed_trades"],
            "wins": pnl["wins"], "losses": pnl["losses"],
            "win_rate": pnl["win_rate"],
            "profit_factor": None if pnl["profit_factor"] is None else str(pnl["profit_factor"]),
            "avg_win": None if pnl["avg_win"] is None else str(pnl["avg_win"]),
            "avg_loss": None if pnl["avg_loss"] is None else str(pnl["avg_loss"]),
            "equity_max_drawdown": str(dd),
            "note": "equity_change is not cash-flow adjusted; PnL uses average-cost fills",
        }

    async def fills(self, account_id: str, limit: int = 100, *,
                    symbol: Optional[str] = None, since: Optional[int] = None,
                    until: Optional[int] = None) -> list[dict]:
        try:
            await self.sync_fills(account_id, limit=max(limit, 100))
        except Exception as exc:  # noqa: BLE001 - local fills remain readable
            log.warning("sync fills %s failed: %s", account_id, exc)
        return self.repo.list_account_fills(account_id, limit=limit, symbol=symbol,
                                            since=since, until=until)

    def export(self, account_id: str, kind: str = "orders", fmt: str = "csv",
               *, symbol: Optional[str] = None, since: Optional[int] = None,
               until: Optional[int] = None, limit: int = 5000) -> tuple[str, str, str]:
        if kind == "orders":
            rows = [self._order_dict(o) for o in self.repo.list_orders(
                account_id=account_id, limit=limit, symbol=symbol,
                since=since, until=until)]
        elif kind == "fills":
            rows = self.repo.list_account_fills(
                account_id, limit=limit, symbol=symbol, since=since, until=until)
        else:
            raise TradingServiceError("kind must be orders or fills")
        stem = f"finpulse-{account_id}-{kind}"
        if fmt == "json":
            import json
            return json.dumps(rows, ensure_ascii=False, indent=2), "application/json", f"{stem}.json"
        if fmt != "csv":
            raise TradingServiceError("format must be csv or json")
        fields = (["local_id", "account_id", "exchange", "symbol", "client_order_id",
                   "exchange_order_id", "side", "type", "status", "qty", "price",
                   "filled_qty", "avg_price", "leverage", "margin_mode", "reduce_only",
                   "stop_loss", "take_profit", "created_at", "updated_at"]
                  if kind == "orders" else
                  ["exchange_fill_id", "qty", "price", "fee", "fee_currency",
                   "contract_size", "notional", "ts", "local_id", "account_id",
                   "exchange", "symbol", "side", "order_type"])
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
        return out.getvalue(), "text/csv; charset=utf-8", f"{stem}.csv"

    def credentials_status(self) -> dict:
        if self.credentials is None:
            return {"backend": "unavailable", "available": False, "env_fallback": True}
        return self.credentials.status()

    def set_credentials(self, account_id: str, payload: dict) -> None:
        if self.credentials is None:
            raise TradingServiceError("OS credential backend unavailable")
        creds = CredentialSet(str(payload.get("api_key") or ""),
                              str(payload.get("secret") or ""),
                              str(payload.get("passphrase") or ""))
        self.credentials.set(account_id, creds)
        self.repo.record_audit("trading.credentials.set", target=account_id,
                               detail="stored in OS credential backend")

    def delete_credentials(self, account_id: str) -> None:
        if self.credentials is None:
            raise TradingServiceError("OS credential backend unavailable")
        self.credentials.delete(account_id)
        self.repo.record_audit("trading.credentials.delete", target=account_id)

    def notes(self, limit: int = 100) -> list[dict]:
        return self.repo.list_notes(limit)

    def note(self, local_id: str) -> Optional[dict]:
        return self.repo.get_note(local_id)

    def save_note(self, local_id: str, payload: dict) -> dict:
        order = self.repo.get_order(local_id)
        if order is None:
            raise TradingServiceError("order not found")
        tags = payload.get("tags") or []
        if not isinstance(tags, list):
            tags = [str(tags)]
        self.repo.save_note(local_id, note=str(payload.get("note") or ""),
                            reason=str(payload.get("reason") or ""),
                            tags=[str(t) for t in tags],
                            screenshot=str(payload.get("screenshot") or ""))
        return self.repo.get_note(local_id) or {}

    def set_emergency_stop(self, enabled: bool) -> dict:
        self.limits.emergency_stop = bool(enabled)
        self.repo.set_meta("emergency_stop", "1" if enabled else "0")
        self.repo.record_audit("trading.emergency_stop",
                               detail="enabled" if enabled else "disabled")
        return {"quality": "ok", "emergency_stop": self.limits.emergency_stop}

    def chart_snapshot(self, symbol: str) -> dict:
        positions = [p for p in self.repo.list_positions() if p["symbol"] == symbol]
        open_statuses = ["CREATED", "VALIDATING", "SUBMITTING", "ACKNOWLEDGED",
                         "OPEN", "PARTIALLY_FILLED", "CANCEL_PENDING", "UNKNOWN"]
        orders = [o for o in self.repo.list_orders(statuses=open_statuses, limit=500)
                  if o.symbol == symbol]
        conditionals = [c for c in self.repo.list_conditionals(statuses=["ARMED", "TRIGGERING"])
                        if c["symbol"] == symbol]
        return {"quality": "ok", "symbol": symbol,
                "positions": [{"account_id": p["account_id"], "qty": p["qty"],
                               "entry_price": p["entry_price"], "mark_price": p["mark_price"],
                               "liquidation_price": p["liquidation_price"],
                               "leverage": p["leverage"]} for p in positions],
                "orders": [self._order_dict(o) for o in orders],
                "conditionals": [{"id": c["id"], "account_id": c["account_id"],
                                  "side": c["side"], "trigger_price": c["trigger_price"],
                                  "direction": c["trigger_direction"],
                                  "kind": c["kind"], "native": c["native"]}
                                 for c in conditionals]}

    async def _paper_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            for adapter in self.adapters.values():
                if isinstance(adapter, PaperAdapter):
                    try:
                        await adapter.poll_fills()
                    except Exception as exc:  # noqa: BLE001
                        log.warning("paper matching failed: %s", exc)

    async def _conditional_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            try:
                await self.check_conditionals()
                await self.sync_native_conditionals()
            except Exception as exc:  # noqa: BLE001
                log.warning("conditional monitor failed: %s", exc)

    async def check_conditionals(self) -> int:
        triggered = 0
        rows = [r for r in self.repo.list_conditionals(statuses=["ARMED"])
                if not r.get("native")]
        for row in rows:
            try:
                result = self.price_provider(row["symbol"])
                if asyncio.iscoroutine(result):
                    result = await result
                price = dec(result[0] if isinstance(result, (tuple, list)) else result)
                if not price.is_finite() or price <= 0:
                    continue
                trigger = dec(row["trigger_price"])
                hit = (row["trigger_direction"] == "above" and price >= trigger) or (
                    row["trigger_direction"] == "below" and price <= trigger)
                if not hit:
                    continue
                self.repo.update_conditional(row["id"], status="TRIGGERING")
                payload = {
                    "account_id": row["account_id"], "symbol": row["symbol"],
                    "side": row["side"], "type": row["order_type"],
                    "qty": row["qty"],
                    "price": row.get("limit_price") or None,
                    "reduce_only": bool(row["reduce_only"]),
                    "reason": f"conditional {row['id']}",
                    "client_order_id": row["id"],
                }
                order_result = await self.submit(payload)
                order = order_result.get("order") or {}
                rejected = order.get("status") in ("REJECTED", "EXPIRED", "CANCELED")
                status = "FAILED" if rejected or not order.get("local_id") else "TRIGGERED"
                if order.get("status") == "UNKNOWN":
                    status = "UNKNOWN"
                self.repo.update_conditional(
                    row["id"], status=status,
                    linked_local_id=order.get("local_id"),
                    error=("triggered order not created" if not order.get("local_id")
                           else f"triggered order {order.get('status')}" if rejected else ""),
                    triggered_at=int(time.time() * 1000))
                triggered += 1
            except Exception as exc:  # noqa: BLE001
                self.repo.update_conditional(row["id"], status="FAILED",
                                             error=f"{type(exc).__name__}: {exc}",
                                             triggered_at=int(time.time() * 1000))
        return triggered

    async def sync_native_conditionals(self) -> int:
        rows = [r for r in self.repo.list_conditionals(statuses=["ARMED", "TRIGGERING", "UNKNOWN"])
                if r.get("native")]
        if not rows:
            return 0
        by_account: dict[str, list[dict]] = {}
        for row in rows:
            by_account.setdefault(row["account_id"], []).append(row)
        pending_ids: set[tuple[str, str]] = set()
        for account_id in by_account:
            adapter = self.adapters.get(account_id)
            if not isinstance(adapter, CcxtAdapter) or adapter.exchange != "okx":
                continue
            for ord_type in ("trigger", "move_order_stop"):
                try:
                    for raw in await adapter.fetch_native_algo_orders(ord_type):
                        pending_ids.add((account_id, str(raw.get("algoId") or "")))
                except Exception as exc:  # noqa: BLE001
                    log.debug("native algo sync %s %s: %s", account_id, ord_type, exc)
        for row in rows:
            adapter = self.adapters.get(row["account_id"])
            if not isinstance(adapter, CcxtAdapter):
                continue
            if not row.get("algo_id"):
                try:
                    raw = await adapter.fetch_native_by_client_id(row["id"])
                except Exception:
                    continue
                row["algo_id"] = str(raw["algoId"])
                self.repo.update_conditional(row["id"], algo_id=row["algo_id"])
            if (row["account_id"], row["algo_id"]) in pending_ids:
                if row["status"] == "UNKNOWN":
                    self.repo.update_conditional(row["id"], status="ARMED", error="")
                continue
            state = ""
            if isinstance(adapter, CcxtAdapter):
                try:
                    history = await adapter.fetch_native_algo_history(
                        "move_order_stop" if row.get("kind") == "trailing" else "trigger",
                        row["algo_id"])
                    match = next((item for item in history if str(item.get("algoId")) == row["algo_id"]), {})
                    state = str(match.get("state") or "")
                except Exception as exc:  # noqa: BLE001
                    log.debug("algo history %s: %s", row["algo_id"], exc)
            if state in ("effective", "partially_effective"):
                self.repo.update_conditional(row["id"], status="TRIGGERED",
                                             error="", triggered_at=int(time.time() * 1000))
            elif state in ("canceled", "order_failed"):
                self.repo.update_conditional(
                    row["id"], status="CANCELED" if state == "canceled" else "FAILED",
                    error="" if state == "canceled" else "exchange order failed",
                    triggered_at=int(time.time() * 1000))
            elif not state:
                self.repo.update_conditional(
                    row["id"], status="UNKNOWN",
                    error="native algo no longer pending; history not found")
        return len(rows)

    async def create_conditional(self, payload: dict) -> dict:
        account_id = str(payload.get("account_id") or "okx-demo")
        adapter = self._adapter(account_id)
        side = str(payload.get("side") or "").lower()
        if side not in ("buy", "sell"):
            raise TradingServiceError("side must be buy or sell")
        native = bool(payload.get("native", False))
        kind = str(payload.get("kind") or "trigger").lower()
        if kind not in ("trigger", "trailing"):
            raise TradingServiceError("kind must be trigger or trailing")
        if native and not isinstance(adapter, CcxtAdapter):
            raise TradingServiceError("native conditional requires an exchange adapter")
        if native and adapter.exchange != "okx":
            raise TradingServiceError("native conditional/trailing currently supports OKX only")
        try:
            qty = dec(payload.get("qty"))
            trigger = dec(payload.get("trigger_price") or 0)
        except ValueError as exc:
            raise TradingServiceError("qty/trigger_price must be numeric") from exc
        if qty <= 0:
            raise TradingServiceError("qty must be positive")
        direction = str(payload.get("direction") or "below").lower()
        if direction not in ("above", "below"):
            raise TradingServiceError("direction must be above or below")
        order_type = str(payload.get("type") or "market").lower()
        if order_type not in ("market", "limit"):
            raise TradingServiceError("type must be market or limit")
        limit_price = payload.get("limit_price")
        if order_type == "limit" and not limit_price:
            raise TradingServiceError("limit_price required for limit conditional")
        callback_ratio = payload.get("trailing_percent")
        if kind == "trailing":
            try:
                callback = float(callback_ratio or 0)
            except (TypeError, ValueError) as exc:
                raise TradingServiceError("trailing_percent invalid") from exc
            if callback <= 0 or callback >= 1:
                raise TradingServiceError("trailing_percent must be 0..1 (e.g. 0.01 = 1%)")
            trigger = trigger or Decimal("0")
        elif trigger <= 0:
            raise TradingServiceError("trigger_price must be positive")
        request_id = str(payload.get("client_order_id") or "")
        cid = (f"cond-{CcxtAdapter.exchange_client_id(account_id, request_id)}"
               if request_id else f"cond-{uuid.uuid4().hex}")
        existing = self.repo.get_conditional(cid)
        if existing:
            return existing
        row = {
            "id": cid, "account_id": account_id,
            "symbol": str(payload.get("symbol") or ""), "side": side,
            "qty": str(qty), "trigger_price": str(trigger),
            "trigger_direction": direction, "order_type": order_type,
            "limit_price": str(limit_price) if limit_price else None,
            "reduce_only": bool(payload.get("reduce_only", False)),
            "status": "ARMED", "error": "", "created_at": int(time.time() * 1000),
            "triggered_at": None, "native": 1 if native else 0,
            "algo_id": None, "kind": kind,
            "callback_ratio": str(callback_ratio) if callback_ratio else None,
        }
        if not row["symbol"]:
            raise TradingServiceError("symbol required")
        if native:
            intent = OrderIntent(
                account_id=account_id, exchange=adapter.exchange,
                symbol=row["symbol"], side=Side(side),
                order_type=OrderType(order_type), qty=qty,
                price=dec(limit_price) if limit_price else None,
                leverage=dec(payload.get("leverage") or 1),
                reduce_only=row["reduce_only"],
                stop_loss=None,
                reference_price=trigger, client_order_id=row["id"],
            )
            ctx = await self._risk_context(adapter, intent)
            decision = self.risk.check(intent, ctx)
            self.repo.record_risk_event(account_id, row["symbol"], decision.allowed,
                                        decision.rule, decision.detail, decision.to_dict())
            if not decision.allowed:
                raise TradingServiceError(f"risk rejected: {decision.detail}")
            if kind != "trailing" and not intent.reduce_only:
                await adapter.set_leverage(intent.symbol, intent.leverage, intent.margin_mode.value)
            existing = self.repo.get_conditional(cid)
            if existing:
                return existing
            row["status"] = "UNKNOWN"
            self.repo.save_conditional(row)
            try:
                if kind == "trailing":
                    raw = await adapter.create_native_trailing(intent, float(callback_ratio))
                else:
                    raw = await adapter.create_native_trigger(intent)
            except Exception as exc:
                self.repo.update_conditional(row["id"], error=type(exc).__name__)
                return self.repo.get_conditional(row["id"])
            algo_id = str((raw or {}).get("id") or ((raw or {}).get("info") or {}).get("algoId") or "")
            if not algo_id:
                return row
            row["status"] = "ARMED"
            row["algo_id"] = algo_id
        self.repo.save_conditional(row)
        self.repo.record_audit("trading.conditional.create", target=row["id"],
                               payload={k: row[k] for k in ("symbol", "side", "trigger_price",
                                                             "native", "kind")})
        return row

    async def cancel_all_conditionals(self, account_id: str) -> dict:
        rows = [c for c in self.repo.list_conditionals(account_id=account_id,
                                                       statuses=["ARMED", "TRIGGERING"])]
        canceled, errors = 0, []
        for row in rows:
            try:
                await self.cancel_conditional(row["id"])
                canceled += 1
            except Exception as exc:  # noqa: BLE001
                errors.append({"id": row["id"], "error": str(exc)})
        return {"quality": "ok" if not errors else "partial",
                "canceled": canceled, "errors": errors}

    def conditionals(self, account_id: Optional[str] = None) -> list[dict]:
        return self.repo.list_conditionals(account_id=account_id)

    async def cancel_conditional(self, cid: str) -> dict:
        row = self.repo.get_conditional(cid)
        if row is None:
            raise TradingServiceError("conditional not found")
        if row["status"] != "ARMED":
            raise TradingServiceError("only ARMED conditional can be canceled")
        if row.get("native"):
            adapter = self._adapter(row["account_id"])
            if not isinstance(adapter, CcxtAdapter):
                raise TradingServiceError("native algo adapter unavailable")
            await adapter.cancel_native_algo(
                adapter.market(row["symbol"])["id"], row["algo_id"])
        self.repo.update_conditional(cid, status="CANCELED")
        self.repo.record_audit("trading.conditional.cancel", target=cid)
        return self.repo.get_conditional(cid) or row

    async def reconcile_accounts(self, account_id: Optional[str] = None) -> dict:
        if self.reconciler is None:
            raise TradingServiceError("reconciliation engine unavailable")
        if account_id:
            return await self.reconciler.reconcile_account(account_id)
        return await self.reconciler.reconcile_all()

    async def reconcile(self, account_id: str, local_id: str) -> dict:
        adapter = self._adapter(account_id)
        om = OrderManager(self.repo, adapter, self.risk, self.bus)
        order = await om.reconcile(local_id)
        return {"quality": "ok", "order": self._order_dict(order)}
