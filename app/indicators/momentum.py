"""动量类指标：RSI（Wilder 平滑）。"""

from __future__ import annotations

from typing import Any, Optional

from .base import Indicator
from .types import Candle


def rsi_from_averages(avg_gain: float, avg_loss: float) -> float:
    """由平均涨跌幅得到 RSI。

    边界定义（文档化，避免与不同平台口径冲突）：
    - avg_loss == 0 且 avg_gain > 0 → 100
    - avg_gain == 0 且 avg_loss > 0 → 0
    - 两者都为 0（完全横盘）→ 50
    """
    if avg_loss == 0.0 and avg_gain == 0.0:
        return 50.0
    if avg_loss == 0.0:
        return 100.0
    if avg_gain == 0.0:
        return 0.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


class RSI(Indicator):
    """相对强弱指标。

    Wilder 规则：
    - 第一个值出现在第 period+1 根（需要 period 个涨跌幅）。
    - 首个平均涨/跌幅为前 period 个涨跌幅的算术平均。
    - 之后 avg = (prev * (period - 1) + current) / period。
    """

    name = "rsi"
    version = 1

    def __init__(self, period: int = 14, interval_ms: Optional[int] = None) -> None:
        period = int(period)
        if period < 1:
            raise ValueError("RSI period 必须 >= 1")
        self.period = period
        super().__init__(interval_ms=interval_ms, period=period)

    @property
    def min_bars(self) -> int:
        return self.period + 1

    def _initial_state(self) -> Any:
        # (n, prev_close, avg_gain, avg_loss, acc_gain, acc_loss, deltas, seeded)
        return (0, None, 0.0, 0.0, 0.0, 0.0, 0, False)

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        n, prev, avg_gain, avg_loss, acc_gain, acc_loss, deltas, seeded = state
        n += 1
        if prev is None:
            return (n, candle.close, 0.0, 0.0, 0.0, 0.0, 0, False), None

        delta = candle.close - float(prev)
        gain = delta if delta > 0 else 0.0
        loss = -delta if delta < 0 else 0.0

        if not seeded:
            acc_gain += gain
            acc_loss += loss
            deltas += 1
            if deltas >= self.period:
                avg_gain = acc_gain / self.period
                avg_loss = acc_loss / self.period
                seeded = True
            value = rsi_from_averages(avg_gain, avg_loss) if seeded else None
            return (n, candle.close, avg_gain, avg_loss, acc_gain, acc_loss, deltas, seeded), value

        avg_gain = (avg_gain * (self.period - 1) + gain) / self.period
        avg_loss = (avg_loss * (self.period - 1) + loss) / self.period
        return (
            n,
            candle.close,
            avg_gain,
            avg_loss,
            acc_gain,
            acc_loss,
            deltas,
            True,
        ), rsi_from_averages(avg_gain, avg_loss)
