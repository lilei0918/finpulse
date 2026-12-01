"""成交量类指标：Volume MA / RVOL。"""

from __future__ import annotations

from typing import Any, Optional

from .base import Indicator
from .types import Candle


class VolumeMA(Indicator):
    """成交量均线（对 volume 做 SMA）。"""

    name = "volume_ma"
    version = 1

    def __init__(self, period: int = 20, interval_ms: Optional[int] = None) -> None:
        period = int(period)
        if period < 1:
            raise ValueError("VolumeMA period 必须 >= 1")
        self.period = period
        super().__init__(interval_ms=interval_ms, period=period)

    @property
    def min_bars(self) -> int:
        return self.period

    def _initial_state(self) -> Any:
        return (0, ())

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        n, volumes = state
        volumes = (volumes + (candle.volume,))[-self.period :]
        n += 1
        value = sum(volumes) / self.period if n >= self.period else None
        return (n, volumes), value


class RVOL(Indicator):
    """相对成交量。

    RVOL = 当前成交量 / 前 period 根**已完成** K 线的平均成交量。
    历史均值不包含当前 K 线。均值 <= 0 时返回 None，而不是 0 或 inf。

    未收盘 K 线调用 update(closed=False) 时得到的是临时 RVOL，调用方必须标记，
    不能与收盘值直接比较。
    """

    name = "rvol"
    version = 1

    def __init__(self, period: int = 20, interval_ms: Optional[int] = None) -> None:
        period = int(period)
        if period < 1:
            raise ValueError("RVOL period 必须 >= 1")
        self.period = period
        super().__init__(interval_ms=interval_ms, period=period)

    @property
    def min_bars(self) -> int:
        return self.period + 1

    def _initial_state(self) -> Any:
        return (0, ())

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        n, volumes = state
        value: Optional[float] = None
        if len(volumes) == self.period:
            average = sum(volumes) / self.period
            if average > 0:
                value = candle.volume / average
        n += 1
        return (n, (volumes + (candle.volume,))[-self.period :]), value
