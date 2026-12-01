"""SMC 市场结构：Swing / BOS / CHoCH / FVG。

防未来数据是硬要求：
- Swing 只有右侧 right 根收完之后才成立，之前不得输出。
- BOS / CHoCH 使用**收盘价**突破，信号只出现在突破那根，不回填到更早。
- FVG 由第 i-2 / i-1 / i 三根构成，只能在第 i 根收盘后存在。

所有状态都是不可变元组，保证未收盘临时值不会污染正式状态。
"""

from __future__ import annotations

from typing import Any, Optional

from .base import Indicator
from .types import Candle

WINDOW_CAP = 64


def _confirm_swing(window: tuple[float, ...], left: int, right: int, want_high: bool) -> Optional[float]:
    """window 长度必须为 left+right+1，候选点在下标 left。"""
    if len(window) != left + right + 1:
        return None
    candidate = window[left]
    for i, value in enumerate(window):
        if i == left:
            continue
        if want_high:
            if value > candidate:
                return None
        else:
            if value < candidate:
                return None
    return candidate


class _SwingIndicator(Indicator):
    want_high = True

    def __init__(self, left: int = 5, right: int = 5, interval_ms: Optional[int] = None) -> None:
        left, right = int(left), int(right)
        if left < 1 or right < 1:
            raise ValueError("swing 的 left/right 必须 >= 1")
        self.left, self.right = left, right
        super().__init__(interval_ms=interval_ms, left=left, right=right)

    @property
    def min_bars(self) -> int:
        return self.left + self.right + 1

    def _initial_state(self) -> Any:
        # (window, last_confirmed)
        return ((), None)

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        window, last = state
        value = candle.high if self.want_high else candle.low
        size = self.left + self.right + 1
        window = (window + (value,))[-size:]
        confirmed = _confirm_swing(window, self.left, self.right, self.want_high)
        if confirmed is not None:
            last = confirmed
        return (window, last), last


class SwingHigh(_SwingIndicator):
    name = "swing_high"
    version = 1
    want_high = True


class SwingLow(_SwingIndicator):
    name = "swing_low"
    version = 1
    want_high = False


# (highs_window, lows_window, last_high, last_low, trend)
StructureState = tuple


def _structure_step(
    state: StructureState, candle: Candle, left: int, right: int
) -> tuple[StructureState, int]:
    highs, lows, last_high, last_low, trend = state
    size = left + right + 1
    highs = (highs + (candle.high,))[-size:]
    lows = (lows + (candle.low,))[-size:]

    confirmed_high = _confirm_swing(highs, left, right, True)
    if confirmed_high is not None:
        last_high = confirmed_high
    confirmed_low = _confirm_swing(lows, left, right, False)
    if confirmed_low is not None:
        last_low = confirmed_low

    event = 0
    if last_high is not None and candle.close > last_high:
        event = 1
        trend = 1
        last_high = None  # 突破后该 swing 失效
    elif last_low is not None and candle.close < last_low:
        event = -1
        trend = -1
        last_low = None
    return (highs, lows, last_high, last_low, trend), event


class BOS(Indicator):
    """Break of Structure：与既有趋势同向的突破。"""

    name = "bos"
    version = 1

    def __init__(self, left: int = 5, right: int = 5, interval_ms: Optional[int] = None) -> None:
        left, right = int(left), int(right)
        self.left, self.right = left, right
        super().__init__(interval_ms=interval_ms, left=left, right=right)

    @property
    def min_bars(self) -> int:
        return self.left + self.right + 2

    def _initial_state(self) -> Any:
        return ((), (), None, None, 0)

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        previous_trend = state[4]
        state, event = _structure_step(state, candle, self.left, self.right)
        if event == 0:
            return state, None
        if previous_trend == 0 or event == previous_trend:
            return state, float(event)
        return state, None


class CHoCH(Indicator):
    """Change of Character：与既有趋势反向的突破。"""

    name = "choch"
    version = 1

    def __init__(self, left: int = 5, right: int = 5, interval_ms: Optional[int] = None) -> None:
        left, right = int(left), int(right)
        self.left, self.right = left, right
        super().__init__(interval_ms=interval_ms, left=left, right=right)

    @property
    def min_bars(self) -> int:
        return self.left + self.right + 2

    def _initial_state(self) -> Any:
        return ((), (), None, None, 0)

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        previous_trend = state[4]
        state, event = _structure_step(state, candle, self.left, self.right)
        if event == 0 or previous_trend == 0:
            return state, None
        if event != previous_trend:
            return state, float(event)
        return state, None


class FVG(Indicator):
    """Fair Value Gap。

    值 = 缺口大小（价格单位）：多头为正、空头为负，其余 None。
    只标记形成当根；填补进度由 `fvg_events` 单独计算。
    """

    name = "fvg"
    version = 1

    def __init__(self, interval_ms: Optional[int] = None) -> None:
        super().__init__(interval_ms=interval_ms)

    @property
    def min_bars(self) -> int:
        return 3

    def _initial_state(self) -> Any:
        return (None, None)

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        prev2, prev1 = state
        value: Optional[float] = None
        if prev2 is not None and prev1 is not None:
            if candle.low > prev2.high:
                value = candle.low - prev2.high
            elif candle.high < prev2.low:
                value = candle.high - prev2.low
        return (prev1, candle), value


def fvg_events(candles: list[Candle]) -> list[dict]:
    """完整 FVG 列表，含填补进度（用于事件与扫描）。"""
    events: list[dict] = []
    for i in range(2, len(candles)):
        a, c = candles[i - 2], candles[i]
        if c.low > a.high:
            top, bottom, kind = c.low, a.high, "bullish"
        elif c.high < a.low:
            top, bottom, kind = a.low, c.high, "bearish"
        else:
            continue
        size = top - bottom
        filled = 0.0
        for later in candles[i + 1 :]:
            if kind == "bullish":
                penetrated = min(max(later.low, bottom), top) - bottom
            else:
                penetrated = top - max(min(later.high, top), bottom)
            filled = max(filled, penetrated)
            if filled >= size:
                break
        ratio = min(1.0, filled / size) if size > 0 else 0.0
        events.append({
            "index": i,
            "ts": c.ts,
            "kind": kind,
            "top": top,
            "bottom": bottom,
            "size": size,
            "fill_ratio": round(ratio, 4),
            "filled": ratio >= 0.999,
        })
    return events
