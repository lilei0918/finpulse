"""Unified CCXT execution adapter.

Default modes are demo/testnet or read-only.  Live order submission is refused
unless explicitly constructed with allow_live=True; the service never does so
until the user has completed the separate live-trading authorization flow.
"""
from __future__ import annotations

import logging
import os
from decimal import Decimal
from typing import Any, Optional

import ccxt.async_support as ccxt

from ..models import (AccountSnapshot, MarginMode, OrderIntent, OrderState,
                      OrderStatus, OrderType, PositionState, Side, TimeInForce, dec)
from .base import AdapterError, SubmitRejected, SubmitUnknown

log = logging.getLogger(__name__)


def positions_from_ccxt(account_id: str, exchange: str, rows: list[dict]) -> list[PositionState]:
    out: list[PositionState] = []
    for row in rows:
        qty = dec(row.get("contracts") or row.get("amount") or 0)
        if qty == 0:
            continue
        side = str(row.get("side") or "long").lower()
        signed = -qty if side == "short" else qty
        out.append(PositionState(
            account_id=account_id, exchange=exchange,
            symbol=str(row.get("symbol") or ""), qty=signed,
            entry_price=dec(row.get("entryPrice") or 0),
            mark_price=dec(row.get("markPrice") or 0) or None,
            contract_size=dec(row.get("contractSize") or 1),
            leverage=dec(row.get("leverage") or 1),
            margin_mode=MarginMode.CROSS if str(row.get("marginMode") or "cross") == "cross" else MarginMode.ISOLATED,
            unrealized_pnl=dec(row.get("unrealizedPnl") or 0),
            liquidation_price=dec(row.get("liquidationPrice") or 0) or None,
            raw=row,
        ))
    return out


