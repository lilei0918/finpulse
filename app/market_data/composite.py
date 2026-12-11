"""FP 综合参考价（三交易所中位数）。

## 规则

- 只取**同一经济标的、同一价格类型**的成分：优先成交价（trade），
  标记价/预言机价不参与合成（语义不同，混进去会算错基差）
- 中位数，不用均值：单家插针不会带偏
- 先剔除离群值（偏离中位数超过 `max_deviation_bps` 的丢弃，通常是某家数据异常）
- 有效来源数决定可信度：
  - 3 家 → `normal`（正常综合参考）
  - 2 家 → `degraded`（降级综合参考）
  - 1 家 → `single`（**不得**称为综合指数，展示为单一市场参考）
  - 0 家 → `unavailable`

## 边界

综合价只用于分析/校验/趋势观察，**不替代**交易所真实成交价，也不用于触发。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median
from typing import Iterable, Optional

#: 单家偏离中位数超过这个值（bps）视为离群，剔除。
DEFAULT_MAX_DEVIATION_BPS = 300.0


@dataclass
class Component:
    venue: str
    price: float
    ts_ms: Optional[int] = None
    price_type: str = "trade"


@dataclass
class Composite:
    base: str
    price: Optional[float]
    state: str                      # normal / degraded / single / unavailable
    components: list[Component] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    dispersion_bps: Optional[float] = None

    @property
    def count(self) -> int:
        return len(self.components)

    def to_dict(self) -> dict:
        return {
            "base": self.base,
            "price": self.price,
            "state": self.state,
            "count": self.count,
            "components": [{"venue": c.venue, "price": c.price,
                            "price_type": c.price_type, "ts_ms": c.ts_ms}
                           for c in self.components],
            "rejected": self.rejected,
            "dispersion_bps": self.dispersion_bps,
            # 明确标注：这不是交易所成交价
            "note": ("单一市场参考（非综合）" if self.state == "single"
                     else "综合参考价，仅用于分析与校验"),
        }


def compute(base: str, parts: Iterable[Component], *,
            max_deviation_bps: float = DEFAULT_MAX_DEVIATION_BPS) -> Composite:
    """合成一个 base 的综合参考价。"""
    valid = [c for c in parts if c.price and c.price > 0]
    if not valid:
        return Composite(base=base, price=None, state="unavailable")

    prices = [c.price for c in valid]
    mid = median(prices)
    kept, rejected = [], []
    for comp in valid:
        dev = abs(comp.price - mid) / mid * 10_000.0
        if dev > max_deviation_bps:
            rejected.append({"venue": comp.venue, "price": comp.price,
                             "deviation_bps": round(dev, 1)})
        else:
            kept.append(comp)

    if not kept:
        # 全部被判离群：不硬造一个价格出来
        return Composite(base=base, price=None, state="unavailable",
                         rejected=rejected)

    final = median([c.price for c in kept])
    spread = (max(c.price for c in kept) - min(c.price for c in kept)) / final * 10_000.0
    state = {3: "normal", 2: "degraded", 1: "single"}.get(len(kept), "normal")
    return Composite(base=base, price=final, state=state, components=kept,
                     rejected=rejected, dispersion_bps=round(spread, 1))
