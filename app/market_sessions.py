"""市场时段：规则表 + 时区 → 当前时段与下一个时段边界。

设计要点：

- **纯函数**：只有 `zoneinfo` 换算与算术，无网络、无 IO、无 `await`，微秒级，
  可以安全地放在请求路径里（`AGENTS.md` §3.1「不阻塞事件循环」）。
- **不含节假日日历**：规则表只描述「本地时间的开收盘区间」，所以每行带
  `quality="derived"` 与 `detail` 说明；时区数据缺失 / 市场未知时返回
  `session="unknown"` + `next_change_ts=None`，**绝不用「已收盘」蒙**
  （`AGENTS.md` §3.2「缺失值一律 null，禁止用 0 填充」）。
- **DST 正确**：`next_change_ts` 用交易所本地时区换算成绝对 epoch 毫秒，
  夏令时切换后同一 ET 墙钟时刻对应不同 UTC 时刻，这里天然正确。
- 与 `app/models.py` 的 `SESSION_*` 常量共用字符串，前端 `SessionCode`
  与返回值逐字一致，不另立映射表。
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from .config import (
    MARKET_SESSION_RULES,
    MARKET_SESSION_RULES_COVERAGE_START_MS,
    MARKET_SESSION_SPECS,
    US_23H_START_MS,
)
from .models import (
    SESSION_247, SESSION_CLOSED, SESSION_OVERNIGHT, SESSION_POST,
    SESSION_PRE, SESSION_REGULAR,
)

# 无法判定时的时段值（与前端 SessionCode 的 "unknown" 逐字一致）。
SESSION_UNKNOWN = "unknown"

QUALITY_DERIVED = "derived"
QUALITY_UNKNOWN = "unknown"

# 规则推算的固有说明：没有节假日日历，元旦/春节等休市日仍会算成盘中。
DETAIL_NO_HOLIDAYS = "规则推算，未含节假日日历"
DETAIL_24X7 = "24x7 恒真，无时段边界"

# 周六 / 周日一律休市（datetime.weekday(): 周一=0）。
WEEKEND = (5, 6)

# 向前最多搜 8 天：足以跨过周末与长假期，避免死循环。
_MAX_LOOKAHEAD_DAYS = 8


def _parse_hhmm(value: str) -> tuple[int, int]:
    """把 `"09:30"` 解析成 `(9, 30)`；格式错误直接抛 ValueError（由调用方兜底）。"""
    hour_text, _, minute_text = str(value).partition(":")
    return int(hour_text), int(minute_text or 0)


def _at(day: date, hhmm: str, tz: ZoneInfo) -> datetime:
    """本地日期 + `"HH:MM"` → 带时区的 datetime。"""
    hour, minute = _parse_hhmm(hhmm)
    return datetime.combine(day, time(hour=hour, minute=minute), tzinfo=tz)


def _base_row(market: str, spec: dict[str, str]) -> dict[str, Any]:
    """一行时段结果，默认取「无法判定」的最保守值。"""
    return {
        "market": market,
        "label": spec.get("label") or market,
        "session": SESSION_UNKNOWN,
        "next_change_ts": None,
        "timezone": spec.get("timezone") or "",
        "source": spec.get("source") or "",
        "quality": QUALITY_UNKNOWN,
        "coverage_start": None,
        "detail": None,
    }


def _unknown_row(market: str, detail: str) -> dict[str, Any]:
    """无法判定的一行：`unknown` + `next_change_ts=None`，并在 detail 里写原因。"""
    spec = MARKET_SESSION_SPECS.get(market) or {}
    row = _base_row(market, spec)
    row["detail"] = detail
    return row


DETAIL_US_23H = "23/5 交易（2026-12-06 起）；规则推算，未含节假日日历"


def _us_23h_session(now_ms: int) -> dict[str, Any]:
    """2026-12-06 21:00 ET 起的美股 23/5 交易时段。"""
    spec = MARKET_SESSION_SPECS["us"]
    tz = ZoneInfo(spec["timezone"])
    now = datetime.fromtimestamp(now_ms / 1000.0, tz=tz)
    weekday = now.weekday()  # Mon=0 ... Sun=6
    minutes = now.hour * 60 + now.minute
    session = SESSION_CLOSED
    if weekday == 6:  # Sunday: 21:00 起开盘
        if minutes >= 21 * 60:
            session = SESSION_OVERNIGHT
    elif weekday == 4:  # Friday: 20:00 收盘
        if minutes < 4 * 60:
            session = SESSION_OVERNIGHT
        elif minutes < 9 * 60 + 30:
            session = SESSION_PRE
        elif minutes < 16 * 60:
            session = SESSION_REGULAR
        elif minutes < 20 * 60:
            session = SESSION_POST
    elif weekday < 4:  # Mon-Thu
        if minutes < 4 * 60:
            session = SESSION_OVERNIGHT
        elif minutes < 9 * 60 + 30:
            session = SESSION_PRE
        elif minutes < 16 * 60:
            session = SESSION_REGULAR
        elif minutes < 20 * 60:
            session = SESSION_POST
        elif minutes < 21 * 60:
            session = SESSION_CLOSED
        else:
            session = SESSION_OVERNIGHT

    # 下一个边界：遍历未来 9 天，找最近的规则起点/终点。
    candidates: list[datetime] = []
    today = now.date()
    for offset in range(0, 10):
        day = today + timedelta(days=offset)
        wd = day.weekday()
        if wd == 6:
            candidates.append(_at(day, "21:00", tz))
        elif wd < 4:
            candidates.extend([
                _at(day, "04:00", tz), _at(day, "09:30", tz),
                _at(day, "16:00", tz), _at(day, "20:00", tz),
                _at(day, "21:00", tz),
            ])
        elif wd == 4:
            candidates.extend([
                _at(day, "04:00", tz), _at(day, "09:30", tz),
                _at(day, "16:00", tz), _at(day, "20:00", tz),
            ])
    next_ts = min(
        (int(c.timestamp() * 1000) for c in candidates if c.timestamp() * 1000 > now_ms),
        default=None,
    )
    row = _base_row("us", spec)
    row.update(
        session=session,
        quality=QUALITY_DERIVED,
        next_change_ts=next_ts,
        coverage_start=US_23H_START_MS,
        detail=DETAIL_US_23H,
    )
    return row


def session_for(market: str, now_ms: int) -> dict[str, Any]:
    """返回一个市场的时段判定。

    Args:
        market: `crypto` / `us` / `cn` / `hk`；未知值返回 `unknown` 行。
        now_ms: 判定时刻，epoch 毫秒。

    Returns:
        dict，字段与 `docs/UX_P0_IMPLEMENTATION.md` §3.1 一致。
    """
    spec = MARKET_SESSION_SPECS.get(market)
    if spec is None:
        return _unknown_row(market, "未知市场，无时段规则")

    # 加密：24x7 恒真，没有边界。coverage_start 保持 None——它的判定依据是行情源
    # 自身（source="binance"），不是规则表，填规则表起点会暗示「按规则推算」。
    if spec.get("mode") == "24x7":
        row = _base_row(market, spec)
        row.update(
            session=SESSION_247,
            quality=QUALITY_DERIVED,
            next_change_ts=None,
            detail=DETAIL_24X7,
        )
        return row

    if market == "us" and now_ms >= US_23H_START_MS:
        try:
            return _us_23h_session(now_ms)
        except Exception as exc:  # noqa: BLE001 - 单个市场失败不能拖垮全部时段
            return _unknown_row("us", f"时区不可用：{type(exc).__name__}")

    rules = MARKET_SESSION_RULES.get(market) or []
    if not rules:
        return _unknown_row(market, "缺少时段规则表")

    try:
        tz = ZoneInfo(spec["timezone"])
        now = datetime.fromtimestamp(now_ms / 1000.0, tz=tz)
        today = now.date()

        # 1) 当前时段：只看今天，落在哪条区间里；都不在 → closed（含午休、周末）。
        session = SESSION_CLOSED
        if today.weekday() not in WEEKEND:
            for rule in rules:
                if _at(today, rule["start"], tz) <= now < _at(today, rule["end"], tz):
                    session = rule["session"]
                    break

        # 2) 下一个边界：当前区间的结束，或之后第一条区间的开始。
        boundary: Optional[datetime] = None
        for offset in range(_MAX_LOOKAHEAD_DAYS + 1):
            day = today + timedelta(days=offset)
            if day.weekday() in WEEKEND:
                continue
            for rule in rules:
                start = _at(day, rule["start"], tz)
                end = _at(day, rule["end"], tz)
                if start <= now < end:
                    boundary = end
                    break
                if start > now:
                    boundary = start
                    break
            if boundary is not None:
                break
    except Exception as exc:  # noqa: BLE001 - 时区数据缺失 / 非法时间都降级为 unknown
        return _unknown_row(market, f"时区不可用：{type(exc).__name__}")

    next_ts = int(round(boundary.timestamp() * 1000)) if boundary is not None else None
    if market == "us" and now_ms < US_23H_START_MS:
        # 旧规则算出的下一个开盘可能落在 23/5 生效之后（例如周末→周一 04:00）；
        # 真正的下一个变化是 2026-12-06 21:00 ET 的规则切换，不能被旧规则晚报。
        if next_ts is None or next_ts > US_23H_START_MS:
            next_ts = US_23H_START_MS
    row = _base_row(market, spec)
    row.update(
        session=session,
        quality=QUALITY_DERIVED,
        coverage_start=MARKET_SESSION_RULES_COVERAGE_START_MS,
        next_change_ts=next_ts,
        detail=DETAIL_NO_HOLIDAYS,
    )
    return row


def all_sessions(now_ms: int) -> list[dict[str, Any]]:
    """返回 `MARKET_SESSION_SPECS` 中每个市场的时段（顺序即配置顺序）。"""
    return [session_for(market, now_ms) for market in MARKET_SESSION_SPECS]
