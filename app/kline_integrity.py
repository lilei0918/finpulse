"""统一 K 线完整性检测（纯函数，无 IO）。

检查项：缺失、重复、乱序、时间戳异常、OHLC 逻辑异常、未收盘状态。
误判防护：
- 只在 [coverage_start, 最后一根已收盘根] 区间内判缺失；上市前的时间不算缺口。
- 周期边界用 period_start 对齐；1d/3d/1w 按 UTC 日/周界，避免交易所时区差异。
- 最后一根未收盘 K 线单列标记，不计入缺失。
- OHLC 只检查明确的逻辑矛盾（high < max(open, close) 等），不对行情真实性做推断。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Optional, Sequence

INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000,
    "6h": 21_600_000, "8h": 28_800_000, "12h": 43_200_000,
    "1d": 86_400_000, "3d": 259_200_000, "1w": 604_800_000,
    "1M": 2_592_000_000, "1y": 31_536_000_000,
}


def period_start(ts: int, interval: str) -> int:
    """把时间戳对齐到周期起点（UTC）。

    与归档模块 `app/sources/futures_klines.py::period_start` 保持同一口径：
    1w 按周一（ISO 周）、1M 按月初、1y 按年初、3d 按 epoch 三日桶，
    其余按固定步长向下取整。两处必须一致，否则完整性检测会把
    归档数据全部误判成"时间戳异常"。
    """
    if interval == "1M":
        d = datetime.fromtimestamp(ts / 1000, timezone.utc).replace(day=1, hour=0, minute=0,
                                                                    second=0, microsecond=0)
        return int(d.timestamp() * 1000)
    if interval == "1y":
        d = datetime.fromtimestamp(ts / 1000, timezone.utc).replace(month=1, day=1,
                                                                    hour=0, minute=0,
                                                                    second=0, microsecond=0)
        return int(d.timestamp() * 1000)
    if interval == "1w":
        d = datetime.fromtimestamp(ts / 1000, timezone.utc)
        d = d - timedelta(days=d.weekday())
        d = d.replace(hour=0, minute=0, second=0, microsecond=0)
        return int(d.timestamp() * 1000)
    step = INTERVAL_MS.get(interval, 60_000)
    return ts // step * step


def expected_next(ts: int, interval: str) -> int:
    """返回 ts 所在周期的下一根开盘时间。"""
    if interval == "1M":
        d = datetime.fromtimestamp(ts / 1000, timezone.utc).replace(day=1, hour=0, minute=0,
                                                                    second=0, microsecond=0)
        year, month = d.year + (d.month == 12), 1 if d.month == 12 else d.month + 1
        return int(d.replace(year=year, month=month).timestamp() * 1000)
    if interval == "1y":
        d = datetime.fromtimestamp(ts / 1000, timezone.utc).replace(month=1, day=1,
                                                                    hour=0, minute=0,
                                                                    second=0, microsecond=0)
        return int(d.replace(year=d.year + 1).timestamp() * 1000)
    if interval == "1w":
        # 周一为周起点：无论传入的是周内哪一天，都落到下一个周一。
        return period_start(ts, interval) + INTERVAL_MS["1w"]
    return ts + INTERVAL_MS.get(interval, 60_000)


@dataclass
class IntegrityReport:
    """完整性检测结果。所有字段可安全序列化后进入健康端点。"""
    symbol: str
    interval: str
    count: int = 0
    sorted_ok: bool = True
    duplicates: list[int] = field(default_factory=list)
    out_of_order: list[int] = field(default_factory=list)
    bad_timestamps: list[int] = field(default_factory=list)
    bad_ohlc: list[int] = field(default_factory=list)
    gaps: list[tuple[int, int]] = field(default_factory=list)
    missing_count: int = 0
    open_bars: list[int] = field(default_factory=list)
    coverage_start: Optional[int] = None
    coverage_end: Optional[int] = None
    last_closed_ts: Optional[int] = None
    detail: str = ""

    @property
    def has_gap(self) -> bool:
        return self.missing_count > 0

    @property
    def complete(self) -> bool:
        # 一根数据都没有不算"完整"——那是没有数据，不是数据没问题。
        return (self.count > 0 and not self.has_gap and not self.duplicates
                and not self.out_of_order and not self.bad_timestamps
                and not self.bad_ohlc)

    @property
    def completeness(self) -> float:
        """完整率：实际根数 / 期望根数，范围 [0, 1]。"""
        expected = self.count + self.missing_count
        if not self.count:
            return 0.0
        return round(self.count / expected, 4) if expected else 1.0

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "interval": self.interval,
            "count": self.count,
            "sorted_ok": self.sorted_ok,
            "duplicates": self.duplicates[:20],
            "duplicate_count": len(self.duplicates),
            "out_of_order": self.out_of_order[:20],
            "out_of_order_count": len(self.out_of_order),
            "bad_timestamps": self.bad_timestamps[:20],
            "bad_timestamp_count": len(self.bad_timestamps),
            "bad_ohlc": self.bad_ohlc[:20],
            "bad_ohlc_count": len(self.bad_ohlc),
            "gaps": [list(g) for g in self.gaps[:50]],
            "missing_count": self.missing_count,
            "open_bars": self.open_bars[:10],
            "coverage_start": self.coverage_start,
            "coverage_end": self.coverage_end,
            "last_closed_ts": self.last_closed_ts,
            "has_gap": self.has_gap,
            "complete": self.complete,
            "completeness": self.completeness,
            "detail": self.detail,
        }


def analyze(symbol: str, interval: str, bars: Sequence[Sequence], *,
            now_ts: Optional[int] = None,
            listing_ts: Optional[int] = None,
            check_trailing: bool = False) -> IntegrityReport:
    """分析一批 K 线（行格式至少含 ts 与 OHLC）。

    Args:
        bars: 任意顺序的行；函数会按 ts 归位后再检测重复与缺口。
        now_ts: 当前毫秒时间戳；用于判定最后一根是否未收盘。
        listing_ts: 标的上市时间（毫秒）；未知时以最早一根为覆盖起点。
    """
    report = IntegrityReport(symbol=symbol, interval=interval)
    if not bars:
        report.detail = "无 K 线"
        return report

    step = INTERVAL_MS.get(interval)
    if step is None:
        report.detail = f"未知周期 {interval}"
        return report

    now = now_ts if now_ts is not None else int(__import__("time").time() * 1000)

    by_ts: dict[int, list] = {}
    raw_ts: list[int] = []
    for row in bars:
        if not row or row[0] is None:
            report.bad_timestamps.append(-1)
            continue
        try:
            ts = int(row[0])
        except (TypeError, ValueError):
            report.bad_timestamps.append(-1)
            continue
        raw_ts.append(ts)
        if ts in by_ts:
            report.duplicates.append(ts)
        by_ts[ts] = list(row)
    report.count = len(by_ts)
    ts_list = sorted(by_ts)

    # 乱序：原始顺序与排序顺序不一致。
    report.sorted_ok = raw_ts == sorted(raw_ts)
    if not report.sorted_ok:
        for i, (a, b) in enumerate(zip(raw_ts, sorted(raw_ts))):
            if a != b:
                report.out_of_order.append(a)
                if len(report.out_of_order) >= 50:
                    break

    report.coverage_start = ts_list[0] if ts_list else None
    report.coverage_end = ts_list[-1] if ts_list else None

    # 时间戳对齐检查。
    for ts in ts_list:
        if ts <= 0 or period_start(ts, interval) != ts:
            report.bad_timestamps.append(ts)

    # OHLC 逻辑检查：仅检查明确矛盾。
    for ts in ts_list:
        row = by_ts[ts]
        try:
            o, h, l, c = (float(row[i]) for i in (1, 2, 3, 4))
        except (IndexError, TypeError, ValueError):
            report.bad_ohlc.append(ts)
            continue
        if (h < max(o, c) or l > min(o, c) or h < l or
                min(o, h, l, c) < 0):
            report.bad_ohlc.append(ts)

    # 未收盘根：最后一根周期尚未走完。
    last = ts_list[-1]
    if expected_next(last, interval) > now:
        report.open_bars = [last]
        report.last_closed_ts = ts_list[-2] if len(ts_list) > 1 else None
    else:
        report.last_closed_ts = last

    # 缺口检测：只在覆盖区间内检查；上市前不算缺口。
    #
    # 注意：末根未收盘不影响缺口判断——缺口指的是"两根已存在 K 线之间"
    # 少了若干根已收盘 K 线，那段区间无论末根是否收盘都是真缺口。
    # 末根自身未收盘由 open_bars / last_closed_ts 单独表达。
    scan_from = max(ts_list[0], listing_ts or 0)
    for a, b in zip(ts_list, ts_list[1:]):
        if b <= scan_from:
            continue
        # 起点取「上一根之后」与「覆盖起点」的较大者：上市时间落在缺口中间时，
        # 只统计上市之后的部分。
        cursor = max(expected_next(a, interval), scan_from)
        while cursor < b:
            report.gaps.append((cursor, min(b, expected_next(cursor, interval))))
            cursor = expected_next(cursor, interval)

    # 尾部缺口：最后已收盘根之后、当前周期之前如果还有完整周期，也是真缺口。
    # 若数据本身包含未来/未收盘根，则 current_start 不会大于 last_closed，不误报。
    current_start = period_start(now, interval)
    if check_trailing and report.last_closed_ts is not None:
        cursor = expected_next(report.last_closed_ts, interval)
        if cursor < current_start:
            report.gaps.append((cursor, current_start))

    # 合并相邻缺口区间，减少任务队列噪音。
    merged: list[tuple[int, int]] = []
    for start, end in report.gaps:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    report.gaps = merged
    # 缺失根数 = 合并区间覆盖的周期数（区间右端是"下一根"的开盘点，不计入）。
    # 1M/1y 的周期长度随日历变化，不能用固定 step 做除法。
    if merged:
        if interval in ("1M", "1y"):
            total = 0
            for start, end in merged:
                cursor = start
                while cursor < end:
                    nxt = expected_next(cursor, interval)
                    if nxt <= cursor:
                        break
                    total += 1
                    cursor = nxt
            report.missing_count = total
        else:
            report.missing_count = sum(max(0, (end - start) // step) for start, end in merged)
    else:
        report.missing_count = 0

    notes = []
    if report.has_gap:
        notes.append(f"缺失 {report.missing_count} 根")
    if report.duplicates:
        notes.append(f"重复 {len(report.duplicates)} 根")
    if report.out_of_order:
        notes.append(f"乱序 {len(report.out_of_order)} 根")
    if report.bad_timestamps:
        notes.append(f"时间戳异常 {len(report.bad_timestamps)} 根")
    if report.bad_ohlc:
        notes.append(f"OHLC 异常 {len(report.bad_ohlc)} 根")
    if report.open_bars:
        notes.append("末根未收盘")
    report.detail = "；".join(notes) if notes else "完整"
    return report

def window_slots(interval: str, newest_ts: int, limit: int) -> list[int]:
    """从 `newest_ts` 起向前取 `limit` 个**真实周期起点**（升序）。

    不能用 `ts - n*step` 推算：1M/1y 的长度不固定（28/29/30/31 天、闰年），
    固定步长会在月末和跨年时错位，进而把完整序列判成缺口。
    """
    if limit <= 0:
        return []
    slots: list[int] = []
    cursor = period_start(int(newest_ts), interval)
    for _ in range(int(limit)):
        slots.append(cursor)
        cursor = period_start(cursor - 1, interval)
    slots.reverse()
    return slots


def missing_ranges(slots: list[int], missing) -> list[tuple[int, int]]:
    """在**槽位序列**上把缺失切成连续区间（头尾都含）。

    不能用 `上一根 + 1` 或固定步长判断连续：1M/1y 的相邻两根本来就差
    28~31 天或 365/366 天。只有在 slots 里位置相邻才算连续。
    """
    miss = {int(t) for t in missing}
    out: list[tuple[int, int]] = []
    start: int | None = None
    prev: int | None = None
    for ts in slots:
        if ts in miss:
            if start is None:
                start = ts
            prev = ts
        elif start is not None:
            out.append((start, int(prev)))
            start = prev = None
    if start is not None:
        out.append((start, int(prev)))
    return out
