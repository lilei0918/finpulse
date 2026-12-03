"""K 线本地持久化（SQLite）。

设计要点：
- 复用项目已有的 `paths.cache_dir()`，不引入新依赖与新服务。
- bars 采用幂等 upsert；**已收盘的根不能被更旧的数据覆盖**，未收盘的根持续更新。
- 分片状态（loaded/missing/rest_filled）持久化，进程重启后无需重新下载全部归档。
- 缺口修复任务持久化，支持去重、合并、优先级、指数退避与解禁唤醒。
- 所有写操作走批量事务；热路径只在 `maintain()` 周期与关停时 flush，避免高频同步写。
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Iterable, Optional

from .paths import cache_dir

log = logging.getLogger(__name__)

DB_FILE = "kline.db"

# 来源权重：归档与 REST 的已收盘根优先级高于实时流。
SOURCE_RANK = {"archive": 30, "rest": 20, "ws": 10, "local": 0}

SCHEMA = """
CREATE TABLE IF NOT EXISTS bars (
    symbol TEXT NOT NULL,
    interval TEXT NOT NULL,
    ts INTEGER NOT NULL,
    o REAL, h REAL, l REAL, c REAL, v REAL,
    quote_volume REAL,
    taker_buy_base REAL,
    taker_buy_quote REAL,
    trades INTEGER,
    source TEXT NOT NULL,
    rank INTEGER NOT NULL DEFAULT 0,
    closed INTEGER NOT NULL DEFAULT 1,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (symbol, interval, ts)
);
CREATE INDEX IF NOT EXISTS idx_bars_lookup ON bars(symbol, interval, ts);

CREATE TABLE IF NOT EXISTS shards (
    symbol TEXT NOT NULL,
    interval TEXT NOT NULL,
    source_interval TEXT NOT NULL,
    frequency TEXT NOT NULL,
    stamp TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_ts REAL NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (symbol, interval, source_interval, frequency, stamp)
);

CREATE TABLE IF NOT EXISTS repair_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    interval TEXT NOT NULL,
    start_ts INTEGER NOT NULL,
    end_ts INTEGER NOT NULL,
    reason TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    next_ts REAL NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_repair_pending
    ON repair_tasks(status, priority DESC, next_ts);
CREATE UNIQUE INDEX IF NOT EXISTS idx_repair_dedup
    ON repair_tasks(symbol, interval, start_ts, end_ts, reason);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# upsert 守卫：
#   未收盘根：任何来源都可更新（含 WS 持续推送）。
#   已收盘根：仅当新数据也是已收盘，且来源权重更高（或同权重但更新时间更新）才覆盖。
BARS_UPSERT = """
INSERT INTO bars
    (symbol, interval, ts, o, h, l, c, v, quote_volume,
     taker_buy_base, taker_buy_quote, trades, source, rank, closed, updated_at)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(symbol, interval, ts) DO UPDATE SET
    o=excluded.o, h=excluded.h, l=excluded.l, c=excluded.c, v=excluded.v,
    quote_volume=excluded.quote_volume,
    taker_buy_base=excluded.taker_buy_base,
    taker_buy_quote=excluded.taker_buy_quote,
    trades=excluded.trades,
    source=excluded.source, rank=excluded.rank, closed=excluded.closed,
    updated_at=excluded.updated_at
WHERE bars.closed = 0
   OR (excluded.closed = 1 AND (
        excluded.rank > bars.rank
        OR (excluded.rank = bars.rank AND excluded.updated_at > bars.updated_at)
   ))
"""


def _now_ms() -> int:
    return int(time.time() * 1000)


