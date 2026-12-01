"""有界 K 线缓存。

原实现是一个普通 dict：每个 `(symbol, interval, limit, spot)` 组合永久驻留，
一条 5000 根的 K 线约 1 MB、20000 根约 4 MB，切几个标的换几档周期就能堆到几百 MB。
这里同时限制条目数和总根数，写入时按 LRU 淘汰，并在读取时清掉超过 TTL 的陈旧条目。
"""
from __future__ import annotations

from collections import OrderedDict

# 条目数上限：约等于同时打开的图表数量 × 周期档数。
MAX_ENTRIES = 64
# 总根数上限：约 30 MB 量级，远高于日常使用，但能挡住无限增长。
MAX_BARS = 150_000


class KlineCache:
    def __init__(self, max_entries: int = MAX_ENTRIES, max_bars: int = MAX_BARS):
        self._data: OrderedDict[tuple, tuple] = OrderedDict()
        self.max_entries = max_entries
        self.max_bars = max_bars
        self._bars = 0
        self.hits = 0
        self.misses = 0

    def __len__(self) -> int:
        return len(self._data)

    @property
    def bars(self) -> int:
        return self._bars

    @property
    def hit_rate(self) -> float:
        total = self.hits + self.misses
        return self.hits / total if total else 0.0

    def get(self, key: tuple):
        entry = self._data.get(key)
        if entry is not None:
            self._data.move_to_end(key)
            self.hits += 1
        else:
            self.misses += 1
        return entry

    def put(self, key: tuple, entry: tuple) -> None:
        """entry = (timestamp, bars, source)。"""
        old = self._data.pop(key, None)
        if old is not None:
            self._bars -= len(old[1])
        self._data[key] = entry
        self._bars += len(entry[1])
        self._evict()

    def drop_stale(self, now: float, ttl: float) -> int:
        """丢弃超过 TTL 的条目；这些条目即使命中也会被判为 stale。"""
        dead = [k for k, v in self._data.items() if now - v[0] >= ttl]
        for key in dead:
            self._bars -= len(self._data.pop(key)[1])
        return len(dead)

    def clear(self) -> None:
        self._data.clear()
        self._bars = 0

    def stats(self) -> dict:
        return {
            "entries": len(self._data),
            "bars": self._bars,
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hit_rate, 4),
        }

    def _evict(self) -> None:
        while self._data and (len(self._data) > self.max_entries or self._bars > self.max_bars):
            _, old = self._data.popitem(last=False)
            self._bars -= len(old[1])
