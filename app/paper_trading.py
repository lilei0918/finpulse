"""模拟交易引擎（纸交易）。

- 使用真实行情快照作为成交价，零资金风险。
- 支持市价/限价单、多空双向仓位、已实现/未实现盈亏。
- 状态持久化到用户数据目录的 JSON 文件。
- 默认初始资金 100,000 USDT，可通过 PAPER_INITIAL_BALANCE 调整。
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .paths import data_dir
from .store import SnapshotStore

log = logging.getLogger(__name__)

PAPER_STATE_FILE = "paper_trading.json"
DEFAULT_BALANCE = 100_000.0
DEFAULT_LEVERAGE = max(1.0, float(os.environ.get("PAPER_LEVERAGE", 1.0)))


class OrderSide:
    BUY = "buy"
    SELL = "sell"


class OrderType:
    MARKET = "market"
    LIMIT = "limit"


class OrderStatus:
    PENDING = "pending"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


@dataclass
class PaperOrder:
    id: str
    symbol: str
    side: str
    order_type: str
    qty: float
    price: Optional[float] = None
    status: str = OrderStatus.PENDING
    created_at: int = 0
    filled_at: Optional[int] = None
    filled_price: Optional[float] = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "symbol": self.symbol,
            "side": self.side,
            "order_type": self.order_type,
            "qty": self.qty,
            "price": self.price,
            "status": self.status,
            "created_at": self.created_at,
            "filled_at": self.filled_at,
            "filled_price": self.filled_price,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PaperOrder":
        return cls(
            id=str(data["id"]),
            symbol=str(data["symbol"]),
            side=str(data["side"]),
            order_type=str(data.get("order_type", OrderType.MARKET)),
            qty=float(data["qty"]),
            price=float(data["price"]) if data.get("price") is not None else None,
            status=str(data.get("status", OrderStatus.PENDING)),
            created_at=int(data.get("created_at", 0)),
            filled_at=int(data["filled_at"]) if data.get("filled_at") is not None else None,
            filled_price=float(data["filled_price"]) if data.get("filled_price") is not None else None,
            reason=str(data.get("reason", "")),
        )


@dataclass
class PaperPosition:
    symbol: str
    qty: float = 0.0
    avg_price: float = 0.0
    realized_pnl: float = 0.0
    margin: float = 0.0
    leverage: float = 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "qty": self.qty,
            "avg_price": self.avg_price,
            "realized_pnl": self.realized_pnl,
            "margin": self.margin,
            "leverage": self.leverage,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PaperPosition":
        return cls(
            symbol=str(data["symbol"]),
            qty=float(data.get("qty", 0)),
            avg_price=float(data.get("avg_price", 0)),
            realized_pnl=float(data.get("realized_pnl", 0)),
            margin=float(data.get("margin", 0)),
            leverage=max(1.0, float(data.get("leverage", 1))),
        )

    @property
    def side(self) -> str:
        if self.qty > 1e-12:
            return OrderSide.BUY
        if self.qty < -1e-12:
            return OrderSide.SELL
        return ""

    @property
    def is_long(self) -> bool:
        return self.qty > 1e-12


@dataclass
class PaperAccount:
    balance: float = DEFAULT_BALANCE
    initial_balance: float = DEFAULT_BALANCE
    realized_pnl: float = 0.0
    locked_margin: float = 0.0
    leverage: float = DEFAULT_LEVERAGE
    positions: dict[str, PaperPosition] = field(default_factory=dict)
    orders: list[PaperOrder] = field(default_factory=list)
    created_at: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "balance": self.balance,
            "initial_balance": self.initial_balance,
            "realized_pnl": self.realized_pnl,
            "locked_margin": self.locked_margin,
            "leverage": self.leverage,
            "positions": {k: v.to_dict() for k, v in self.positions.items()},
            "orders": [o.to_dict() for o in self.orders],
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PaperAccount":
        return cls(
            balance=float(data.get("balance", DEFAULT_BALANCE)),
            initial_balance=float(data.get("initial_balance", DEFAULT_BALANCE)),
            realized_pnl=float(data.get("realized_pnl", 0)),
            locked_margin=float(data.get("locked_margin", 0)),
            leverage=max(1.0, float(data.get("leverage", DEFAULT_LEVERAGE))),
            positions={
                str(k): PaperPosition.from_dict(v)
                for k, v in (data.get("positions") or {}).items()
            },
            orders=[PaperOrder.from_dict(o) for o in (data.get("orders") or [])],
            created_at=int(data.get("created_at", 0)) or int(time.time() * 1000),
        )


class PaperTradingEngine:
    """模拟交易引擎。"""

    def __init__(self, store: SnapshotStore, state_path: Optional[Path] = None):
        self.store = store
        self.state_path = state_path or (data_dir() / PAPER_STATE_FILE)
        self._lock = threading.Lock()
        self._account = PaperAccount()
        self._load()

    def _load(self) -> None:
        if not self.state_path.exists():
            self._account = PaperAccount(
                balance=DEFAULT_BALANCE,
                initial_balance=DEFAULT_BALANCE,
                realized_pnl=0.0,
                leverage=DEFAULT_LEVERAGE,
                created_at=int(time.time() * 1000),
            )
            return
        try:
            with open(self.state_path, encoding="utf-8") as f:
                data = json.load(f)
            self._account = PaperAccount.from_dict(data)
            self._migrate_legacy_state(data)
            log.info("模拟交易状态已加载: %s", self.state_path)
        except Exception as exc:  # noqa: BLE001
            log.warning("加载模拟交易状态失败，重置账户: %s", exc)
            self._account = PaperAccount(
                balance=DEFAULT_BALANCE,
                initial_balance=DEFAULT_BALANCE,
                realized_pnl=0.0,
                leverage=DEFAULT_LEVERAGE,
                created_at=int(time.time() * 1000),
            )

    def _migrate_legacy_state(self, raw_data: dict[str, Any]) -> None:
        """兼容旧状态：无 leverage/locked_margin 时按 1x 全仓折算。"""
        if "leverage" in raw_data and "locked_margin" in raw_data:
            return
        acc = self._account
        acc.leverage = 1.0
        total_margin = 0.0
        for pos in acc.positions.values():
            pos.leverage = 1.0
            pos.margin = abs(pos.qty * pos.avg_price)
            total_margin += pos.margin
        # 旧 balance 是扣掉成本后的可用余额，需加回成本转为钱包余额
        if total_margin > 0:
            acc.balance += total_margin
            acc.locked_margin = total_margin
        self._save()

    def _save(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.state_path, "w", encoding="utf-8") as f:
                json.dump(self._account.to_dict(), f, ensure_ascii=False, indent=2)
        except Exception as exc:  # noqa: BLE001
            log.warning("保存模拟交易状态失败: %s", exc)

    def resolve_symbol(self, symbol: str) -> str:
        """把用户填的名字/ticker 解析成**注册表里的交易所代码**。

        模拟盘原来只按 symbol 精确查价，于是「Anthropic」这类显示名必然查不到价，
        报「无可用行情」就拒单——用户明明在配置里加了这个合约
        （真实代码 ANTUSDT，ticker ANT，名字 Anthropic）。

        解析顺序（越靠前越权威）：
          1. 注册表 code 精确相等（ANTUSDT）
          2. 注册表名称/ticker 相等（Anthropic / ANT）
          3. 去掉计价后缀再比（ANTHROPICUSDT → ANTHROPIC）
          4. 行情裸代码兜底（只有行情、没有注册项时）
        解析不出来的原样返回，由调用方按原逻辑给出"无可用行情"。
        """
        raw = (symbol or "").strip()
        if not raw:
            return raw
        up = raw.upper()
        base = up.split(".")[0]
        # 允许用户带计价单位/合约后缀与分隔符：ANTHROPICUSDT、ANT-USD、ANT_USDT、ANT.PERP
        compact = base.replace("-", "").replace("_", "").replace("/", "")
        stripped = compact
        for suffix in ("USDT", "USDC", "USD", "PERP"):
            if stripped.endswith(suffix) and len(stripped) > len(suffix):
                stripped = stripped[: -len(suffix)]
                break

        ticks = self.store.prices()
        bare = {str(key).split(".")[0].upper(): str(key) for key in ticks}
        items = getattr(getattr(self.store, "config", None), "items", {}) or {}

        def has_price(code: str) -> bool:
            return code.upper() in bare

        # 1) code 精确
        for item in items.values():
            code = str(getattr(item, "symbol", "") or "").upper()
            if code and code in (up, base):
                return code
        # 2) 名称 / ticker 精确（Anthropic、ANT）
        for item in items.values():
            code = str(getattr(item, "symbol", "") or "").upper()
            label = str(getattr(item, "label", "") or "").upper()
            if not code:
                continue
            if label and label in (up, base, compact, stripped):
                return code
        # 3) 前缀（避免单字符全量命中，至少 3 位）。
        #    多个候选时优先"带计价单位的真实交易对"，否则会落到同名的裸 ticker 上，
        #    导致同一个产品在持仓里出现两个 symbol。
        if len(stripped) >= 3:
            quotes = ("USDT", "USDC", "USD")
            hits = [
                str(getattr(item, "symbol", "") or "").upper()
                for item in items.values()
                if str(getattr(item, "symbol", "") or "").upper().startswith(stripped)
            ]
            hits.sort(key=lambda code: (0 if code.endswith(quotes) else 1, -len(code)))
            for code in hits:
                if has_price(code):
                    return code
        # 4) 行情兜底：用户直接写了行情里存在的裸代码
        for candidate in (up, base, stripped):
            if candidate in bare:
                return candidate
        return up

    def _find_symbol_price(self, symbol: str) -> Optional[float]:
        """从快照中查找 symbol 的最新成交价。"""
        ticks = self.store.prices()
        # 先尝试 key 精确匹配
        if symbol in ticks:
            return ticks[symbol][0]
        # 去掉 .PERP / .SPOT / .WATCH 后缀后的匹配
        base = symbol.split(".")[0]
        if base in ticks:
            return ticks[base][0]
        # 遍历所有 key 找包含 symbol 的
        for key, (price, _stale, _online) in ticks.items():
            if key == symbol or key.startswith(symbol) or key.startswith(base):
                return price
        return None

    def _validate_order(self, side: str, symbol: str, qty: float, order_type: str,
                        price: Optional[float]) -> tuple[bool, str]:
        if side not in (OrderSide.BUY, OrderSide.SELL):
            return False, "side 必须是 buy 或 sell"
        if order_type not in (OrderType.MARKET, OrderType.LIMIT):
            return False, "order_type 必须是 market 或 limit"
        if not symbol or not isinstance(symbol, str):
            return False, "symbol 不能为空"
        try:
            qty = float(qty)
        except (TypeError, ValueError):
            return False, "qty 必须是数字"
        if not math.isfinite(qty) or qty <= 0:
            return False, "qty 必须大于 0"
        if order_type == OrderType.LIMIT:
            try:
                price = float(price) if price is not None else None
            except (TypeError, ValueError):
                return False, "price 必须是数字"
            if price is None or not math.isfinite(price) or price <= 0:
                return False, "限价单必须提供有效 price"
        return True, ""

    def _margin_for(self, qty: float, price: float, leverage: Optional[float] = None) -> float:
        return qty * price / max(1.0, leverage or self._account.leverage)

    def _unrealized_pnl(self) -> float:
        total = 0.0
        for pos in self._account.positions.values():
            price = self._find_symbol_price(pos.symbol)
            if price is None:
                continue
            if pos.is_long:
                total += (price - pos.avg_price) * pos.qty
            else:
                total += (pos.avg_price - price) * abs(pos.qty)
        return total

    def _available_balance(self) -> float:
        return self._account.balance - self._account.locked_margin + self._unrealized_pnl()

    def place_order(self, side: str, symbol: str, qty: float,
                    order_type: str = OrderType.MARKET,
                    price: Optional[float] = None) -> PaperOrder:
        symbol = self.resolve_symbol(symbol)
        ok, reason = self._validate_order(side, symbol, qty, order_type, price)
        order = PaperOrder(
            id=str(uuid.uuid4())[:8],
            symbol=symbol.upper(),
            side=side,
            order_type=order_type,
            qty=float(qty),
            price=float(price) if price is not None else None,
            created_at=int(time.time() * 1000),
        )
        if not ok:
            order.status = OrderStatus.REJECTED
            order.reason = reason
            with self._lock:
                self._account.orders.insert(0, order)
                self._save()
            return order

        with self._lock:
            if order_type == OrderType.MARKET:
                fill_price = self._find_symbol_price(order.symbol)
                if fill_price is None or fill_price <= 0:
                    order.status = OrderStatus.REJECTED
                    order.reason = "无可用行情（该合约行情代码应为 " + order.symbol + "）"
                    self._account.orders.insert(0, order)
                    self._save()
                    return order
                if not self._has_sufficient_margin(order.side, order.symbol, order.qty, fill_price):
                    order.status = OrderStatus.REJECTED
                    order.reason = "可用保证金不足"
                    self._account.orders.insert(0, order)
                    self._save()
                    return order
                self._fill_order(order, fill_price)
            else:
                # 限价单先放入 pending，由 update 循环检查成交
                if not self._has_sufficient_margin(order.side, order.symbol, order.qty, order.price):
                    order.status = OrderStatus.REJECTED
                    order.reason = "可用保证金不足"
                    self._account.orders.insert(0, order)
                    self._save()
                    return order
                self._account.orders.insert(0, order)
                self._save()
        return order

    def _has_sufficient_margin(self, side: str, symbol: str, qty: float, price: float) -> bool:
        """检查新开仓位部分是否有足够可用保证金（双向仓位先平后开）。"""
        if price is None or price <= 0:
            return False
        symbol = symbol.upper()
        pos = self._account.positions.get(symbol)
        open_qty = float(qty)
        if pos is not None:
            if side == OrderSide.BUY and pos.qty < 0:
                open_qty = max(0.0, open_qty - abs(pos.qty))
            elif side == OrderSide.SELL and pos.qty > 0:
                open_qty = max(0.0, open_qty - pos.qty)
        if open_qty <= 1e-12:
            return True
        required = self._margin_for(open_qty, price)
        return self._available_balance() >= required

    def _fill_order(self, order: PaperOrder, price: float) -> None:
        """成交并更新仓位/余额/保证金。支持双向仓位（先平后开）。"""
        order.status = OrderStatus.FILLED
        order.filled_at = int(time.time() * 1000)
        order.filled_price = price

        leverage = self._account.leverage
        pos = self._account.positions.setdefault(order.symbol, PaperPosition(symbol=order.symbol, leverage=leverage))
        qty = order.qty

        if order.side == OrderSide.BUY:
            # 买入：先平空头，剩余开多头
            if pos.qty < 0:
                close_qty = min(qty, abs(pos.qty))
                realized = (pos.avg_price - price) * close_qty
                margin_release = pos.margin * (close_qty / abs(pos.qty)) if pos.qty else 0.0
                pos.realized_pnl += realized
                self._account.realized_pnl += realized
                self._account.balance += margin_release + realized
                self._account.locked_margin -= margin_release
                pos.margin -= margin_release
                pos.qty += close_qty
                qty -= close_qty
            # 剩余开多头
            if qty > 1e-12:
                new_qty = pos.qty + qty
                pos.avg_price = (pos.avg_price * pos.qty + qty * price) / new_qty if new_qty else price
                pos.qty = new_qty
                margin = self._margin_for(qty, price, leverage)
                pos.margin += margin
                self._account.locked_margin += margin
                self._account.balance -= margin
        else:
            # 卖出：先平多头，剩余开空头
            if pos.qty > 0:
                close_qty = min(qty, pos.qty)
                realized = (price - pos.avg_price) * close_qty
                margin_release = pos.margin * (close_qty / pos.qty) if pos.qty else 0.0
                pos.realized_pnl += realized
                self._account.realized_pnl += realized
                self._account.balance += margin_release + realized
                self._account.locked_margin -= margin_release
                pos.margin -= margin_release
                pos.qty -= close_qty
                qty -= close_qty
            # 剩余开空头
            if qty > 1e-12:
                new_qty = abs(pos.qty) + qty
                pos.avg_price = (pos.avg_price * abs(pos.qty) + qty * price) / new_qty if new_qty else price
                pos.qty = -new_qty
                margin = self._margin_for(qty, price, leverage)
                pos.margin += margin
                self._account.locked_margin += margin
                self._account.balance -= margin

        self._account.orders.insert(0, order)
        self._cleanup_position(pos)
        self._save()

    def _cleanup_position(self, pos: PaperPosition) -> None:
        if abs(pos.qty) < 1e-12:
            self._account.positions.pop(pos.symbol, None)

    def cancel_order(self, order_id: str) -> Optional[PaperOrder]:
        with self._lock:
            for order in self._account.orders:
                if order.id == order_id and order.status == OrderStatus.PENDING:
                    order.status = OrderStatus.CANCELLED
                    self._save()
                    return order
        return None

    def close_position(self, symbol: str, qty: Optional[float] = None) -> Optional[PaperOrder]:
        """市价平仓指定标的，未指定数量时全部平仓。"""
        symbol = self.resolve_symbol(symbol).upper().strip()
        if not symbol:
            return None
        pos = self._account.positions.get(symbol)
        if pos is None or abs(pos.qty) < 1e-12:
            return None
        close_qty = abs(float(qty)) if qty is not None else abs(pos.qty)
        if not math.isfinite(close_qty) or close_qty <= 0:
            return None
        close_qty = min(close_qty, abs(pos.qty))
        close_side = OrderSide.SELL if pos.qty > 0 else OrderSide.BUY
        return self.place_order(close_side, symbol, close_qty, OrderType.MARKET)

    def update_limit_orders(self) -> None:
        """检查限价单是否满足成交条件。"""
        with self._lock:
            for order in self._account.orders:
                if order.status != OrderStatus.PENDING or order.order_type != OrderType.LIMIT:
                    continue
                price = self._find_symbol_price(order.symbol)
                if price is None:
                    continue
                if (order.side == OrderSide.BUY and price <= order.price) or \
                   (order.side == OrderSide.SELL and price >= order.price):
                    if not self._has_sufficient_margin(order.side, order.symbol, order.qty, price):
                        continue
                    # 从列表中移除，再重新插入到头部
                    self._account.orders.remove(order)
                    self._fill_order(order, price)

    def reset(self, balance: Optional[float] = None, leverage: Optional[float] = None) -> None:
        initial = balance if balance is not None else float(os.environ.get("PAPER_INITIAL_BALANCE", DEFAULT_BALANCE))
        lev = max(1.0, leverage if leverage is not None else self._account.leverage)
        with self._lock:
            self._account = PaperAccount(
                balance=initial,
                initial_balance=initial,
                realized_pnl=0.0,
                locked_margin=0.0,
                leverage=lev,
                created_at=int(time.time() * 1000),
            )
            self._save()

    def set_leverage(self, leverage: float) -> None:
        """设置账户杠杆。仅影响后续新开仓位，已有仓位保持不变。"""
        lev = max(1.0, float(leverage))
        with self._lock:
            self._account.leverage = lev
            self._save()

    def account_summary(self) -> dict[str, Any]:
        with self._lock:
            positions = list(self._account.positions.values())
            unrealized = 0.0
            market_value = 0.0
            for pos in positions:
                price = self._find_symbol_price(pos.symbol)
                if price is None:
                    continue
                value = abs(pos.qty) * price
                market_value += value
                if pos.is_long:
                    unrealized += (price - pos.avg_price) * pos.qty
                else:
                    unrealized += (pos.avg_price - price) * abs(pos.qty)
            # balance = 钱包余额（含锁定的保证金 + 已实现盈亏）
            # equity = 钱包余额 + 未实现盈亏
            # available = 钱包余额 - 锁定保证金 + 未实现盈亏
            equity = self._account.balance + unrealized
            available = self._account.balance - self._account.locked_margin + unrealized
            return {
                "balance": round(self._account.balance, 8),
                "available": round(available, 8),
                "equity": round(equity, 8),
                "locked_margin": round(self._account.locked_margin, 8),
                "market_value": round(market_value, 8),
                "unrealized_pnl": round(unrealized, 8),
                "realized_pnl": round(self._account.realized_pnl, 8),
                "total_pnl": round(unrealized + self._account.realized_pnl, 8),
                "initial_balance": self._account.initial_balance,
                "leverage": self._account.leverage,
            }

    def positions(self) -> list[dict[str, Any]]:
        with self._lock:
            result = []
            for pos in self._account.positions.values():
                price = self._find_symbol_price(pos.symbol)
                if price is None:
                    result.append({
                        "symbol": pos.symbol,
                        "qty": round(pos.qty, 8),
                        "side": pos.side,
                        "avg_price": round(pos.avg_price, 8),
                        "mark_price": None,
                        "market_value": None,
                        "unrealized_pnl": None,
                        "realized_pnl": round(pos.realized_pnl, 8),
                        "margin": round(pos.margin, 8),
                        "leverage": pos.leverage,
                    })
                    continue
                value = abs(pos.qty) * price
                unrealized = (price - pos.avg_price) * pos.qty if pos.is_long else (pos.avg_price - price) * abs(pos.qty)
                result.append({
                    "symbol": pos.symbol,
                    "qty": round(pos.qty, 8),
                    "side": pos.side,
                    "avg_price": round(pos.avg_price, 8),
                    "mark_price": round(price, 8),
                    "market_value": round(value, 8),
                    "unrealized_pnl": round(unrealized, 8),
                    "realized_pnl": round(pos.realized_pnl, 8),
                    "margin": round(pos.margin, 8),
                    "leverage": pos.leverage,
                })
            return result

    def orders(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            return [o.to_dict() for o in self._account.orders[:limit]]


