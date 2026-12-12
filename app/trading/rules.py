"""合约交易规则：从交易所元数据动态取，禁止硬编码。

为什么必须有这一层：
- 币安的 tickSize / stepSize / MIN_NOTIONAL / MARKET_LOT_SIZE 每个合约都不同，
  硬编码或复用 `pricePrecision`（小数位）会算错——`quantityPrecision=4` 是小数位，
  `stepSize=0.0001` 才是步进；两者数值恰好相同的时候居多，所以这类错误很难发现。
- 不校验就只能等交易所拒单（`-1013` 精度错、`-4164` 名义不足、`-4003` 数量超限），
  用户看到的是英文错误码，而且下单动作已经发出去了。

这里只做**本地预校验**：数值合法不等于可成交，最终仍以交易所返回为准。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Optional

ZERO = Decimal("0")


def fmt(value: Optional[Decimal]) -> str:
    """十进制原样输出，避免 Decimal.normalize() 把 50 变成 5E+1。"""
    if value is None:
        return "-"
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _dec(value: Any) -> Optional[Decimal]:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except Exception:  # noqa: BLE001 - 交易所字段偶尔是奇怪字符串
        return None


def _step_of(precision: Any) -> Optional[Decimal]:
    """ccxt 的 precision 字段：多数交易所给的是步进值（0.0001），不是小数位。"""
    dec = _dec(precision)
    if dec is None or dec <= 0:
        return None
    return dec


@dataclass
class TradingRules:
    """单个合约的下单约束。缺字段一律视为"交易所没给"，不做限制也不当 0。"""

    symbol: str
    tick_size: Optional[Decimal] = None
    step_size: Optional[Decimal] = None
    min_qty: Optional[Decimal] = None
    max_qty: Optional[Decimal] = None
    market_max_qty: Optional[Decimal] = None
    min_notional: Optional[Decimal] = None
    price_min: Optional[Decimal] = None
    price_max: Optional[Decimal] = None
    contract_size: Decimal = Decimal("1")
    active: bool = True
    raw: dict = field(default_factory=dict)

    # ---------------------------------------------------------------- 构造
    @classmethod
    def from_market(cls, market: dict) -> "TradingRules":
        """从 ccxt market 结构构造。

        ccxt 已经把 exchangeInfo 的 filters 归一化到 precision/limits，
        但 MARKET_LOT_SIZE 与 LOT_SIZE 的差异在 limits.market，
        MIN_NOTIONAL 在 limits.cost.min，这三个都要取。
        """
        limits = market.get("limits") or {}
        amount = limits.get("amount") or {}
        market_limits = limits.get("market") or {}
        price = limits.get("price") or {}
        cost = limits.get("cost") or {}
        precision = market.get("precision") or {}
        return cls(
            symbol=str(market.get("symbol") or ""),
            tick_size=_step_of(precision.get("price")),
            step_size=_step_of(precision.get("amount")),
            min_qty=_dec(amount.get("min")),
            max_qty=_dec(amount.get("max")),
            market_max_qty=_dec(market_limits.get("max")),
            min_notional=_dec(cost.get("min")),
            price_min=_dec(price.get("min")),
            price_max=_dec(price.get("max")),
            contract_size=_dec(market.get("contractSize")) or Decimal("1"),
            active=bool(market.get("active", True)),
            raw={"limits": limits, "precision": precision},
        )

    # ---------------------------------------------------------------- 取整
    def round_qty(self, qty: Decimal, *, mode: str = "down") -> Decimal:
        """按 stepSize 取整。默认向下（宁可少下，不可多下）。"""
        step = self.step_size
        if step is None or step <= 0:
            return qty
        steps = qty / step
        rounding = {"down": "ROUND_DOWN", "up": "ROUND_CEILING"}.get(mode, "ROUND_HALF_UP")
        whole = steps.to_integral_value(rounding=rounding)
        return (whole * step).quantize(step)

    def round_price(self, price: Decimal) -> Decimal:
        tick = self.tick_size
        if tick is None or tick <= 0:
            return price
        return (price / tick).to_integral_value(rounding="ROUND_HALF_UP") * tick

    # ---------------------------------------------------------------- 校验
    def validate(self, *, qty: Decimal, price: Optional[Decimal],
                 order_type: str, reference_price: Optional[Decimal] = None
                 ) -> list[str]:
        """返回违规项（空列表表示通过）。只报**确定的**问题，不猜。

        reference_price 用于市价单估算名义（市价单没有限价，用标记价/最新价）。
        """
        problems: list[str] = []
        if not self.active:
            problems.append("该合约当前不可交易（交易所标记为非活跃/暂停）")

        if qty <= 0:
            problems.append("数量必须大于 0")
            return problems

        step = self.step_size
        if step and (qty % step) != 0:
            problems.append(
                f"数量必须是最小步进 {fmt(step)} 的整数倍"
                f"（当前 {fmt(qty)}，建议 {fmt(self.round_qty(qty))}）")

        if self.min_qty is not None and qty < self.min_qty:
            problems.append(f"数量低于最小下单量 {fmt(self.min_qty)}")
        if self.max_qty is not None and qty > self.max_qty:
            problems.append(f"数量超过最大下单量 {fmt(self.max_qty)}")

        is_market = order_type in ("market",)
        if is_market and self.market_max_qty is not None and qty > self.market_max_qty:
            problems.append(
                f"市价单单笔上限 {fmt(self.market_max_qty)}，"
                f"超出请拆单或改用限价单")

        # 名义价值：限价用委托价，市价用参考价
        notional_price = price if (price is not None and price > 0) else reference_price
        if self.min_notional is not None and notional_price and notional_price > 0:
            notional = qty * notional_price
            if notional < self.min_notional:
                need_qty = (self.min_notional / notional_price)
                need_qty = self.round_qty(need_qty, mode="up") if self.step_size else need_qty
                problems.append(
                    f"名义价值 {notional:.2f} 低于最小要求 {fmt(self.min_notional)}"
                    f"（按当前价至少需 {fmt(need_qty)} 张）")

        if price is not None:
            if is_market:
                problems.append("市价单不应携带委托价")
            else:
                tick = self.tick_size
                if tick and (price % tick) != 0:
                    problems.append(
                        f"价格必须是最小变动 {fmt(tick)} 的整数倍"
                        f"（当前 {fmt(price)}，建议 {fmt(self.round_price(price))}）")
                if self.price_min is not None and price < self.price_min:
                    problems.append(f"价格低于允许下限 {fmt(self.price_min)}")
                if self.price_max is not None and price > self.price_max:
                    problems.append(f"价格高于允许上限 {fmt(self.price_max)}")
                # 限价单最小名义同样成立（交易所按委托价计算）
                if (self.min_notional is not None and price > 0
                        and qty * price < self.min_notional):
                    # 上面按 notional_price 已算过，这里只在市价分支漏算时补充
                    pass
        return problems


__all__ = ["TradingRules"]
