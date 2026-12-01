"""指标基类与状态机。

状态机严格区分：

- Confirmed State：上一根**已确认** K 线之后的状态，只能由收盘事件推进。
- Provisional State：当前未收盘 K 线的临时值，始终从 Confirmed State 派生，
  不推进正式状态，也不累积。
- Checkpoint：每 CHECKPOINT_EVERY 根保存一次 Confirmed State，用于历史修正时
  从有效起点重放，而不是在修正点重新初始化（后者会让 EMA/RSI/ATR 漂移）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Sequence

from .types import Candle, IndicatorMeta, OutOfOrderCandle

CHECKPOINT_EVERY = 256


@dataclass
class UpdateResult:
    """一次 update 的结果。"""

    ts: int
    value: Optional[float]
    committed: bool
    provisional: bool
    corrected: bool = False
    needs_backfill: bool = False
    unconfirmed_gap: bool = False
    revision: int = 0


class Indicator:
    """所有指标的基类。

    子类只需实现 `_initial_state()` 与 `_step(state, candle) -> (state, value)`。
    `_step` 必须是纯函数：不得修改传入的 state，必须返回新的 state。
    """

    name: str = "base"
    version: int = 1
    outputs: tuple[str, ...] = ("value",)

    def __init__(self, interval_ms: Optional[int] = None, **params: Any) -> None:
        self.params: dict[str, Any] = dict(params)
        self.interval_ms = interval_ms
        self.reset()

    # ------------------------------------------------------------ 子类实现

    def _initial_state(self) -> Any:  # pragma: no cover - 抽象
        raise NotImplementedError

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:  # pragma: no cover
        raise NotImplementedError

    @property
    def min_bars(self) -> int:
        return 1

    # ------------------------------------------------------------ 生命周期

    def reset(self) -> None:
        self._state: Any = self._initial_state()
        self._state_prev: Any = None
        self._series: list[Optional[float]] = []
        self._times: list[int] = []
        self._checkpoints: list[tuple[int, Any]] = []
        self._confirmed_ts: Optional[int] = None
        self._confirmed_candle: Optional[Candle] = None
        self._provisional_ts: Optional[int] = None
        self._provisional_value: Optional[float] = None
        self._revision = 0

    def warmup(self, candles: Sequence[Candle]) -> list[Optional[float]]:
        """批量计算。会重置状态，返回与 candles 等长的序列。"""
        self.reset()
        for candle in candles:
            self._commit(candle)
        return list(self._series)

    def update(self, candle: Candle, closed: bool = True) -> UpdateResult:
        """增量更新。

        closed=True 表示该 K 线已收盘（最终 OHLCV）；closed=False 表示未收盘，
        只产生临时值。同一根 K 线的重复未收盘更新不会累积。
        """
        if self._confirmed_ts is not None and candle.ts < self._confirmed_ts:
            raise OutOfOrderCandle(
                f"{self.name}: candle {candle.ts} < confirmed {self._confirmed_ts}"
            )

        # ---- 已确认的同一根 K 线 ----
        if candle.ts == self._confirmed_ts:
            if self._confirmed_candle is not None and self._confirmed_candle.same_bar(candle):
                return UpdateResult(
                    ts=candle.ts,
                    value=self._series[-1] if self._series else None,
                    committed=False,
                    provisional=False,
                )
            # 已确认 K 线被修正：从上一根状态重算这一根，不重新初始化
            self._correct_last(candle)
            return UpdateResult(
                ts=candle.ts,
                value=self._series[-1] if self._series else None,
                committed=True,
                provisional=False,
                corrected=True,
                revision=self._revision,
            )

        # ---- 未收盘 ----
        if not closed:
            unconfirmed_gap = False
            if self._provisional_ts is not None and candle.ts > self._provisional_ts:
                # 新 K 线到达，但上一根没有收到收盘确认。
                # 不能假设上一根已经完整收盘，交给调用方补齐后重算。
                unconfirmed_gap = True
            state, value = self._step(self._state, candle)
            self._provisional_ts = candle.ts
            self._provisional_value = value
            return UpdateResult(
                ts=candle.ts,
                value=value,
                committed=False,
                provisional=True,
                unconfirmed_gap=unconfirmed_gap,
            )

        # ---- 新的已确认 K 线 ----
        needs_backfill = False
        if self.interval_ms and self._confirmed_ts is not None:
            expected = self._confirmed_ts + self.interval_ms
            if candle.ts > expected:
                needs_backfill = True
        self._commit(candle)
        return UpdateResult(
            ts=candle.ts,
            value=self._series[-1],
            committed=True,
            provisional=False,
            needs_backfill=needs_backfill,
        )

    # ------------------------------------------------------------ 历史修正

    def apply_correction(self, candles: Sequence[Candle], index: int) -> list[Optional[float]]:
        """修正 candles[index] 起的历史，从有效 checkpoint 重放。

        调用方必须传入从序列起点开始的完整 K 线（或至少覆盖到最近的 checkpoint）。
        绝不在修正点重新初始化递归状态。
        """
        if index <= 0:
            return self.warmup(candles)

        # 找到 index 之前最近的 checkpoint（state 为「该根之后」的状态）
        start_index = -1
        state = self._initial_state()
        kept_checkpoints: list[tuple[int, Any]] = []
        for cp_index, cp_state in self._checkpoints:
            if cp_index <= index - 1:
                start_index = cp_index
                state = cp_state
                kept_checkpoints.append((cp_index, cp_state))
            else:
                break

        if start_index < 0:
            # 没有可用 checkpoint：从序列起点完整重放，绝不在修正点重新初始化
            series: list[Optional[float]] = []
            times: list[int] = []
            replay_from = 0
            state = self._initial_state()
            kept_checkpoints = []
        else:
            series = self._series[: start_index + 1]
            times = self._times[: start_index + 1]
            replay_from = start_index + 1

        checkpoints = kept_checkpoints
        prev_state = None
        for offset in range(replay_from, len(candles)):
            prev_state = state
            state, value = self._step(state, candles[offset])
            series.append(value)
            times.append(candles[offset].ts)
            if (offset + 1) % CHECKPOINT_EVERY == 0:
                checkpoints.append((offset, state))

        self._series = series
        self._times = times
        self._checkpoints = checkpoints
        self._state = state
        self._state_prev = prev_state
        self._confirmed_ts = times[-1] if times else None
        self._confirmed_candle = candles[len(times) - 1] if times else None
        self._provisional_ts = None
        self._provisional_value = None
        self._revision += 1
        return list(self._series)

    # ------------------------------------------------------------ 读取

    def get_series(self) -> list[Optional[float]]:
        return list(self._series)

    def get_times(self) -> list[int]:
        return list(self._times)

    def get_latest(self) -> Optional[float]:
        if self._provisional_ts is not None:
            return self._provisional_value
        return self._series[-1] if self._series else None

    def get_metadata(self) -> IndicatorMeta:
        return IndicatorMeta(
            name=self.name,
            version=self.version,
            params=dict(self.params),
            min_bars=self.min_bars,
            outputs=list(self.outputs),
        )

    # ------------------------------------------------------------ 内部

    def _commit(self, candle: Candle) -> None:
        self._state_prev = self._state
        state, value = self._step(self._state, candle)
        self._state = state
        self._series.append(value)
        self._times.append(candle.ts)
        self._confirmed_ts = candle.ts
        self._confirmed_candle = candle
        if self._provisional_ts == candle.ts:
            self._provisional_ts = None
            self._provisional_value = None
        if len(self._series) % CHECKPOINT_EVERY == 0:
            self._checkpoints.append((len(self._series) - 1, state))

    def _correct_last(self, candle: Candle) -> None:
        base = self._state_prev if self._state_prev is not None else self._initial_state()
        state, value = self._step(base, candle)
        self._state = state
        self._series[-1] = value
        self._times[-1] = candle.ts
        self._confirmed_ts = candle.ts
        self._confirmed_candle = candle
        self._revision += 1