class CcxtAdapter:
    def __init__(self, account_id: str, exchange: str, *, mode: str = "demo",
                 credentials: Optional[dict] = None, allow_live: bool = False,
                 options: Optional[dict] = None) -> None:
        self.account_id = account_id
        self.exchange = exchange
        self.mode = mode
        self.allow_live = allow_live
        self.credentials = dict(credentials or {})
        self._closed = False
        creds = credentials or {}
        config: dict[str, Any] = {
            "enableRateLimit": True,
            "options": {"defaultType": "swap",
                        "warnOnFetchOpenOrdersWithoutSymbol": False,
                        **(options or {})},
            "apiKey": creds.get("api_key", ""),
            "secret": creds.get("secret", ""),
        }
        if exchange == "okx":
            config["password"] = creds.get("passphrase", "")
        self.client = self._make_client(exchange, config)
        if mode in ("demo", "testnet"):
            if exchange in ("binance", "binanceusdm"):
                # CCXT 4.5 removed Binance futures testnet; Binance now exposes
                # demo trading through demo-fapi.binance.com.
                self.client.enable_demo_trading(True)
            else:
                self.client.set_sandbox_mode(True)

    @staticmethod
    def _make_client(exchange: str, config: dict) -> Any:
        if exchange == "okx":
            return ccxt.okx(config)
        if exchange in ("binance", "binanceusdm"):
            return ccxt.binanceusdm(config)
        raise AdapterError(f"unsupported exchange: {exchange}")

    @property
    def read_only(self) -> bool:
        return self.mode not in ("demo", "testnet") and not self.allow_live

    async def set_leverage(self, symbol: str, leverage: Decimal,
                           margin_mode: str = "cross") -> dict:
        if self.read_only:
            raise SubmitRejected("只读/未授权模式禁止修改杠杆")
        if self.exchange == "okx":
            return await self.client.set_leverage(int(leverage), symbol,
                                                  {"marginMode": margin_mode})
        if self.exchange in ("binance", "binanceusdm"):
            return await self.client.set_leverage(int(leverage), symbol)
        return {}

    async def fetch_permissions(self) -> dict:
        try:
            if self.exchange == "okx":
                response = await self.client.privateGetAccountConfig()
                data = (response.get("data") or [{}])[0]
                return {"perm": data.get("perm", ""), "acctLv": data.get("acctLv", ""),
                        "posMode": data.get("posMode", "")}
            if self.exchange in ("binance", "binanceusdm"):
                try:
                    response = await self.client.sapiGetAccountApiRestrictions()
                    data = response or {}
                    return {"enableReading": data.get("enableReading"),
                            "enableFutures": data.get("enableFutures"),
                            "enableWithdrawals": data.get("enableWithdrawals")}
                except Exception:  # noqa: BLE001
                    return {}
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"}
        return {}

    async def load_markets(self) -> dict:
        return await self.client.load_markets()

    def market(self, symbol: str) -> dict:
        return self.client.market(symbol)

    async def fetch_ticker(self, symbol: str) -> dict:
        return await self.client.fetch_ticker(symbol)

    async def fetch_account(self) -> AccountSnapshot:
        balance = await self.client.fetch_balance()
        positions = await self.fetch_positions()
        raw = balance.get("info") or {}
        total = dec(balance.get("total", {}).get("USDT", 0))
        free = dec(balance.get("free", {}).get("USDT", 0))
        used = dec(balance.get("used", {}).get("USDT", 0))
        maint = dec(raw.get("totalMaintMargin") or raw.get("mmr") or 0)
        ratio_raw = raw.get("mgnRatio") or raw.get("marginRatio")
        margin_ratio = None
        if ratio_raw not in (None, ""):
            try:
                ratio = dec(ratio_raw)
                # OKX reports mgnRatio as a percentage-like number; keep raw if <=1.
                margin_ratio = ratio / 100 if ratio > 1 else ratio
            except Exception:  # noqa: BLE001
                margin_ratio = None
        return AccountSnapshot(
            account_id=self.account_id, exchange=self.exchange, mode=self.mode,
            total_equity=total, wallet_balance=total, available_balance=free,
            used_margin=used, maintenance_margin=maint, margin_ratio=margin_ratio,
            unrealized_pnl=sum((p.unrealized_pnl or Decimal("0") for p in positions),
                               Decimal("0")),
            positions=positions, raw=raw,
        )

    async def fetch_positions(self) -> list[PositionState]:
        rows = await self.client.fetch_positions()
        positions = positions_from_ccxt(self.account_id, self.exchange, rows)
        for pos in positions:
            try:
                size = self.client.market(pos.symbol).get("contractSize")
                if size:
                    pos.contract_size = dec(size)
            except Exception:  # noqa: BLE001
                pass
        return positions

    async def fetch_position_tiers(self, symbol: str, td_mode: str = "cross") -> list[dict]:
        if self.exchange != "okx":
            return []
        market = self.client.market(symbol)
        inst_id = market["id"]
        uly = inst_id.rsplit("-", 1)[0]
        response = await self.client.publicGetPublicPositionTiers({
            "instType": "SWAP", "instId": inst_id,
            "tdMode": td_mode, "uly": uly,
        })
        return list((response.get("data") or []))

    async def fetch_order_book(self, symbol: str, limit: int = 20) -> dict:
        return await self.client.fetch_order_book(symbol, limit)

    async def fetch_recent_trades(self, symbol: str, limit: int = 30) -> list[dict]:
        return await self.client.fetch_trades(symbol, None, limit)

    async def fetch_my_trades(self, symbol: Optional[str] = None,
                              since: Optional[int] = None, limit: int = 100) -> list[dict]:
        return await self.client.fetch_my_trades(symbol, since, limit)

    async def fetch_open_orders(self, symbol: Optional[str] = None) -> list[dict]:
        return await self.client.fetch_open_orders(symbol)

    async def fetch_order(self, exchange_order_id: str, symbol: Optional[str] = None) -> dict:
        try:
            return await self.client.fetch_order(exchange_order_id, symbol)
        except ccxt.OrderNotFound as exc:
            raise AdapterError(str(exc)) from exc

    async def create_order(self, intent: OrderIntent) -> dict:
        if self.read_only:
            raise SubmitRejected("只读/未授权模式禁止下单")
        if not getattr(self.client, "apiKey", ""):
            raise SubmitRejected("交易所 API Key 未配置")
        params: dict[str, Any] = {
            "marginMode": intent.margin_mode.value,
            "reduceOnly": intent.reduce_only,
        }
        if intent.time_in_force != TimeInForce.GTC:
            params["timeInForce"] = intent.time_in_force.value
        if intent.stop_loss is not None:
            params["stopLoss"] = {"triggerPrice": float(intent.stop_loss), "type": "market"}
        if intent.take_profit is not None:
            params["takeProfit"] = {"triggerPrice": float(intent.take_profit), "type": "market"}
        try:
            market = self.client.market(intent.symbol)
            if market.get("swap") or market.get("future"):
                await self.client.set_leverage(float(intent.leverage), intent.symbol,
                                               {"marginMode": intent.margin_mode.value})
            order = await self.client.create_order(
                intent.symbol, intent.order_type.value, intent.side.value,
                float(intent.qty), float(intent.price) if intent.price is not None else None,
                params)
        except ccxt.RequestTimeout as exc:
            raise SubmitUnknown(str(exc)) from exc
        except ccxt.NetworkError as exc:
            # Network errors after send are ambiguous; never retry blindly.
            raise SubmitUnknown(str(exc)) from exc
        except (ccxt.InsufficientFunds, ccxt.InvalidOrder, ccxt.BadRequest,
                ccxt.AuthenticationError, ccxt.PermissionDenied) as exc:
            raise SubmitRejected(str(exc)) from exc
        except ccxt.BaseError as exc:
            raise SubmitUnknown(str(exc)) from exc
        return order

    async def edit_order(self, order: OrderState, *, price: Decimal,
                        qty: Decimal) -> dict:
        if self.read_only:
            raise SubmitRejected("只读/未授权模式禁止改单")
        try:
            return await self.client.edit_order(
                order.exchange_order_id or "", order.symbol,
                order.order_type.value, order.side.value,
                float(qty), float(price),
                {"marginMode": order.margin_mode.value},
            )
        except (ccxt.InvalidOrder, ccxt.BadRequest) as exc:
            raise SubmitRejected(str(exc)) from exc
        except ccxt.NetworkError as exc:
            raise SubmitUnknown(str(exc)) from exc

    async def cancel_all_orders(self, symbol: Optional[str] = None) -> list[dict]:
        if self.read_only:
            raise SubmitRejected("只读/未授权模式禁止批量撤单")
        try:
            return await self.client.cancel_all_orders(symbol)
        except ccxt.NotSupported:
            return []

    async def create_native_trigger(self, intent: OrderIntent) -> dict:
        if self.read_only:
            raise SubmitRejected("只读/未授权模式禁止条件单")
        if self.exchange != "okx":
            raise SubmitRejected("native trigger currently supports OKX only")
        params = {
            "triggerPrice": float(intent.stop_loss if intent.stop_loss is not None
                                  else intent.reference_price),
            "orderPx": float(intent.price) if intent.price is not None else -1,
            "marginMode": intent.margin_mode.value,
            "reduceOnly": intent.reduce_only,
        }
        if intent.position_side.value != "both":
            params["positionSide"] = intent.position_side.value
        return await self.client.create_order(intent.symbol, "trigger", intent.side.value,
                                              float(intent.qty), None, params)

    async def create_native_trailing(self, intent: OrderIntent, callback_ratio: float) -> dict:
        if self.read_only:
            raise SubmitRejected("只读/未授权模式禁止移动止损")
        if self.exchange != "okx":
            raise SubmitRejected("native trailing currently supports OKX only")
        params = {
            "callbackRatio": str(callback_ratio),
            "marginMode": intent.margin_mode.value,
            "reduceOnly": intent.reduce_only,
        }
        return await self.client.create_order(intent.symbol, "move_order_stop",
                                              intent.side.value, float(intent.qty),
                                              None, params)

    async def fetch_native_algo_orders(self, ord_type: str) -> list[dict]:
        if self.exchange != "okx":
            return []
        response = await self.client.privateGetTradeOrdersAlgoPending({
            "instType": "SWAP", "ordType": ord_type})
        return list((response.get("data") or []))

    async def fetch_native_algo_history(self, ord_type: str, algo_id: str) -> list[dict]:
        if self.exchange != "okx":
            return []
        response = await self.client.privateGetTradeOrdersAlgoHistory({
            "instType": "SWAP", "ordType": ord_type, "algoId": algo_id})
        return list((response.get("data") or []))

    async def cancel_native_algo(self, inst_id: str, algo_id: str) -> dict:
        if self.read_only:
            raise SubmitRejected("只读/未授权模式禁止撤单")
        response = await self.client.privatePostTradeCancelAlgos(
            [{"instId": inst_id, "algoId": algo_id}])
        return response

    async def cancel_order(self, exchange_order_id: str, symbol: Optional[str] = None) -> dict:
        if self.read_only:
            raise SubmitRejected("只读/未授权模式禁止撤单")
        return await self.client.cancel_order(exchange_order_id, symbol)

    async def close(self) -> None:
        if not self._closed:
            self._closed = True
            await self.client.close()


def adapter_from_env(account_id: str = "okx-demo", exchange: str = "okx",
                     mode: str = "demo") -> CcxtAdapter:
    if exchange == "okx":
        creds = {
            "api_key": os.environ.get("OKX_API_KEY", ""),
            "secret": os.environ.get("OKX_API_SECRET", ""),
            "passphrase": os.environ.get("OKX_API_PASSPHRASE", ""),
        }
    else:
        creds = {
            "api_key": os.environ.get("BINANCE_API_KEY", ""),
            "secret": os.environ.get("BINANCE_API_SECRET", ""),
        }
    return CcxtAdapter(account_id, exchange, mode=mode, credentials=creds)
