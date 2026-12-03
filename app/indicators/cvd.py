"""CVD（累计主动成交量差）。

口径：
- Base CVD：Delta = 2 × Taker Buy Base Volume − Total Base Volume
- Quote CVD：Delta = 2 × Taker Buy Quote Volume − Total Quote Volume

数据来自 Binance K 线第 9/10 列；缺失时必须返回 None，不能用 0 或涨跌颜色伪造。

状态设计（纯函数式）：
- 唯一状态是累计值，`_initial_state()` 返回 0.0。
- `_step(state, candle)` 返回 `(state + delta, state + delta)`，不读也不写实例字段。
- 未收盘（provisional）路径只从已确认状态派生，不推进正式状态；否则同一根 K 线
  的 provisional 更新与收盘提交会各自累加一次，造成整条序列漂移。
"""

from __future__ import annotations

from typing import Any, Optional

from .base import Indicator
from .types import QUALITY_OK, QUALITY_PARTIAL, Candle, SeriesResult


class CVD(Indicator):
    """累计主动成交量差。"""

    version = 2

    def __init__(self, basis: str = "base", interval_ms: Optional[int] = None) -> None:
        if basis not in {"base", "quote"}:
            raise ValueError("basis 必须是 base 或 quote")
        self.basis = basis
        super().__init__(interval_ms=interval_ms, basis=basis)

    @property
    def min_bars(self) -> int:
        return 1

    def _initial_state(self) -> float:
        return 0.0

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        delta = _delta_of(candle, self.basis)
        if delta is None:
            # 缺失 taker 数据的 K 线返回 None，但累计状态保持不变（不按 0 计入）。
            return state, None
        cumulative = float(state) + delta
        return cumulative, cumulative

    def apply_correction(self, candles: list[Candle], _index: int) -> list[Optional[float]]:
        """CVD 状态只是累计值，任何修正都整段重放，并同步正式状态。

        不使用 checkpoint：全量重放与批量参考实现完全一致，且不会在修正点
        重新初始化累计值。
        """
        state = self._initial_state()
        prev_state: Any = None
        values: list[Optional[float]] = []
        for candle in candles:
            prev_state = state
            state, value = self._step(state, candle)
            values.append(value)
        self._series = values
        self._times = [c.ts for c in candles]
        self._state = state
        self._state_prev = prev_state
        self._confirmed_ts = self._times[-1] if self._times else None
        self._confirmed_candle = candles[-1] if candles else None
        self._provisional_ts = None
        self._provisional_value = None
        self._revision += 1
        return list(self._series)


def cvd_series(candles: list[Candle], basis: str = "base") -> list[Optional[float]]:
    """非状态化的一次性 CVD 计算。"""
    cumulative = 0.0
    out: list[Optional[float]] = []
    for c in candles:
        delta = _delta_of(c, basis)
        if delta is None:
            out.append(None)
            continue
        cumulative += delta
        out.append(cumulative)
    return out


def _delta_of(candle: Candle, basis: str) -> Optional[float]:
    if basis == "quote":
        taker = candle.taker_buy_quote
        total = candle.quote_volume
    else:
        taker = candle.taker_buy_base
        total = candle.volume
    if taker is None or total is None:
        return None
    return 2.0 * taker - total


def cvd_result(candles: list[Candle], basis: str = "base") -> SeriesResult:
    """便捷函数：一次性计算整段 CVD。"""
    indicator = CVD(basis=basis)
    values = indicator.warmup(candles)
    quality = QUALITY_OK
    if all(v is None for v in values):
        quality = QUALITY_PARTIAL
    return SeriesResult(
        name="cvd",
        params={"basis": basis},
        version=CVD.version,
        times=indicator.get_times(),
        values=values,
        quality=quality,
    )
