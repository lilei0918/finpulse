"""Backend risk engine.  No order may bypass this check."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from .models import AccountSnapshot, Decimal, OrderIntent, PositionState, Side, dec


@dataclass
class RiskLimits:
    max_order_notional: Decimal = Decimal("1000")
    max_position_notional: Decimal = Decimal("5000")
    max_leverage: Decimal = Decimal("30")
    max_open_orders: int = 20
    max_positions: int = 5
    max_daily_loss: Decimal = Decimal("500")
    max_daily_loss_pct: Decimal = Decimal("0.20")
    max_margin_usage: Decimal = Decimal("0.8")  # fraction of equity
    max_price_age_ms: int = 30_000
    emergency_stop: bool = False

    def to_dict(self) -> dict:
        return {k: str(v) if isinstance(v, Decimal) else v for k, v in self.__dict__.items()}


@dataclass
class RiskContext:
    account: AccountSnapshot
    quote_price: Optional[Decimal] = None
    quote_ts: Optional[int] = None
    open_orders: int = 0
    positions: list[PositionState] = field(default_factory=list)
    realized_pnl_today: Decimal = Decimal("0")
    daily_loss: Decimal = Decimal("0")


@dataclass
class RiskDecision:
    allowed: bool
    rule: str = ""
    detail: str = ""
    notional: Decimal = Decimal("0")
    margin_required: Decimal = Decimal("0")
    # 非阻断提示：模拟盘触碰风控阈值时只提示，不拦单。
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"allowed": self.allowed, "rule": self.rule, "detail": self.detail,
                "notional": str(self.notional), "margin_required": str(self.margin_required),
                "warnings": list(self.warnings)}


def max_affordable_qty(available: Decimal, price: Decimal,
                       contract_size: Decimal, leverage: Decimal,
                       fee_rate: Decimal = Decimal("0.0005")) -> int:
    """
    用可用保证金能开的最大张数（含手续费）。

    前端点百分比时直接用这个数，避免自己按 30 秒前的余额估算 —— 那会算出
    一个必然被拒的张数（线上出现过 153 张 vs 实际只能 13 张）。
    """
    if price <= 0 or contract_size <= 0 or leverage <= 0 or available <= 0:
        return 0
    per_contract = price * contract_size
    unit = per_contract / max(Decimal("1"), leverage) + per_contract * fee_rate
    if unit <= 0:
        return 0
    return int(available / unit)


class RiskEngine:
    def __init__(self, limits: RiskLimits) -> None:
        self.limits = limits

    #: 这些 mode 是模拟/纸交易，钱不是真的：风控阈值只提示，不拦开仓。
    SIMULATED_MODES = frozenset({"demo", "paper", "sim", "simulated", "testnet"})

    def check(self, intent: OrderIntent, ctx: RiskContext) -> RiskDecision:
        L = self.limits
        # 账户模式以账户快照为准（okx-demo=demo、本地纸交易=paper、实盘=live）。
        simulated = str(ctx.account.mode or "").strip().lower() in self.SIMULATED_MODES
        if L.emergency_stop and not intent.reduce_only:
            return RiskDecision(False, "emergency_stop", "紧急停止开仓已开启")
        inputs = (intent.qty, intent.price, intent.leverage, intent.stop_loss, intent.take_profit,
                  ctx.quote_price, intent.reference_price, ctx.account.total_equity,
                  ctx.account.available_balance, ctx.account.used_margin)
        if any(value is not None and not value.is_finite() for value in inputs):
            return RiskDecision(False, "invalid_number", "交易参数或账户数据含非有限值")
        if intent.qty <= 0:
            return RiskDecision(False, "qty", "数量必须大于 0")
        if intent.order_type.value == "limit" and (intent.price is None or intent.price <= 0):
            return RiskDecision(False, "price", "限价单必须提供正价格")
        if intent.leverage < 1 or intent.leverage > L.max_leverage:
            return RiskDecision(False, "leverage", f"杠杆必须在 1..{L.max_leverage}")
        if intent.leverage != intent.leverage.to_integral_value():
            return RiskDecision(False, "leverage", "杠杆必须为整数")
        price = intent.price or ctx.quote_price or intent.reference_price
        if price is None or price <= 0:
            return RiskDecision(False, "price", "没有可用参考价")
        if ctx.quote_ts is not None:
            age = int(time.time() * 1000) - int(ctx.quote_ts)
            if age > L.max_price_age_ms:
                return RiskDecision(False, "stale_quote", f"行情已过期 {age}ms")
        contract_size = dec(intent.metadata.get("contract_size", "1"), "1")
        if not contract_size.is_finite() or contract_size <= 0:
            return RiskDecision(False, "contract_size", "缺少有效的合约乘数")
        if intent.reduce_only:
            matching = [p for p in ctx.positions if p.symbol == intent.symbol]
            if (len(matching) != 1 or (matching[0].qty > 0) != (intent.side == Side.SELL)
                    or intent.qty > abs(matching[0].qty)):
                return RiskDecision(False, "reduce_only", "方向或数量与当前可平仓位不符")
        notional = intent.qty * contract_size * price
        margin = notional / max(Decimal("1"), intent.leverage)
        if intent.stop_loss is not None:
            if intent.stop_loss <= 0:
                return RiskDecision(False, "stop_loss", "止损价必须为正", notional, margin)
            if intent.side.value == "buy" and intent.stop_loss >= price:
                return RiskDecision(False, "stop_loss", "多单止损价必须低于入场价", notional, margin)
            if intent.side.value == "sell" and intent.stop_loss <= price:
                return RiskDecision(False, "stop_loss", "空单止损价必须高于入场价", notional, margin)
        if intent.take_profit is not None:
            if intent.take_profit <= 0:
                return RiskDecision(False, "take_profit", "止盈价必须为正", notional, margin)
            if intent.side.value == "buy" and intent.take_profit <= price:
                return RiskDecision(False, "take_profit", "多单止盈价必须高于入场价", notional, margin)
            if intent.side.value == "sell" and intent.take_profit >= price:
                return RiskDecision(False, "take_profit", "空单止盈价必须低于入场价", notional, margin)
        if notional > L.max_order_notional:
            return RiskDecision(False, "order_notional",
                                f"单笔名义 {notional} 超过上限 {L.max_order_notional}",
                                notional, margin)
        if ctx.open_orders >= L.max_open_orders:
            return RiskDecision(False, "open_orders",
                                f"未完成订单数 {ctx.open_orders} 已达上限",
                                notional, margin)
        position_notional = sum(
            abs(p.qty) * (p.contract_size or Decimal("1"))
            * (p.mark_price or p.entry_price) for p in ctx.positions)
        if not intent.reduce_only and position_notional + notional > L.max_position_notional:
            return RiskDecision(False, "position_notional",
                                f"账户名义敞口将超过 {L.max_position_notional}",
                                notional, margin)
        if not intent.reduce_only and len(ctx.positions) >= L.max_positions:
            existing = {p.symbol for p in ctx.positions}
            if intent.symbol not in existing:
                return RiskDecision(False, "positions",
                                    f"持仓数已达上限 {L.max_positions}", notional, margin)
        equity_now = ctx.account.total_equity
        if L.max_daily_loss_pct > 0 and equity_now > 0:
            daily_limit = equity_now * L.max_daily_loss_pct
        else:
            daily_limit = L.max_daily_loss
        daily_loss = max(ctx.daily_loss, -ctx.realized_pnl_today)
        # 非阻断提示：模拟盘只提示不拦单。
        # 注意不能在这里 return —— 之前一 return 就把后面的保证金检查全跳过了，
        # 结果模拟盘"保证金不足"要等交易所 51008 才发现。
        warnings: list[str] = []
        if daily_limit > 0 and daily_loss >= daily_limit:
            text = f"当日亏损 {daily_loss:.2f} 已达上限 {daily_limit:.2f} USDT"
            if intent.reduce_only:
                # 平仓永远放行：亏损时更要允许减仓，拦平仓只会把风险锁在账户里。
                pass
            elif simulated:
                warnings.append(f"{text}；模拟盘仅提示，不限制开仓")
            else:
                return RiskDecision(
                    False, "daily_loss", text, notional, margin)
        equity = ctx.account.total_equity
        # 可用保证金检查必须把手续费算进来：只比 margin 时，
        # "保证金刚好够、手续费不够"会被放行到交易所，用户拿到 51008
        # 「Insufficient USDT margin」，看着像账户没钱，实际差几十 U。
        # 一律按吃单费率保守估算：交易所做保证金校验时并不区分 maker/taker，
        # 按 0.02% 算会出现"我们认为够、交易所说不够"（实测 165 张差 14 U）。
        fee_rate = Decimal("0.0005")
        fee = notional * fee_rate
        need = margin + fee
        available = ctx.account.available_balance
        if not intent.reduce_only and (equity <= 0 or need > available):
            max_qty = max_affordable_qty(available, price, contract_size,
                                         intent.leverage, fee_rate)
            return RiskDecision(
                False, "available_margin",
                f"保证金不足：需要 {need:.2f} USDT（保证金 {margin:.2f} + 手续费 {fee:.2f}），"
                f"可用 {available:.2f}；按当前杠杆最多可下 {max_qty} 张（你下了 {intent.qty:.0f} 张）",
                notional, margin)
        if equity > 0:
            used = ctx.account.used_margin + margin
            if used / equity > L.max_margin_usage and not intent.reduce_only:
                return RiskDecision(False, "margin_usage",
                                    f"保证金占用将超过 {L.max_margin_usage:.0%}",
                                    notional, margin)
        if warnings:
            # 保持既有 rule 名（前端按它显示"仅提示"），但不再跳过后面的检查
            return RiskDecision(True, "daily_loss_warn", "；".join(warnings),
                                notional, margin, warnings)
        return RiskDecision(True, "ok", "通过", notional, margin)
