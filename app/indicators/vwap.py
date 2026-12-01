"""VWAP（成交量加权平均价）。

口径说明：本实现基于 K 线的 HLC3 与成交量近似计算，
**不等于**逐笔成交口径的 VWAP，输出中必须标注。
"""

from __future__ import annotations

from typing import Any, Optional, Sequence

from .base import Indicator
from .types import Candle

DAY_MS = 86_400_000
MODES = ("day_utc", "day_local", "week_utc", "anchored", "session")


def session_start_ms(
    ts_ms: int,
    mode: str,
    tz_offset_minutes: int = 0,
    anchor_ts: Optional[int] = None,
    sessions: Optional[Sequence[tuple[int, int]]] = None,
) -> Optional[int]:
    """返回该时间点所属 Session 的起始毫秒。

    - day_utc：UTC 00:00 重置（加密默认）
    - day_local：按给定时区偏移的本地 00:00 重置
    - week_utc：UTC 周一 00:00 重置
    - anchored：固定锚点，锚点之前返回 None
    - session：按传入的交易时段表匹配；缺失时回退 day_utc（调用方需标记 partial）
    """
    if mode == "day_utc":
        return ts_ms - ts_ms % DAY_MS
    if mode == "day_local":
        shift = int(tz_offset_minutes) * 60_000
        local = ts_ms + shift
        return local - local % DAY_MS - shift
    if mode == "week_utc":
        day = ts_ms - ts_ms % DAY_MS
        weekday = ((day // DAY_MS) + 3) % 7  # 1970-01-01 是周四
        return day - weekday * DAY_MS
    if mode == "anchored":
        if anchor_ts is None or ts_ms < anchor_ts:
            return None
        return int(anchor_ts)
    if mode == "session":
        if sessions:
            for start, end in sessions:
                if start <= ts_ms < end:
                    return int(start)
            return None
        return ts_ms - ts_ms % DAY_MS
    return ts_ms - ts_ms % DAY_MS


class VWAP(Indicator):
    """Session / Daily / Weekly / Anchored VWAP。

    状态：(session_start, cum_pv, cum_volume, cum_pv2)。
    cum_pv2 供后续标准差带使用，本阶段不输出。
    """

    name = "vwap"
    version = 1

    def __init__(
        self,
        mode: str = "day_utc",
        tz_offset_minutes: int = 0,
        anchor_ts: Optional[int] = None,
        sessions: Optional[Sequence[tuple[int, int]]] = None,
        interval_ms: Optional[int] = None,
    ) -> None:
        if mode not in MODES:
            raise ValueError(f"VWAP mode 必须是 {MODES}")
        self.mode = mode
        self.tz_offset_minutes = int(tz_offset_minutes)
        self.anchor_ts = anchor_ts
        self.sessions = sessions
        # session 模式缺少时段表时，回退到 day_utc，需要标记数据质量
        self.session_fallback = mode == "session" and not sessions
        super().__init__(
            interval_ms=interval_ms,
            mode=mode,
            tz_offset_minutes=self.tz_offset_minutes,
            anchor_ts=anchor_ts,
        )

    @property
    def min_bars(self) -> int:
        return 1

    def _initial_state(self) -> Any:
        return (None, 0.0, 0.0, 0.0)

    def _step(self, state: Any, candle: Candle) -> tuple[Any, Optional[float]]:
        start = session_start_ms(
            candle.ts,
            self.mode,
            self.tz_offset_minutes,
            self.anchor_ts,
            self.sessions,
        )
        if start is None:
            return (None, 0.0, 0.0, 0.0), None

        session, cum_pv, cum_v, cum_pv2 = state
        if session != start:
            session, cum_pv, cum_v, cum_pv2 = start, 0.0, 0.0, 0.0

        hlc3 = (candle.high + candle.low + candle.close) / 3.0
        volume = candle.volume if candle.volume and candle.volume > 0 else 0.0
        cum_pv += hlc3 * volume
        cum_v += volume
        cum_pv2 += hlc3 * hlc3 * volume
        value = cum_pv / cum_v if cum_v > 0 else None
        return (session, cum_pv, cum_v, cum_pv2), value