class KlineStore:
    """线程安全的 K 线 SQLite 存储。

    写方法本身是同步的；调用方在事件循环中通过 `asyncio.to_thread` 调用，
    或使用 `stage_bars()` + `flush()` 批量提交。
    """

    def __init__(self, path: Optional[Path] = None, *, stage_limit: int = 5000,
                 max_repair_tasks: int = 2000) -> None:
        self.path = Path(path) if path is not None else (cache_dir() / DB_FILE)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()
        self.stage_limit = stage_limit
        self.max_repair_tasks = max_repair_tasks
        # 待提交的 bar 行：key = (symbol, interval, ts)，后写覆盖先写。
        self._staged: dict[tuple[str, str, int], tuple] = {}

    # ---------------------------------------------------------------- bars

    @property
    def staged_count(self) -> int:
        with self._lock:
            return len(self._staged)

    def stage_bars(self, symbol: str, interval: str, rows: Iterable[list], *,
                   source: str = "archive", closed: Optional[bool] = True,
                   updated_at: Optional[int] = None) -> int:
        """把行暂存到写缓冲区。行格式为币安 12 列数组（至少 6 列）。

        `closed=None` 时按 K 线周期自动判断：当前周期尚未走完的根写 0，
        避免 REST 返回的末根未收盘 K 线被误标为已收盘而拒绝后续 WS 更新。
        缺失的可选列写 None，不写 0，遵守数据真实性约束。
        """
        from .kline_integrity import expected_next

        rank = SOURCE_RANK.get(source, 0)
        stamp = updated_at if updated_at is not None else _now_ms()
        now = _now_ms()
        count = 0
        with self._lock:
            for row in rows:
                if not row or row[0] is None:
                    continue
                ts = int(row[0])
                if closed is None:
                    is_closed = expected_next(ts, interval) <= now
                else:
                    is_closed = bool(closed)

                def col(idx: int):
                    if idx >= len(row) or row[idx] in (None, ""):
                        return None
                    try:
                        return float(row[idx])
                    except (TypeError, ValueError):
                        return None

                values = (
                    symbol, interval, ts,
                    col(1), col(2), col(3), col(4), col(5),
                    col(7), col(9), col(10),
                    int(row[8]) if len(row) > 8 and row[8] not in (None, "") else None,
                    source, rank, 1 if is_closed else 0, stamp,
                )
                self._staged[(symbol, interval, ts)] = values
                count += 1
        return count

    def flush(self) -> int:
        """把暂存行一次性写入 SQLite，返回实际写入行数（含被守卫跳过的）。"""
        if not self._staged:
            return 0
        with self._lock:
            batch = list(self._staged.values())
            self._staged.clear()
            try:
                self._conn.executemany(BARS_UPSERT, batch)
                self._conn.commit()
            except Exception:
                # 写失败时把行放回缓冲区，交给下一轮重试，不静默丢数据。
                for row in batch:
                    self._staged[(row[0], row[1], row[2])] = row
                raise
        return len(batch)

    def load_bars(self, symbol: str, interval: str,
                  start_ts: Optional[int] = None,
                  end_ts: Optional[int] = None) -> dict[int, list]:
        """按 ts 读取历史。返回 `{ts: 12 列数组}`，供 FeedCache 直接挂载。"""
        sql = ("SELECT ts, o, h, l, c, v, quote_volume, taker_buy_base, "
               "taker_buy_quote, trades FROM bars "
               "WHERE symbol=? AND interval=?")
        params: list = [symbol, interval]
        if start_ts is not None:
            sql += " AND ts>=?"
            params.append(start_ts)
        if end_ts is not None:
            sql += " AND ts<=?"
            params.append(end_ts)
        sql += " ORDER BY ts"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        # 列顺序对齐币安 12 列：0=ts,1..5=OHLCV,6=收盘时间(本地无),7=成交额,
        # 8=笔数,9/10=主动买卖。第 6 列由调用方按需用 ts+step 补齐。
        # 注意 SELECT 里的顺序是 quote_volume, taker_buy_base, taker_buy_quote, trades，
        # 与 12 列布局不同，这里按 12 列语义重新排（trades 在 8，taker_buy_base 在 9）。
        return {
            int(r[0]): [int(r[0]), r[1], r[2], r[3], r[4], r[5], None,
                        r[6], r[9], r[7], r[8], None]
            for r in rows
        }

    def load_bars_with_meta(
        self, symbol: str, interval: str,
        start_ts: Optional[int] = None, end_ts: Optional[int] = None,
    ) -> tuple[dict[int, list], dict[int, tuple[str, bool, int]]]:
        """读取历史并返回合并元数据：(源, 是否收盘, rank)。

        只在启动/健康路径读取全量历史时使用；普通图表仍走 load_recent。
        """
        sql = ("SELECT ts, o, h, l, c, v, quote_volume, taker_buy_base, "
               "taker_buy_quote, trades, source, rank, closed FROM bars "
               "WHERE symbol=? AND interval=?")
        params: list = [symbol, interval]
        if start_ts is not None:
            sql += " AND ts>=?"
            params.append(start_ts)
        if end_ts is not None:
            sql += " AND ts<=?"
            params.append(end_ts)
        sql += " ORDER BY ts"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        bars: dict[int, list] = {}
        meta: dict[int, tuple[str, bool, int]] = {}
        for r in rows:
            ts = int(r[0])
            bars[ts] = [ts, r[1], r[2], r[3], r[4], r[5], None,
                        r[6], r[9], r[7], r[8], None]
            meta[ts] = (str(r[10] or "local"), bool(r[12]), int(r[11] or 0))
        return bars, meta

    def load_recent(self, symbol: str, interval: str, limit: int) -> dict[int, list]:
        """读取最近 limit 根（按 ts 升序返回）。

        用于「历史优先从本地读取」：只取尾部窗口，不把整段历史搬进内存。
        """
        limit = max(1, int(limit))
        sql = ("SELECT ts, o, h, l, c, v, quote_volume, taker_buy_base, "
               "taker_buy_quote, trades FROM bars "
               "WHERE symbol=? AND interval=? ORDER BY ts DESC LIMIT ?")
        with self._lock:
            rows = self._conn.execute(sql, (symbol, interval, limit)).fetchall()
        return {
            int(r[0]): [int(r[0]), r[1], r[2], r[3], r[4], r[5], None,
                        r[6], r[9], r[7], r[8], None]
            for r in reversed(rows)
        }

    def bar_stats(self, symbol: str, interval: str) -> dict:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*), MIN(ts), MAX(ts), SUM(closed=0) FROM bars "
                "WHERE symbol=? AND interval=?", (symbol, interval)
            ).fetchone()
        return {
            "bars": int(row[0] or 0),
            "coverage_start": int(row[1]) if row[1] is not None else None,
            "coverage_end": int(row[2]) if row[2] is not None else None,
            "open_bars": int(row[3] or 0),
        }

    def missing_in_range(self, symbol: str, interval: str,
                         start_ts: int, end_ts: int) -> int:
        """复核一个已修复区间：按周期边界统计仍缺失的根数。"""
        from .kline_integrity import expected_next

        rows = self.load_bars(symbol, interval, start_ts, end_ts)
        missing = 0
        cursor = int(start_ts)
        end = int(end_ts)
        while cursor <= end:
            if cursor not in rows:
                missing += 1
            nxt = expected_next(cursor, interval)
            if nxt <= cursor:
                break
            cursor = nxt
        return missing

    # ---------------------------------------------------------------- shards

    def save_shards(self, symbol: str, interval: str, *,
                    loaded: Iterable[tuple[str, str, str]] = (),
                    missing: dict[tuple[str, str, str], tuple[int, float]] | None = None,
                    rest_filled: dict[tuple[str, str, str], float] | None = None) -> None:
        """持久化分片状态。next_ts 存 epoch 秒，跨重启保持退避。"""
        stamp = _now_ms()
        rows: list[tuple] = []
        for src, freq, part in loaded:
            rows.append((symbol, interval, src, freq, part, "loaded", 0, 0.0, stamp))
        for (src, freq, part), (attempts, next_ts) in (missing or {}).items():
            rows.append((symbol, interval, src, freq, part, "missing", attempts, next_ts, stamp))
        for (src, freq, part), next_ts in (rest_filled or {}).items():
            rows.append((symbol, interval, src, freq, part, "rest_filled", 0, next_ts, stamp))
        if not rows:
            return
        with self._lock:
            self._conn.executemany(
                "INSERT INTO shards (symbol, interval, source_interval, frequency, stamp, "
                "status, attempts, next_ts, updated_at) VALUES (?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(symbol,interval,source_interval,frequency,stamp) DO UPDATE SET "
                "status=excluded.status, attempts=excluded.attempts, "
                "next_ts=excluded.next_ts, updated_at=excluded.updated_at",
                rows,
            )
            # 清理已不在窗口内的陈旧分片由 prune_cache 负责，这里只清除超旧记录。
            self._conn.execute(
                "DELETE FROM shards WHERE symbol=? AND interval=? AND updated_at<?",
                (symbol, interval, stamp - 7 * 86_400_000),
            )
            self._conn.commit()

    def load_shards(self, symbol: str, interval: str) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT source_interval, frequency, stamp, status, attempts, next_ts "
                "FROM shards WHERE symbol=? AND interval=?", (symbol, interval)
            ).fetchall()
        out: dict = {"loaded": set(), "missing": {}, "rest_filled": {}}
        for src, freq, part, status, attempts, next_ts in rows:
            key = (src, freq, part)
            if status == "loaded":
                out["loaded"].add(key)
            elif status == "missing":
                out["missing"][key] = (int(attempts), float(next_ts))
            elif status == "rest_filled":
                out["rest_filled"][key] = float(next_ts)
        return out

    # ---------------------------------------------------------------- repairs

    def enqueue_repair(self, symbol: str, interval: str, start_ts: int, end_ts: int,
                       reason: str, *, priority: int = 0, detail: str = "") -> bool:
        """入队一个缺口任务。重复窗口/重叠窗口会被合并，返回是否新增。"""
        if end_ts <= start_ts:
            return False
        now = _now_ms()
        with self._lock:
            # 只合并尚未执行的 pending；正在执行的任务是 immutable snapshot，
            # 新缺口只能生成后续 pending，避免 worker 执行到被改写的区间。
            pending = self._conn.execute(
                "SELECT id FROM repair_tasks "
                "WHERE symbol=? AND interval=? AND status='pending' "
                "AND start_ts<=? AND end_ts>=? ORDER BY priority DESC LIMIT 1",
                (symbol, interval, end_ts, start_ts),
            ).fetchone()
            if pending is not None:
                self._conn.execute(
                    "UPDATE repair_tasks SET start_ts=MIN(start_ts,?), end_ts=MAX(end_ts,?), "
                    "priority=MAX(priority,?), attempts=0, next_ts=0, updated_at=?, detail=? "
                    "WHERE id=?",
                    (start_ts, end_ts, priority, now, detail, pending[0]),
                )
                self._conn.commit()
                return False
            running = self._conn.execute(
                "SELECT 1 FROM repair_tasks WHERE symbol=? AND interval=? "
                "AND status='running' AND start_ts<=? AND end_ts>=? LIMIT 1",
                (symbol, interval, end_ts, start_ts),
            ).fetchone()
            if running is not None:
                # 同一个完整窗口已经在执行：无需重复排队。
                same = self._conn.execute(
                    "SELECT 1 FROM repair_tasks WHERE symbol=? AND interval=? "
                    "AND status='running' AND start_ts=? AND end_ts=? LIMIT 1",
                    (symbol, interval, start_ts, end_ts),
                ).fetchone()
                if same is not None:
                    return False
            # 已有 done 的同窗口任务：复活为 pending，否则唯一索引会阻止重新入队。
            done = self._conn.execute(
                "SELECT id FROM repair_tasks WHERE symbol=? AND interval=? "
                "AND start_ts=? AND end_ts=? AND reason=? AND status='done' LIMIT 1",
                (symbol, interval, start_ts, end_ts, reason),
            ).fetchone()
            if done is not None:
                self._conn.execute(
                    "UPDATE repair_tasks SET status='pending', attempts=0, next_ts=0, "
                    "priority=?, updated_at=?, detail=? WHERE id=?",
                    (priority, now, detail, done[0]),
                )
                self._conn.commit()
                return True
            total = self._conn.execute(
                "SELECT COUNT(*) FROM repair_tasks WHERE status IN ('pending','running')"
            ).fetchone()[0]
            if total >= self.max_repair_tasks:
                # 背压：低优先级新任务直接拒绝，调用方会保留本地缺口并稍后重试。
                return False
            self._conn.execute(
                "INSERT INTO repair_tasks (symbol, interval, start_ts, end_ts, reason, "
                "priority, status, attempts, next_ts, created_at, updated_at, detail) "
                "VALUES (?,?,?,?,?,?,'pending',0,0,?,?,?)",
                (symbol, interval, start_ts, end_ts, reason, priority, now, now, detail),
            )
            self._conn.commit()
            return True

    def next_repair(self, now: Optional[float] = None) -> Optional[dict]:
        now = time.time() if now is None else now
        with self._lock:
            row = self._conn.execute(
                "SELECT id, symbol, interval, start_ts, end_ts, reason, priority, attempts "
                "FROM repair_tasks WHERE status='pending' AND next_ts<=? "
                "ORDER BY priority DESC, next_ts ASC, id ASC LIMIT 1", (now,)
            ).fetchone()
            if row is None:
                return None
            self._conn.execute(
                "UPDATE repair_tasks SET status='running', updated_at=? WHERE id=?",
                (_now_ms(), row[0]),
            )
            self._conn.commit()
        return {
            "id": int(row[0]), "symbol": row[1], "interval": row[2],
            "start_ts": int(row[3]), "end_ts": int(row[4]),
            "reason": row[5], "priority": int(row[6]), "attempts": int(row[7]),
        }

    def finish_repair(self, task_id: int, *, ok: bool,
                      next_ts: float = 0.0, detail: str = "") -> None:
        status = "done" if ok else "pending"
        with self._lock:
            self._conn.execute(
                "UPDATE repair_tasks SET status=?, attempts=attempts+1, next_ts=?, "
                "updated_at=?, detail=? WHERE id=?",
                (status, next_ts, _now_ms(), detail, task_id),
            )
            # 已完成任务保留 1 天用于健康面板统计，之后清理。
            self._conn.execute(
                "DELETE FROM repair_tasks WHERE status='done' AND updated_at<?",
                (_now_ms() - 86_400_000,),
            )
            self._conn.commit()

    def repair_stats(self) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) FROM repair_tasks GROUP BY status"
            ).fetchall()
            by_status = {r[0]: int(r[1]) for r in rows}
        return {
            "pending": by_status.get("pending", 0),
            "running": by_status.get("running", 0),
            "done": by_status.get("done", 0),
        }

    def pending_repairs(self, symbol: str | None = None, limit: int = 20) -> list[dict]:
        sql = ("SELECT symbol, interval, start_ts, end_ts, reason, status, attempts "
               "FROM repair_tasks WHERE status IN ('pending','running')")
        params: list = []
        if symbol is not None:
            sql += " AND symbol=?"
            params.append(symbol)
        sql += " ORDER BY priority DESC, id ASC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            {"symbol": r[0], "interval": r[1], "start_ts": int(r[2]),
             "end_ts": int(r[3]), "reason": r[4], "status": r[5],
             "attempts": int(r[6])}
            for r in rows
        ]

    def reset_stale_running(self) -> int:
        """进程重启时把遗留的 running 任务恢复为 pending。"""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE repair_tasks SET status='pending', next_ts=0, updated_at=? "
                "WHERE status='running'", (_now_ms(),)
            )
            self._conn.commit()
            return cur.rowcount

    # ---------------------------------------------------------------- meta

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO meta(key,value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value)
            )
            self._conn.commit()

    def get_meta(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def close(self) -> None:
        with self._lock:
            if self._staged:
                batch = list(self._staged.values())
                self._staged.clear()
                self._conn.executemany(BARS_UPSERT, batch)
            self._conn.commit()
            self._conn.close()
