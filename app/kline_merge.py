"""统一 K 线合并规则（ZIP / REST / WS 三源共用，纯逻辑）。

规则：
1. 幂等：相同 ts 相同 OHLCV 的重复数据不产生变更。
2. 去重：同 ts 保留优先级更高的来源；归档 > REST > WS。
3. 已收盘根不被更旧的实时数据覆盖；未收盘根持续由 WS 更新。
4. 迟到数据按 ts 归位，不追加到末尾。
5. 缺失列写 None，绝不写 0。
"""
from __future__ import annotations

from typing import Iterable, Optional

# 与 kline_db.SOURCE_RANK 保持一致（此处独立定义避免纯逻辑模块依赖 DB）。
SOURCE_RANK = {"archive": 30, "rest": 20, "ws": 10, "local": 0}
OHLCV = (1, 2, 3, 4, 5)


def _values(row: list) -> tuple:
    out = []
    for i in range(12):
        if i >= len(row) or row[i] in (None, ""):
            out.append(None)
        else:
            try:
                out.append(float(row[i]))
            except (TypeError, ValueError):
                out.append(None)
    return tuple(out)


def _same_ohlcv(a: tuple, b: tuple) -> bool:
    return all(a[i] == b[i] for i in OHLCV if i < len(a) and i < len(b))


class MergeBuffer:
    """按 ts 合并多来源 K 线。"""

    def __init__(self) -> None:
        self.rows: dict[int, tuple] = {}      # ts -> 12 列值
        self.sources: dict[int, str] = {}
        self.ranks: dict[int, int] = {}
        self.closed: dict[int, bool] = {}
        self.updated_at: dict[int, int] = {}
        self.idempotent_hits = 0
        self.rejected_stale = 0
        self.updated = 0

    def merge(self, rows: Iterable[list], *, source: str, closed: bool,
              now_ms: Optional[int] = None) -> int:
        """合并一批行，返回实际发生变更的根数。"""
        import time
        stamp = now_ms or int(time.time() * 1000)
        rank = SOURCE_RANK.get(source, 0)
        changed = 0
        for raw in rows:
            if not raw or raw[0] is None:
                continue
            try:
                ts = int(raw[0])
            except (TypeError, ValueError):
                continue
            incoming = _values(raw)
            current = self.rows.get(ts)
            if current is not None:
                # 已收盘根不接受来自实时流的覆盖。
                if self.closed.get(ts) and source == "ws":
                    self.rejected_stale += 1
                    continue
                if _same_ohlcv(current, incoming) and self.sources.get(ts) == source:
                    self.idempotent_hits += 1
                    continue
                # 未收盘的当前根允许实时流覆盖 REST/归档的临时值；
                # 已收盘根才严格按来源优先级保护。
                if self.closed.get(ts, False) and rank < self.ranks.get(ts, 0):
                    self.rejected_stale += 1
                    continue
            self.rows[ts] = incoming
            self.sources[ts] = source
            self.ranks[ts] = rank
            # closed 必须单调：一根已经收盘的 K 线，不能被后来一条 closed=0 的
            # REST/实时行"重新打开"。否则指标会把它当临时值反复重算，完整性
            # 检测也会把已收盘根误报成 open_bars。
            self.closed[ts] = bool(self.closed.get(ts)) or bool(closed)
            self.updated_at[ts] = stamp
            changed += 1
        self.updated += changed
        return changed

    def close(self, ts: int) -> bool:
        """把一根未收盘 K 线标记为已收盘（不能反向打开）。"""
        if ts not in self.rows or self.closed.get(ts):
            return False
        self.closed[ts] = True
        return True

    def snapshot(self) -> list[list]:
        """输出币安 12 列数组，按 ts 升序。"""
        out = []
        for ts in sorted(self.rows):
            values = list(self.rows[ts])
            out.append([ts, *values[1:]])
        return out

    def stats(self) -> dict:
        return {
            "bars": len(self.rows),
            "updates": self.updated,
            "idempotent_hits": self.idempotent_hits,
            "rejected_stale": self.rejected_stale,
        }
