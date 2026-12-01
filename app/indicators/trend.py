"""趋势类指标：SMA / EMA。"""

from __future__ import annotations

from typing import Any, Optional

from .base import Indicator
from .types import Candle


class SMA(Indicator):
    """简单移动平均。初始值为前 period 个收盘价的算术平均。"""

    name = "sma"
    version = 1

    def __init__(self, period: int = 20, interval_ms: Optional[int] = None) -> None:
        period = int(period)
        if period < 1:
            raise ValueError("SMA period 必须 >= 1")
        self.period = period
        super().__init__(interval_ms=interval_ms, period=period)

    @property
    def min_bars(self) -> int:
        return self.period

    def _initial_state(self) -> Any:
        return (0, ())

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        n, closes = state
        closes = (closes + (candle.close,))[-self.period :]
        n += 1
        value = sum(closes) / self.period if n >= self.period else None
        return (n, closes), value


class EMA(Indicator):
    """指数移动平均。

    初始值规则（前后端必须一致）：
    - 前 period 根收盘价的算术平均作为第 period 根的 EMA（与 TA-Lib 的 SMA seed 一致）。
    - 之后 ema_t = close_t * k + ema_{t-1} * (1 - k)，k = 2 / (period + 1)。
    """

    name = "ema"
    version = 1

    def __init__(self, period: int = 21, interval_ms: Optional[int] = None) -> None:
        period = int(period)
        if period < 1:
            raise ValueError("EMA period 必须 >= 1")
        self.period = period
        self.k = 2.0 / (period + 1.0)
        super().__init__(interval_ms=interval_ms, period=period)

    @property
    def min_bars(self) -> int:
        return self.period

    def _initial_state(self) -> Any:
        return (0, 0.0, None)

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        n, seed_sum, ema = state
        n += 1
        if n < self.period:
            return (n, seed_sum + candle.close, None), None
        if n == self.period:
            ema = (seed_sum + candle.close) / self.period
            return (n, 0.0, ema), ema
        ema = candle.close * self.k + float(ema) * (1.0 - self.k)
        return (n, 0.0, ema), ema
