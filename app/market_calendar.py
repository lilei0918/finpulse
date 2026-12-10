"""交易日历：区分「正常休市」与「真的缺数据」。

为什么必须分开：美股周末/节假日没有 K 线是**正常**的，把它算成缺口会让
完整率永远上不去，也会让用户看到一堆假的"缺 288 根"；反过来，如果
把交易时段内的空洞也归成"休市"，那就是在掩盖真实故障。

实测结论（2026-12）：币安 TradFi 永续（NVDAUSDT/XAUUSDT）24 小时都有 K 线，
所以它们的预期根数按 24/7 算；只有美股正股（Yahoo/腾讯源）才走交易日历。
"""
from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from typing import Iterable, Optional

#: 依赖可缺席（离线环境/精简部署）：缺了就退化成"未知时段"，
#: 宁可少判，也不能把休市当缺口。
try:  # pragma: no cover - 依赖存在与否决定分支
    import exchange_calendars as xcals
except Exception:  # noqa: BLE001
    xcals = None  # type: ignore[assignment]

CALENDAR_BY_MARKET = {"us": "XNYS", "hk": "XHKG"}


@lru_cache(maxsize=8)
def _calendar(name: str):
    if xcals is None:
        return None
    try:
        return xcals.get_calendar(name)
    except Exception:  # noqa: BLE001
        return None


def available() -> bool:
    return xcals is not None


def is_session_open(ts_ms: int, market: str = "us") -> Optional[bool]:
    """该时刻是否在交易时段内。日历不可用时返回 None（未知，不当成休市）。"""
    cal = _calendar(CALENDAR_BY_MARKET.get(market, "XNYS"))
    if cal is None:
        return None
    moment = datetime.fromtimestamp(ts_ms / 1000, timezone.utc)
    try:
        return bool(cal.is_open_on_minute(moment.replace(second=0, microsecond=0), ignore_breaks=True))
    except Exception:  # noqa: BLE001
        try:
            return bool(cal.is_session(moment.date())) and bool(
                cal.session_open(moment.date().isoformat())
                <= moment <= cal.session_close(moment.date().isoformat()))
        except Exception:  # noqa: BLE001
            return None


def expected_slots(interval_ms: int, start_ms: int, end_ms: int,
                   market: str = "us", session_only: bool = True) -> Optional[int]:
    """区间内"应有"多少根 K 线。

    `session_only=False` 或日历不可用时返回按全日计算的根数（24/7 口径）。
    """
    if interval_ms <= 0 or end_ms <= start_ms:
        return 0
    if not session_only:
        return (end_ms - start_ms) // interval_ms + 1
    cal = _calendar(CALENDAR_BY_MARKET.get(market, "XNYS"))
    if cal is None:
        return (end_ms - start_ms) // interval_ms + 1
    count = 0
    cursor = (start_ms // interval_ms) * interval_ms
    while cursor <= end_ms:
        if is_session_open(cursor, market):
            count += 1
        cursor += interval_ms
    return count


def classify_gap(gap_start_ms: int, gap_end_ms: int, interval_ms: int,
                 market: str = "us") -> str:
    """给缺口定性：`market_closed`（全在休市）/ `real`（交易时段内缺）/ `unknown`。"""
    if interval_ms <= 0 or gap_end_ms < gap_start_ms:
        return "unknown"
    cal = _calendar(CALENDAR_BY_MARKET.get(market, "XNYS"))
    if cal is None:
        return "unknown"
    inside = 0
    cursor = (gap_start_ms // interval_ms) * interval_ms
    while cursor <= gap_end_ms:
        state = is_session_open(cursor, market)
        if state is None:
            return "unknown"
        if state:
            inside += 1
        cursor += interval_ms
    if inside == 0:
        return "market_closed"
    return "real"


def merge_labels(labels: Iterable[str]) -> str:
    kinds = set(labels)
    if not kinds:
        return "none"
    if kinds == {"market_closed"}:
        return "market_closed"
    if "real" in kinds:
        return "real"
    return "unknown"
