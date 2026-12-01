"""CVD（累计主动成交量差）。

口径：
- Base CVD：Delta = 2 × Taker Buy Base Volume − Total Base Volume
- Quote CVD：Delta = 2 × Taker Buy Quote Volume − Total Quote Volume

数据来自 Binance K 线第 9/10 列；缺失时必须返回 None，不能用 0 或涨跌颜色伪造。
"""

from __future__ import annotations

from typing import Any, Optional

from .base import Indicator
from .types import QUALITY_OK, QUALITY_PARTIAL, Candle, SeriesResult


class CVD(Indicator):
    """累计主动成交量差。"""

    version = 1

    def __init__(self, basis: str = "base", interval_ms: Optional[int] = None) -> None:
        if basis not in {"base", "quote"}:
            raise ValueError("basis 必须是 base 或 quote")
        self.basis = basis
        super().__init__(interval_ms=interval_ms, basis=basis)
        self._cumulative = 0.0

    @property
    def min_bars(self) -> int:
        return 1

    def reset(self) -> None:
        super().reset()
        self._cumulative = 0.0

    def _initial_state(self) -> Any:
        return None

    def _step(self, _state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        if self.basis == "quote":
            taker = candle.taker_buy_quote
            total = candle.quote_volume
        else:
            taker = candle.taker_buy_base
            total = candle.volume
        if taker is None or total is None:
            return None, None
        delta = 2.0 * taker - total
        self._cumulative += delta
        return None, self._cumulative

    def apply_correction(self, candles: list[Candle], _index: int) -> list[Optional[float]]:
        """CVD 无递归状态，直接基于完整 K 线重算整段序列。"""
        values = cvd_series(candles, self.basis)
        self._series = list(values)
        self._times = [c.ts for c in candles]
        last = next((v for v in reversed(self._series) if v is not None), 0.0)
        self._cumulative = float(last)
        self._state = None
        self._state_prev = None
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
