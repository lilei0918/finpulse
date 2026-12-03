"""VWAP（成交量加权平均价）与标准差带。

口径说明：本实现基于 K 线的 HLC3 与成交量近似计算，
**不等于**逐笔成交口径的 VWAP，输出中必须标注。
"""

from __future__ import annotations

import math
from typing import Any, Optional, Sequence

from .base import Indicator
from .types import Candle

DAY_MS = 86_400_000
MODES = ("day_utc", "day_local", "week_utc", "anchored", "session")
OUTPUTS = ("vwap", "upper_1", "lower_1", "upper_2", "lower_2", "upper_3", "lower_3")
MARKETS = ("crypto", "us", "hk", "cn", "jp", "tw", "kr")

# 固定 UTC 偏移（分钟）。夏令时/节假日由调用方显式传入 sessions 覆盖；
# 未覆盖的市场使用 day_utc 并标记 partial。
_MARKET_OFFSET_MINUTES: dict[str, int] = {
    "us": -300,   # America/New_York 标准时间；DST 期间误差 1h
    "hk": 480,    # Asia/Hong_Kong
    "cn": 480,    # Asia/Shanghai
    "jp": 540,    # Asia/Tokyo
    "tw": 480,    # Asia/Taipei
    "kr": 540,    # Asia/Seoul
}

_MARKET_RANGES_MINUTES: dict[str, list[tuple[int, int]]] = {
    "us": [(9 * 60 + 30, 16 * 60)],
    "hk": [(9 * 60 + 30, 12 * 60), (13 * 60, 16 * 60)],
    "cn": [(9 * 60 + 30, 11 * 60 + 30), (13 * 60, 15 * 60)],
    "jp": [(9 * 60, 11 * 60 + 30), (12 * 60 + 30, 15 * 60)],
    "tw": [(9 * 60, 13 * 60 + 30)],
    "kr": [(9 * 60, 15 * 60 + 30)],
}


def _day_start_local(ts_ms: int, tz_offset_minutes: int) -> int:
    """返回本地日期 00:00 对应的 UTC 毫秒。"""
    shift = int(tz_offset_minutes) * 60_000
    local = ts_ms + shift
    return local - local % DAY_MS - shift


def _week_start_utc(ts_ms: int) -> int:
    day = ts_ms - ts_ms % DAY_MS
    weekday = ((day // DAY_MS) + 3) % 7  # 1970-01-01 是周四
    return day - weekday * DAY_MS


def session_start_ms(
    ts_ms: int,
    mode: str,
    tz_offset_minutes: int = 0,
    anchor_ts: Optional[int] = None,
    sessions: Optional[Sequence[tuple[int, int]]] = None,
    market: Optional[str] = None,
) -> Optional[int]:
    """返回该时间点所属 Session 的起始毫秒。

    - day_utc：UTC 00:00 重置（加密默认）
    - day_local：按给定时区偏移的本地 00:00 重置
    - week_utc：UTC 周一 00:00 重置
    - anchored：固定锚点，锚点之前返回 None
    - session：按传入的交易时段表或内置市场日历匹配；
      两者皆无时回退 day_utc（调用方需标记 partial）
    """
    if mode == "day_utc":
        return ts_ms - ts_ms % DAY_MS
    if mode == "day_local":
        return _day_start_local(ts_ms, tz_offset_minutes)
    if mode == "week_utc":
        return _week_start_utc(ts_ms)
    if mode == "anchored":
        if anchor_ts is None or ts_ms < anchor_ts:
            return None
        return int(anchor_ts)
    if mode == "session":
        ranges = list(sessions) if sessions else None
        if not ranges and market:
            ranges = _MARKET_RANGES_MINUTES.get(market)
        if ranges:
            tz = tz_offset_minutes if tz_offset_minutes else _MARKET_OFFSET_MINUTES.get(market, 0)
            day_start = _day_start_local(ts_ms, tz)
            # 用 UTC 星期几近似判断周末；完整节假日需要外部 sessions 覆盖
            weekday = ((day_start // DAY_MS) + 3) % 7
            if market and market != "crypto" and weekday in (5, 6):
                return None
            local_minutes = (ts_ms - day_start) // 60_000
            for start, end in ranges:
                if start <= local_minutes < end:
                    return int(day_start + start * 60_000)
            return None
        return ts_ms - ts_ms % DAY_MS
    return ts_ms - ts_ms % DAY_MS


class VWAP(Indicator):
    """Session / Daily / Weekly / Anchored VWAP，可选标准差带。

    状态：(session_start, cum_pv, cum_volume, cum_pv2)。
    cum_pv2 用于计算成交量加权标准差带。
    """

    name = "vwap"
    version = 2
    outputs = ("vwap", "upper_1", "lower_1", "upper_2", "lower_2", "upper_3", "lower_3")

    def __init__(
        self,
        mode: str = "day_utc",
        tz_offset_minutes: int = 0,
        anchor_ts: Optional[int] = None,
        sessions: Optional[Sequence[tuple[int, int]]] = None,
        market: Optional[str] = None,
        output: str = "vwap",
        interval_ms: Optional[int] = None,
    ) -> None:
        if mode not in MODES:
            raise ValueError(f"VWAP mode 必须是 {MODES}")
        if output not in OUTPUTS:
            raise ValueError(f"VWAP output 必须是 {OUTPUTS}")
        if market is not None and market not in MARKETS:
            raise ValueError(f"VWAP market 必须是 {MARKETS}")
        if anchor_ts is not None:
            anchor_ts = int(anchor_ts)
            if anchor_ts < 0:
                raise ValueError("VWAP anchor_ts 必须 >= 0（毫秒 UTC 时间戳）")
        self.mode = mode
        self.tz_offset_minutes = int(tz_offset_minutes)
        self.anchor_ts = anchor_ts
        self.sessions = sessions
        self.market = market if market else None
        self.output = output
        # session 模式缺少时段表和市场日历时，回退到 day_utc（由 registry 的
        # quality_hint 降级为 partial 并在 detail 中透出 session_fallback）。
        self.session_fallback = mode == "session" and not sessions and not self.market
        super().__init__(
            interval_ms=interval_ms,
            mode=mode,
            tz_offset_minutes=self.tz_offset_minutes,
            anchor_ts=anchor_ts,
            market=self.market,
            output=output,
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
            self.market,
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
        vwap = cum_pv / cum_v if cum_v > 0 else None
        value: Optional[float] = None
        if vwap is not None:
            if self.output == "vwap":
                value = vwap
            else:
                variance = (cum_pv2 / cum_v) - (vwap * vwap)
                std = math.sqrt(max(0.0, variance))
                multiplier = int(self.output.split("_")[1])
                value = vwap + (std * multiplier) if self.output.startswith("upper") else vwap - (std * multiplier)
        return (session, cum_pv, cum_v, cum_pv2), value
