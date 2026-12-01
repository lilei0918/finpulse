"""指标实例缓存（LRU + 引用计数）。

同一身份（交易所/市场/标的/周期/数据源/会话）的相同指标与参数共享实例；
视觉配置不进入这里。关闭一张图不得释放其他图仍在使用的实例。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from .base import Indicator


@dataclass
class _Entry:
    indicator: Indicator
    refs: int = 0
    used_at: float = field(default_factory=time.time)


class IndicatorPool:
    def __init__(self, max_entries: int = 512) -> None:
        self.max_entries = max_entries
        self._entries: dict[tuple, _Entry] = {}
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    def __len__(self) -> int:
        return len(self._entries)

    def acquire(self, key: tuple, factory) -> Indicator:
        entry = self._entries.get(key)
        if entry is None:
            self.misses += 1
            entry = _Entry(indicator=factory())
            self._entries[key] = entry
        else:
            self.hits += 1
        entry.refs += 1
        entry.used_at = time.time()
        self._evict()
        return entry.indicator

    def release(self, key: tuple) -> None:
        entry = self._entries.get(key)
        if entry is None:
            return
        entry.refs = max(0, entry.refs - 1)
        entry.used_at = time.time()

    def get(self, key: tuple) -> Optional[Indicator]:
        entry = self._entries.get(key)
        if entry is None:
            return None
        entry.used_at = time.time()
        return entry.indicator

    def _evict(self) -> None:
        # 只淘汰没有引用的条目，按最久未使用排序
        while len(self._entries) > self.max_entries:
            idle = [(k, v) for k, v in self._entries.items() if v.refs <= 0]
            if not idle:
                break
            idle.sort(key=lambda kv: kv[1].used_at)
            key = idle[0][0]
            self._entries.pop(key, None)
            self.evictions += 1

    def clear(self) -> None:
        self._entries.clear()

    def stats(self) -> dict:
        total = self.hits + self.misses
        return {
            "entries": len(self._entries),
            "max_entries": self.max_entries,
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 4) if total else 0.0,
            "evictions": self.evictions,
        }
