"""Unified CCXT execution adapter.

Default modes are demo/testnet or read-only.  Live order submission is refused
on every production exchange connection.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import time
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
        raw_side = str(row.get("positionSide") or row.get("posSide") or "").lower()
        position_side = raw_side if raw_side in ("long", "short") else "both"
        out.append(PositionState(
            account_id=account_id, exchange=exchange,
            symbol=str(row.get("symbol") or ""), qty=signed,
            position_side=position_side,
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
        if allow_live:
            raise AdapterError("production trading is disabled")
        if ((account_id == "okx-demo" and (exchange != "okx" or mode not in ("demo", "testnet")))
                or (account_id == "binance-demo"
                    and (exchange not in ("binance", "binanceusdm") or mode != "demo"))
                or (account_id == "binance-readonly" and mode != "readonly")):
            raise AdapterError("account mode conflicts with reserved account identity")
        self.allow_live = False
        self._trade_permission = False
        self._last_complete_sync = None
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
                self._apply_binance_demo(mode)
            else:
                self.client.set_sandbox_mode(True)

    def _apply_binance_demo(self, mode: str) -> None:
        """把币安客户端切到对应环境。

        - demo    → `enable_demo_trading(True)`：ccxt 4.5 把它指向币安 Demo Mode
                    （`demo-api.binance.com` / `demo-fapi.binance.com`），
                    行情与实盘同源，撮合规则一致
        - testnet → `set_sandbox_mode(True)`：老测试网，独立行情、余额每月重置

        不要手写 URL 覆盖：ccxt 已经处理，重复维护只会两边不一致。
        """
        if mode == "demo":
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
        return self.mode not in ("demo", "testnet") or not self._trade_permission

    def record_reconciliation(self, complete: bool) -> None:
        self._last_complete_sync = time.monotonic() if complete else None

    @property
    def can_submit(self) -> bool:
        return (not self.read_only and self._last_complete_sync is not None
                and time.monotonic() - self._last_complete_sync <= 120)

    async def set_leverage(self, symbol: str, leverage: Decimal,
                           margin_mode: str = "cross") -> dict:
        if not self.can_submit:
            # 说清是哪一种「不能下单」：权限、还是对账过期，并把"多久没对上"写出来。
            age = (None if self._last_complete_sync is None
                   else int(time.monotonic() - self._last_complete_sync))
            detail = ("从未完成过账户对账" if age is None
                      else f"最近一次成功对账在 {age}s 前（阈值 120s）")
            raise SubmitRejected(
                f"对账未确认：{detail}，已暂停改杠杆/下单；"
                "通常几秒内自动恢复，持续不恢复可点「重新连接」")
        try:
            if self.exchange == "okx":
                return await self.client.set_leverage(int(leverage), symbol,
                                                      {"marginMode": margin_mode})
            if self.exchange in ("binance", "binanceusdm"):
                return await self.client.set_leverage(int(leverage), symbol)
            return {}
        except ccxt.BaseError as exc:
            raise SubmitRejected(self.describe_error(exc)) from None

    async def fetch_permissions(self) -> dict:
        try:
            if self.exchange == "okx":
                response = await self.client.privateGetAccountConfig()
                data = (response.get("data") or [{}])[0]
                self._trade_permission = "trade" in str(data.get("perm", "")).split(",")
                return {"perm": data.get("perm", ""), "acctLv": data.get("acctLv", ""),
                        "posMode": data.get("posMode", "")}
            if self.exchange in ("binance", "binanceusdm"):
                # 币安 Demo Mode 没有 sapi（现货）端点：ccxt 会直接 NotSupported，
                # 于是 perm 永远判定失败、账户永远是只读。这里改用合约账户接口的
                # canTrade 判定；只有实盘才走 apiRestrictions（那里能看提现权限）。
                if self.mode in ("demo", "testnet"):
                    try:
                        acct = await self.client.fapiPrivateV2GetAccount()
                        self._trade_permission = bool(acct.get("canTrade"))
                        return {"canTrade": acct.get("canTrade"),
                                "balance": acct.get("totalWalletBalance"),
                                "source": "fapi.v2.account"}
                    except Exception as exc:  # noqa: BLE001
                        self._trade_permission = False
                        return {"error": f"{type(exc).__name__}: {str(exc)[:80]}"}
                try:
                    response = await self.client.sapiGetAccountApiRestrictions()
                    data = response or {}
                    self._trade_permission = data.get("enableFutures") is True
                    return {"enableReading": data.get("enableReading"),
                            "enableFutures": data.get("enableFutures"),
                            "enableWithdrawals": data.get("enableWithdrawals")}
                except Exception as exc:
                    self._trade_permission = False
                    return {"error": type(exc).__name__}
        except Exception as exc:  # noqa: BLE001
            self._trade_permission = False
            return {"error": type(exc).__name__}
        return {}

    async def load_markets(self) -> dict:
        return await self.client.load_markets()

    async def refresh_markets(self) -> dict:
        """强制重新拉市场表。

        交易所会持续上新（OKX 这两年上了一批 TradFi 永续，比如
        ANTHROPIC-USDT-SWAP）。ccxt 的市场表是进程级缓存，不主动刷新就会一直
        BadSymbol —— 表现为"网页上明明有这个合约，终端里说没有"。
        """
        try:
            return await self.client.load_markets(True)
        except Exception:  # noqa: BLE001 - 刷新失败沿用旧表，不影响已有品种
            return self.client.markets or {}

    async def resolve_symbol(self, symbol: str) -> str:
        """把给定 symbol 解析成本交易所真实存在的统一符号。

        1) 直接命中市场表 → 返回原值
        2) 未命中且表里没有该 base → 刷新一次市场表再试（覆盖新上市）
        3) 仍未命中 → 抛 BadSymbol，由上层判定"该账户不可交易"
        """
        markets = self.client.markets or {}
        if symbol in markets:
            return symbol
        await self.refresh_markets()
        return symbol if symbol in (self.client.markets or {}) else symbol

    def market(self, symbol: str) -> dict:
        return self.client.market(symbol)

    async def last_price(self, symbol: str) -> dict:
        """最新成交价（轻量）。

        `fetch_ticker` 走的是 24hr 全量行情（币安权重 40），实测一次 3 秒；
        下单前只需要一个价格，用 `/fapi/v1/ticker/price`（权重 1）足够。
        """
        client = getattr(self, "client", None)
        try:
            if client is not None and self.exchange in ("binance", "binanceusdm"):
                market = client.market(symbol)
                row = await client.fapiPublicGetTickerPrice({"symbol": market["id"]})
                return {"last": float(row["price"]),
                        "timestamp": int(row.get("time") or row.get("closeTime")
                                         or time.time() * 1000)}
        except Exception:  # noqa: BLE001 - 退回通用实现
            pass
        fetch = getattr(client or self, "fetch_ticker", None)
        if fetch is None:
            raise AdapterError("last price unavailable")
        ticker = await fetch(symbol)
        return {"last": ticker.get("last"), "timestamp": ticker.get("timestamp")}

    async def trading_rules(self, symbol: str) -> dict:
        """该合约的下单约束（tick/step/minNotional/市价上限等）。"""
        from ..rules import TradingRules
        await self.load_markets()
        market = self.client.market(symbol)
        return TradingRules.from_market(market).__dict__

    async def fetch_ticker(self, symbol: str) -> dict:
        return await self.client.fetch_ticker(symbol)

    @staticmethod
    def okx_account_metrics(raw: dict) -> dict:
        """
        从 OKX `/account/balance` 原始返回里取「账户权益」口径的字段。

        为什么不能直接用 ccxt 的 `total['USDT']`：统一账户下那只是 **USDT 现金**，
        而 OKX App 显示的「账户权益」是 totalEq —— 包含未实现盈亏和多币种折算，
        两者能差几百 U，用户会以为软件算错了。
        """
        rows = (raw or {}).get("data") or []
        row = rows[0] if rows else {}
        details = row.get("details") or []
        usdt = next((d for d in details if str(d.get("ccy") or "").upper() == "USDT"), {})
        return {
            "total_eq": dec(row.get("totalEq") or 0),
            "adj_eq": dec(row.get("adjEq") or 0),
            "avail_eq": dec(row.get("availEq") or 0),
            "usdt_avail": dec(usdt.get("availBal") or usdt.get("availEq") or 0),
            "usdt_cash": dec(usdt.get("cashBal") or 0),
            "usdt_eq": dec(usdt.get("eq") or 0),
            "u_time": int(row.get("uTime") or 0),
            "details": details,
        }

    async def fetch_account(self) -> AccountSnapshot:
        balance = await self.client.fetch_balance()
        positions = await self.fetch_positions()
        raw = balance.get("info") or {}
        total = dec(balance.get("total", {}).get("USDT", 0))
        free = dec(balance.get("free", {}).get("USDT", 0))
        used = dec(balance.get("used", {}).get("USDT", 0))
        source = "ccxt.total.USDT"
        if self.exchange == "okx":
            metrics = self.okx_account_metrics(raw)
            # 以 **USDT 权益** 为准（details[USDT].eq，含该币种未实现盈亏）。
            # 不用 totalEq：它是全币种折算后的总权益（本例 61,278），
            # 和用户在 OKX 里看到的 USDT 账户权益（3,038）不是一回事，
            # 直接展示会变成"软件算错了"。
            if metrics["usdt_eq"] > 0:
                total = metrics["usdt_eq"]
                source = "okx.USDT.eq"
            elif metrics["total_eq"] > 0:
                total = metrics["total_eq"]
                source = "okx.totalEq(全币种)"
            avail = metrics["usdt_avail"] or metrics["avail_eq"]
            if avail > 0:
                free = avail
                source += "+USDT.availBal" if metrics["usdt_avail"] > 0 else "+availEq"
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
            positions=positions,
            # 把口径来源一起带出去，前端可以解释"为什么和交易所 APP 的数字不一样"。
            raw={**raw, "_equity_source": source},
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

    # 币安盘口只接受这几档；传别的值直接 -4021 报错（3/15 这类"顺手"的整数很常见）
    BINANCE_DEPTH_STEPS = (5, 10, 20, 50, 100, 500, 1000)

    async def fetch_order_book(self, symbol: str, limit: int = 20) -> dict:
        if self.exchange in ("binance", "binanceusdm"):
            want = max(1, int(limit))
            limit = next((step for step in self.BINANCE_DEPTH_STEPS if step >= want),
                         self.BINANCE_DEPTH_STEPS[-1])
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
            raise AdapterError(type(exc).__name__) from None

    # ---------------------------------------------------- submit diagnostics
    @staticmethod
    def describe_error(exc: BaseException) -> str:
        """把交易所异常压成「类型 + 错误码 + 原文摘要」，并去掉可能的密钥片段。

        历史实现只写 `type(exc).__name__`，于是 OKX 的
        `51008 Order failed. Insufficient USDT margin` 在界面上只剩
        `SubmitRejected`，用户和运维都无从判断。
        """
        text = str(exc) or ""
        code = ""
        msg = ""
        # 批量下单接口把业务错误放在 data[0].sCode / sMsg 里，
        # 顶层只有 "All operations failed"，不解析就等于没信息。
        match = re.search(r'"sCode"\s*:\s*"(\d{3,6})"', text)
        if match:
            code = match.group(1)
        match = re.search(r'"sMsg"\s*:\s*"([^"]{1,200})"', text)
        if match:
            msg = match.group(1)
        if not code:
            match = re.search(r'"code"\s*:\s*"?(-?\d{3,6})"?', text)
            if match:
                code = match.group(1)
        if not msg:
            match = re.search(r'"msg"\s*:\s*"([^"]{1,200})"', text)
            if match:
                msg = match.group(1)
        # 兜底：ccxt 有时直接给 "okx {json}"，没有 msg 字段
        summary = msg or text.split("\n")[0]
        summary = re.sub(r"(api[-_]?key|secret|passphrase)\s*[:=]\s*\S+", r"\1=***",
                         summary, flags=re.IGNORECASE)
        summary = summary[:180]
        head = f"{code}: " if code else ""
        return f"{type(exc).__name__}({head}{summary})" if summary else type(exc).__name__

    @staticmethod
    def is_definite_rejection(exc: BaseException) -> bool:
        """是否为「交易所明确拒绝」（可以安全判 REJECTED，绝不重试）。

        ccxt 把很多 OKX 业务错误（如 51008 保证金不足）抛成通用 ExchangeError；
        这类请求根本没被受理，若一律判 UNKNOWN 会留下永远无法收敛的幽灵单。
        判据：带 4–6 位业务错误码，或文案明确是参数/余额/权限类错误。
        """
        import ccxt  # type: ignore

        if isinstance(exc, (ccxt.InsufficientFunds, ccxt.InvalidOrder, ccxt.BadRequest,
                            ccxt.AuthenticationError, ccxt.PermissionDenied,
                            ccxt.NotSupported)):
            return True
        if isinstance(exc, (ccxt.RequestTimeout, ccxt.NetworkError,
                            ccxt.ExchangeNotAvailable, ccxt.DDoSProtection)):
            return False
        text = str(exc) or ""
        if re.search(r'"code"\s*:\s*"?-?\d{3,6}"?', text):
            return True
        lowered = text.lower()
        return any(token in lowered for token in (
            "insufficient", "invalid", "rejected", "not allowed",
            "parameter", "order failed", "does not exist", "no permission"))

    #: 兼容旧拼写，历史上调用方与定义曾各用一个名字，导致
    #: 任何交易所拒绝都会抛 AttributeError，订单被误判成 UNKNOWN。
    is_definitive_rejection = is_definite_rejection

    @staticmethod
    def exchange_client_id(account_id: str, client_id: str) -> str:
        # Both exchanges accept 32 alphanumeric characters. UI keys may contain hyphens.
        return hashlib.sha256(f"{account_id}\0{client_id}".encode()).hexdigest()[:32]

    async def fetch_by_client_id(self, client_id: str, symbol: str) -> dict:
        key = self.exchange_client_id(self.account_id, client_id)
        raw = await self.client.fetch_order(None, symbol, {"clientOrderId": key})
        if raw.get("clientOrderId") != key or not raw.get("id") or raw.get("symbol") != symbol:
            raise AdapterError("exchange did not confirm client order identity")
        return raw

    async def create_order(self, intent: OrderIntent) -> dict:
        if not self.can_submit:
            raise SubmitRejected("交易权限或近期对账未确认，禁止下单")
        if not getattr(self.client, "apiKey", ""):
            raise SubmitRejected("交易所 API Key 未配置")
        params: dict[str, Any] = {
            "marginMode": intent.margin_mode.value,
            "reduceOnly": intent.reduce_only,
            "clientOrderId": self.exchange_client_id(self.account_id, intent.ensure_client_id()),
        }
        if intent.time_in_force != TimeInForce.GTC:
            params["timeInForce"] = intent.time_in_force.value
        # 不在下单时附带 stopLoss/takeProfit：那会让 OKX 生成一组 attachAlgoOrds，
        # 与之后 attach_protection 建的条件单并存 —— 交易所上出现"计划委托 + 止盈止损"
        # 两条，而我们只能撤掉自己那条，用户在 FP 里点了撤销、OKX 上依然在。
        # 保护单统一由 attach_protection 建，只有一处真实来源。
        try:
            order = await self.client.create_order(
                intent.symbol, intent.order_type.value, intent.side.value,
                float(intent.qty), float(intent.price) if intent.price is not None else None,
                params)
        except ccxt.RequestTimeout as exc:
            raise SubmitUnknown(self.describe_error(exc)) from None
        except ccxt.NetworkError as exc:
            # Network errors after send are ambiguous; never retry blindly.
            raise SubmitUnknown(self.describe_error(exc)) from None
        except ccxt.BaseError as exc:
            # 明确拒绝 vs 状态未知必须分开：前者进 REJECTED（可安全重下），
            # 后者进 UNKNOWN（须先对账）。混在一起会留下幽灵单并卡死后续下单。
            detail = self.describe_error(exc)
            if self.is_definite_rejection(exc):
                raise SubmitRejected(detail) from None
            raise SubmitUnknown(detail) from None
        # 币安市价单的 create 响应里 avgPrice 常是 0（成交是异步撮合的），
        # 直接落库会让界面显示"成交价 —"。已成交就用 id 回查一次补上。
        try:
            filled = float(order.get("filled") or 0)
            if filled > 0 and not order.get("average"):
                detail = await self.client.fetch_order(order.get("id"), intent.symbol)
                for field in ("average", "price", "filled", "fee", "status"):
                    if detail.get(field) not in (None, "", 0) and not order.get(field):
                        order[field] = detail[field]
        except Exception:  # noqa: BLE001 - 回查失败不影响已成交事实
            pass
        return order

    async def edit_order(self, order: OrderState, *, price: Decimal,
                        qty: Decimal) -> dict:
        if not self.can_submit:
            raise SubmitRejected("交易权限或近期对账未确认，禁止改单")
        try:
            return await self.client.edit_order(
                order.exchange_order_id or "", order.symbol,
                order.order_type.value, order.side.value,
                float(qty), float(price),
                {"marginMode": order.margin_mode.value},
            )
        except (ccxt.InvalidOrder, ccxt.BadRequest) as exc:
            raise SubmitRejected(type(exc).__name__) from None
        except ccxt.NetworkError as exc:
            raise SubmitUnknown(type(exc).__name__) from None

    async def cancel_all_orders(self, symbol: Optional[str] = None) -> list[dict]:
        if self.read_only:
            raise SubmitRejected("只读/未授权模式禁止批量撤单")
        try:
            return await self.client.cancel_all_orders(symbol)
        except ccxt.NotSupported:
            return []

    #: OKX 的「Reduce Only is not available.」
    _REDUCE_ONLY_UNAVAILABLE = ("51205", "Reduce Only is not available")

    async def position_mode(self) -> str:
        """
        账户持仓模式：net（单向）/ long_short（双向）。

        OKX 的算法单在**双向持仓**下不接受 reduceOnly（报 51205），
        必须改用 posSide 表达"平哪个方向"。不先问清楚就只能靠试错。
        """
        cached = getattr(self, "_position_mode", None)
        if cached:
            return cached
        mode = "net"
        try:
            cfg = await self.client.privateGetAccountConfig()
            row = ((cfg or {}).get("data") or [{}])[0] or {}
            if str(row.get("posMode") or "") == "long_short_mode":
                mode = "long_short"
        except Exception:  # noqa: BLE001 - 拿不到就按单向处理（多数账户默认）
            pass
        self._position_mode = mode
        return mode

    def build_algo_params(self, intent: OrderIntent, mode: str, *,
                          trailing_ratio: Optional[float] = None) -> dict:
        """构造 OKX 算法单参数（纯函数，便于单测）。"""
        params: dict = {
            "algoClOrdId": self.exchange_client_id(self.account_id, intent.ensure_client_id()),
            "marginMode": intent.margin_mode.value,
        }
        if trailing_ratio is None:
            params["triggerPrice"] = float(intent.stop_loss if intent.stop_loss is not None
                                           else intent.reference_price)
            params["orderPx"] = float(intent.price) if intent.price is not None else -1
        else:
            params["trailingPercent"] = str(Decimal(str(trailing_ratio)) * 100)
        if mode == "long_short":
            # 双向持仓：用 posSide 指定平多还是平空，且不能带 reduceOnly。
            params["positionSide"] = ("long" if intent.side.value == "sell" else "short")
        elif intent.position_side.value != "both":
            params["positionSide"] = intent.position_side.value
            params["reduceOnly"] = intent.reduce_only
        else:
            params["reduceOnly"] = intent.reduce_only
        return params

    async def _submit_algo(self, intent: OrderIntent, params: dict) -> dict:
        """提交算法单；遇到 51205 就去掉 reduceOnly 重试一次。"""
        try:
            return await self.client.create_order(intent.symbol, intent.order_type.value,
                                                  intent.side.value, float(intent.qty),
                                                  intent.price, params)
        except Exception as exc:  # noqa: BLE001
            text = str(exc)
            if not any(token in text for token in self._REDUCE_ONLY_UNAVAILABLE):
                raise
            if "reduceOnly" not in params:
                raise
            retry = {k: v for k, v in params.items() if k != "reduceOnly"}
            log.warning("OKX 拒绝 reduceOnly（51205），改为不带 reduceOnly 重试: %s",
                        intent.symbol)
            return await self.client.create_order(intent.symbol, intent.order_type.value,
                                                  intent.side.value, float(intent.qty),
                                                  intent.price, retry)

    async def create_native_trigger(self, intent: OrderIntent) -> dict:
        if not self.can_submit:
            raise SubmitRejected("交易权限或近期对账未确认，禁止条件单")
        if self.exchange != "okx":
            raise SubmitRejected("native trigger currently supports OKX only")
        mode = await self.position_mode()
        params = self.build_algo_params(intent, mode)
        return await self._submit_algo(intent, params)

    async def create_native_trailing(self, intent: OrderIntent, callback_ratio: float) -> dict:
        if not self.can_submit:
            raise SubmitRejected("交易权限或近期对账未确认，禁止移动止损")
        if self.exchange != "okx":
            raise SubmitRejected("native trailing currently supports OKX only")
        mode = await self.position_mode()
        params = self.build_algo_params(intent, mode, trailing_ratio=callback_ratio)
        # 移动止损固定市价触发（orderPx=-1），不传限价。
        return await self._submit_algo(intent, params)

    async def fetch_native_by_client_id(self, local_id: str) -> dict:
        key = self.exchange_client_id(self.account_id, local_id)
        response = await self.client.privateGetTradeOrderAlgo({"algoClOrdId": key})
        for item in response.get("data") or []:
            if item.get("algoClOrdId") == key and item.get("algoId"):
                return item
        raise AdapterError("exchange did not confirm algo identity")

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
        # OKX 撤单失败也返回 HTTP 200，只有 data[].sCode 非 0 才表示失败。
        # 不检查就会把"撤单被拒"当成功，本地标 CANCELED、交易所还挂着。
        rows = (response or {}).get("data") or []
        failed = [r for r in rows if str(r.get("sCode") or "0") not in ("0", "")]
        if failed:
            row = failed[0]
            raise AdapterError(f"{row.get('sCode')}: {row.get('sMsg') or '取消算法单失败'}")
        return response

    async def cancel_order_attached_algo(self, symbol: str, exchange_order_id: str,
                                         kind: str) -> str:
        """
        撤掉订单上「附带」的止盈/止损（OKX attachAlgoOrds）。

        历史数据里有这类单：下单时我们把 SL/TP 传给了交易所，OKX 把它们挂成
        跟随订单的算法单。它们不在我们的条件单表里，用户点撤销只撤到本地那条，
        OKX 上仍显示——这就是"FP 提示成功、网页还在"的原因。
        """
        if self.read_only:
            raise SubmitRejected("只读/未授权模式禁止撤单")
        raw = await self.client.fetch_order(exchange_order_id, symbol)
        info = raw.get("info") or {}
        attached = info.get("attachAlgoOrds") or []
        target = "slTriggerPx" if kind == "stop" else "tpTriggerPx"
        algo_id = ""
        for row in attached:
            if str(row.get(target) or "").strip():
                algo_id = str(row.get("attachAlgoId") or row.get("algoId") or "")
                break
        if not algo_id:
            return ""
        await self.cancel_native_algo(self.market(symbol)["id"], algo_id)
        return algo_id

    async def cancel_order(self, exchange_order_id: str, symbol: Optional[str] = None) -> dict:
        if self.read_only:
            raise SubmitRejected("只读/未授权模式禁止撤单")
        try:
            return await self.client.cancel_order(exchange_order_id, symbol)
        except ccxt.BaseError as exc:
            # 「订单不存在」通常意味着已经成交/已撤销，不是未知：交给调用方去对账。
            raise SubmitRejected(self.describe_error(exc)) from None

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
