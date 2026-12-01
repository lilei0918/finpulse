"""波动率类指标：ATR（Wilder 平滑）。"""

from __future__ import annotations

from typing import Any, Optional

from .base import Indicator
from .types import Candle


def true_range(candle: Candle, prev_close: Optional[float]) -> float:
    """TR = max(High-Low, |High-PrevClose|, |Low-PrevClose|)。

    第一根没有前收，TR 取 High-Low。
    """
    high_low = candle.high - candle.low
    if prev_close is None:
        return high_low
    return max(high_low, abs(candle.high - prev_close), abs(candle.low - prev_close))


class ATR(Indicator):
    """平均真实波幅。

    - 首个 ATR 出现在第 period 根（前 period 个 TR 的算术平均）。
    - 之后 atr = (atr_prev * (period - 1) + tr) / period。
    """

    name = "atr"
    version = 1

    def __init__(self, period: int = 14, interval_ms: Optional[int] = None) -> None:
        period = int(period)
        if period < 1:
            raise ValueError("ATR period 必须 >= 1")
        self.period = period
        super().__init__(interval_ms=interval_ms, period=period)

    @property
    def min_bars(self) -> int:
        return self.period

    def _initial_state(self) -> Any:
        # (n, prev_close, atr, tr_sum, count, seeded)
        return (0, None, 0.0, 0.0, 0, False)

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        n, prev_close, atr, tr_sum, count, seeded = state
        n += 1
        tr = true_range(candle, prev_close)

        if not seeded:
            tr_sum += tr
            count += 1
            if count >= self.period:
                atr = tr_sum / self.period
                seeded = True
            return (n, candle.close, atr, tr_sum, count, seeded), (atr if seeded else None)

        atr = (atr * (self.period - 1) + tr) / self.period
        return (n, candle.close, atr, tr_sum, count, True), atr


class ATRPercent(Indicator):
    """ATR 百分比：ATR / Close * 100。

    独立实例，避免把两个量塞进同一条序列。
    """

    name = "atr_pct"
    version = 1

    def __init__(self, period: int = 14, interval_ms: Optional[int] = None) -> None:
        period = int(period)
        if period < 1:
            raise ValueError("ATR period 必须 >= 1")
        self.period = period
        # 只借用 ATR 的纯函数状态机，不持有可变实例状态，
        # 否则未收盘临时计算会推进内部状态。
        self._atr = ATR(period)
        super().__init__(interval_ms=interval_ms, period=period)

    @property
    def min_bars(self) -> int:
        return self.period

    def _initial_state(self) -> Any:
        return self._atr._initial_state()

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        atr_state, atr_value = self._atr._step(state, candle)
        if atr_value is None or candle.close == 0:
            return atr_state, None
        return atr_state, atr_value / candle.close * 100.0
