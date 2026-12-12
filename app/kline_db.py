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
import shutil
import sqlite3
import threading
import time
from pathlib import Path
from typing import Iterable, Optional

from .paths import cache_dir

log = logging.getLogger(__name__)

DB_FILE = "kline.db"

# 来源权重：归档与 REST 的已收盘根优先级高于实时流。
# 来源可信度：归档（官方批量数据）> REST 官方接口 > ccxt 归一化 > WS 快照。
#
# "vision" 必须显式登记：`stage_bars` 用 `SOURCE_RANK.get(source, 0)`，
# 漏登记就是 rank 0 —— upsert 守卫 `excluded.rank > bars.rank` 会让归档补的数据
# 只能插新行、永远盖不掉已有的 ccxt 坏行。线上就踩过：归档补齐"成功"，
# 但桶里的旧值纹丝不动，一致性校验依旧报错。
SOURCE_RANK = {"archive": 30, "vision": 30,
               "ccxt": 20, "freqtrade": 20, "rest": 20,
               "ws": 10, "local": 0}

# 可配置的分周期保留策略（单位：天）。默认不自动执行；
# 必须显式 `apply_retention(confirm=True)` 才会删除，且只删已收盘根。
# 日线及以上周期不参与清理，作为事件历史长期保留。
DEFAULT_RETENTION_DAYS = {
    "1m": 30, "3m": 90, "5m": 180, "15m": 365, "30m": 540,
    "1h": 730, "2h": 730, "4h": 1095, "6h": 1095, "8h": 1095, "12h": 1095,
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS bars (
    symbol TEXT NOT NULL,
    market TEXT NOT NULL DEFAULT 'futures',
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
    -- 交易所事件时间（毫秒）：来自 WS 的 E 或 REST/归档的 close_time。
    -- 没有它只能按"写入时刻"排序，晚到的旧快照会覆盖新快照（DQ-08）。
    event_ts INTEGER,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (symbol, market, interval, ts)
);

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
    market TEXT NOT NULL DEFAULT 'futures',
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
-- market-aware indexes are created after the migration below.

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
    (symbol, market, interval, ts, o, h, l, c, v, quote_volume,
     taker_buy_base, taker_buy_quote, trades, source, rank, closed, event_ts,
     updated_at)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(symbol, market, interval, ts) DO UPDATE SET
    o=excluded.o, h=excluded.h, l=excluded.l, c=excluded.c, v=excluded.v,
    quote_volume=excluded.quote_volume,
    taker_buy_base=excluded.taker_buy_base,
    taker_buy_quote=excluded.taker_buy_quote,
    trades=excluded.trades,
    source=excluded.source, rank=excluded.rank, closed=excluded.closed,
    event_ts=COALESCE(excluded.event_ts, bars.event_ts),
    updated_at=excluded.updated_at
WHERE
    -- 已收盘：只有更高权重（或同权重更新）才允许覆盖；closed 不会退回开放。
    (excluded.closed = 1 AND (
        excluded.rank > bars.rank
        OR (excluded.rank = bars.rank AND excluded.updated_at > bars.updated_at)))
    -- 未收盘：只允许同为空/同未收盘之间互换，且**事件时间不得倒退**。
    -- 旧实现这一分支无条件放行，晚到的旧快照会把新快照盖掉（DQ-08）。
    OR (excluded.closed = 0 AND bars.closed = 0 AND (
        excluded.event_ts IS NULL OR bars.event_ts IS NULL
        OR excluded.event_ts >= bars.event_ts))
"""


def _now_ms() -> int:
    return int(time.time() * 1000)


def _ensure_column(conn, table: str, column: str, ddl: str) -> bool:
    """幂等加列：已存在返回 False。只做 ALTER TABLE ADD COLUMN，不改旧数据。"""
    cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column in cols:
        return False
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    conn.commit()
    return True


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
        self._migrate_market_schema()
        # DQ-08：事件时间列。老库现场加列（幂等），不动既有行。
        self.event_ts_added = _ensure_column(self._conn, "bars", "event_ts", "INTEGER")
        if self.event_ts_added:
            log.info("bars 新增 event_ts 列（历史行保持 NULL，按写入时刻仲裁）")
        self._conn.commit()
        self.stage_limit = stage_limit
        self.max_repair_tasks = max_repair_tasks
        # 待提交的 bar 行：key = (symbol, market, interval, ts)，后写覆盖先写。
        self._staged: dict[tuple[str, str, str, int], tuple] = {}

    def _migrate_market_schema(self) -> None:
        """把旧版 bars/repair_tasks 迁移为带 market 的新主键。

        迁移在事务内完成；旧数据全部标记为 futures，不丢历史。
        """
        with self._lock:
            bars_cols = {row[1] for row in self._conn.execute("PRAGMA table_info(bars)").fetchall()}
            if "market" not in bars_cols:
                self._conn.executescript("""
                DROP INDEX IF EXISTS idx_bars_lookup;
                ALTER TABLE bars RENAME TO bars_legacy;
                CREATE TABLE bars (
                    symbol TEXT NOT NULL,
                    market TEXT NOT NULL DEFAULT 'futures',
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
                    PRIMARY KEY (symbol, market, interval, ts)
                );
                INSERT INTO bars
                    (symbol, market, interval, ts, o, h, l, c, v, quote_volume,
                     taker_buy_base, taker_buy_quote, trades, source, rank, closed, updated_at)
                SELECT symbol, 'futures', interval, ts, o, h, l, c, v, quote_volume,
                       taker_buy_base, taker_buy_quote, trades, source, rank, closed, updated_at
                FROM bars_legacy;
                DROP TABLE bars_legacy;
                CREATE INDEX IF NOT EXISTS idx_bars_lookup ON bars(symbol, market, interval, ts);
                """)
                log.info("KlineStore 已迁移 bars 表：增加 market 维度，旧数据标记 futures")
            task_cols = {row[1] for row in self._conn.execute("PRAGMA table_info(repair_tasks)").fetchall()}
            if "market" not in task_cols:
                self._conn.executescript("""
                DROP INDEX IF EXISTS idx_repair_dedup;
                ALTER TABLE repair_tasks ADD COLUMN market TEXT NOT NULL DEFAULT 'futures';
                CREATE UNIQUE INDEX IF NOT EXISTS idx_repair_dedup
                    ON repair_tasks(symbol, market, interval, start_ts, end_ts, reason);
                """)
                log.info("KlineStore 已迁移 repair_tasks 表：增加 market 维度")
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_bars_lookup "
                "ON bars(symbol, market, interval, ts)")
            self._conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_repair_dedup "
                "ON repair_tasks(symbol, market, interval, start_ts, end_ts, reason)")
            self.set_meta("schema_version", "2")

    # ---------------------------------------------------------------- bars

    @property
    def staged_count(self) -> int:
        with self._lock:
            return len(self._staged)

    def stage_bars(self, symbol: str, interval: str, rows: Iterable[list], *,
                   source: str = "archive", closed: Optional[bool] = True,
                   updated_at: Optional[int] = None, market: str = "futures") -> int:
        """把行暂存到写缓冲区。行格式为币安 12 列数组（至少 6 列）。

        `closed=None` 时按 K 线周期自动判断：当前周期尚未走完的根写 0，
        避免 REST 返回的末根未收盘 K 线被误标为已收盘而拒绝后续 WS 更新。
        缺失的可选列写 None，不写 0，遵守数据真实性约束。
        """
        from .kline_integrity import INTERVAL_MS, expected_next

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

                # 事件时间：优先用行里的 close_time（币安第 6 列 = 收盘时间-1ms），
                # 否则按 ts + 周期 - 1 推算。它只用于同槽位的仲裁，不参与业务计算。
                raw_close = col(6)
                event_ts = (int(raw_close) if raw_close is not None
                            else ts + INTERVAL_MS.get(interval, 60_000) - 1)
                values = (
                    symbol, market, interval, ts,
                    col(1), col(2), col(3), col(4), col(5),
                    col(7), col(9), col(10),
                    int(row[8]) if len(row) > 8 and row[8] not in (None, "") else None,
                    source, rank, 1 if is_closed else 0, event_ts, stamp,
                )
                self._staged[(symbol, market, interval, ts)] = values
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
                    self._staged[(row[0], row[1], row[2], row[3])] = row
                raise
        return len(batch)

    def load_bars(self, symbol: str, interval: str,
                  start_ts: Optional[int] = None,
                  end_ts: Optional[int] = None,
                  market: str = "futures",
                  last_n: Optional[int] = None) -> dict[int, list]:
        """按 ts 读取历史。返回 `{ts: 12 列数组}`，供 FeedCache 直接挂载。

        `last_n`：只取最近 N 根。走 `ORDER BY ts DESC LIMIT` 再反转，
        避免把两万根历史全读进内存再截断 —— 选股器扫 98 个标的时，
        这个差别是 8 秒和 1 秒的差别。
        """
        sql = ("SELECT ts, o, h, l, c, v, quote_volume, taker_buy_base, "
               "taker_buy_quote, trades FROM bars "
               "WHERE symbol=? AND market=? AND interval=?")
        params: list = [symbol, market, interval]
        if start_ts is not None:
            sql += " AND ts>=?"
            params.append(start_ts)
        if end_ts is not None:
            sql += " AND ts<=?"
            params.append(end_ts)
        if last_n:
            sql += " ORDER BY ts DESC LIMIT ?"
            params.append(int(last_n))
        else:
            sql += " ORDER BY ts"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        # 列顺序对齐币安 12 列：0=ts,1..5=OHLCV,6=收盘时间(本地无),7=成交额,
        # 8=笔数,9/10=主动买卖。第 6 列由调用方按需用 ts+step 补齐。
        # 注意 SELECT 里的顺序是 quote_volume, taker_buy_base, taker_buy_quote, trades，
        # 与 12 列布局不同，这里按 12 列语义重新排（trades 在 8，taker_buy_base 在 9）。
        if last_n:
            # LIMIT 走的是 DESC，翻回升序：调用方一直默认"字典按时间升序"，
            # 悄悄反过来会让"取最后一根"之类的代码拿到旧数据。
            rows = list(reversed(rows))
        return {
            int(r[0]): [int(r[0]), r[1], r[2], r[3], r[4], r[5], None,
                        r[6], r[9], r[7], r[8], None]
            for r in rows
        }

    def load_bars_with_meta(
        self, symbol: str, interval: str,
        start_ts: Optional[int] = None, end_ts: Optional[int] = None,
        market: str = "futures",
    ) -> tuple[dict[int, list], dict[int, tuple[str, bool, int]]]:
        """读取历史并返回合并元数据：(源, 是否收盘, rank)。

        只在启动/健康路径读取全量历史时使用；普通图表仍走 load_recent。
        """
        sql = ("SELECT ts, o, h, l, c, v, quote_volume, taker_buy_base, "
               "taker_buy_quote, trades, source, rank, closed FROM bars "
               "WHERE symbol=? AND market=? AND interval=?")
        params: list = [symbol, market, interval]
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

    def load_recent(self, symbol: str, interval: str, limit: int,
                    market: str = "futures", *,
                    with_meta: bool = False) -> dict[int, list] | tuple[dict[int, list], dict[int, dict]]:
        """读取最近 limit 根（按 ts 升序返回）。

        用于「历史优先从本地读取」：只取尾部窗口，不把整段历史搬进内存。

        `with_meta=True` 时额外返回每根的权威元数据（source/rank/closed/
        updated_at/event_ts）。**读取方不能自己编造这些字段**：历史上转换层统一
        写死 `closed=True` + `source="kline-local"`，让"正在形成的那根"看起来
        像已定稿，也丢了真实来源（DQ-02）。
        """
        limit = max(1, int(limit))
        sql = ("SELECT ts, o, h, l, c, v, quote_volume, taker_buy_base, "
               "taker_buy_quote, trades, source, rank, closed, updated_at, event_ts "
               "FROM bars WHERE symbol=? AND market=? AND interval=? "
               "ORDER BY ts DESC LIMIT ?")
        with self._lock:
            rows = self._conn.execute(sql, (symbol, market, interval, limit)).fetchall()
        bars = {
            int(r[0]): [int(r[0]), r[1], r[2], r[3], r[4], r[5], None,
                        r[6], r[9], r[7], r[8], None]
            for r in reversed(rows)
        }
        if not with_meta:
            return bars
        meta = {
            int(r[0]): {"source": r[10], "rank": int(r[11] or 0),
                        "closed": bool(r[12]), "updated_at": r[13],
                        "event_ts": r[14]}
            for r in rows
        }
        return bars, meta

    def list_series(self, market: str | None = None, limit: int = 50) -> list[dict]:
        """列出库中已有序列（用于 Spot/Futures 健康面板发现标的）。"""
        sql = ("SELECT market, symbol, interval, COUNT(*) FROM bars ")
        params: list = []
        if market is not None:
            sql += "WHERE market=? "
            params.append(market)
        sql += "GROUP BY market, symbol, interval ORDER BY COUNT(*) DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [{"market": r[0], "symbol": r[1], "interval": r[2], "bars": int(r[3])}
                for r in rows]

    def bar_stats(self, symbol: str, interval: str, market: str = "futures") -> dict:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*), MIN(ts), MAX(ts), SUM(closed=0) FROM bars "
                "WHERE symbol=? AND market=? AND interval=?", (symbol, market, interval)
            ).fetchone()
        return {
            "bars": int(row[0] or 0),
            "coverage_start": int(row[1]) if row[1] is not None else None,
            "coverage_end": int(row[2]) if row[2] is not None else None,
            "open_bars": int(row[3] or 0),
        }

    def missing_in_range(self, symbol: str, interval: str,
                         start_ts: int, end_ts: int, market: str = "futures") -> int:
        """复核一个已修复区间：按周期边界统计仍缺失的根数。"""
        from .kline_integrity import expected_next

        rows = self.load_bars(symbol, interval, start_ts, end_ts, market=market)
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

    def missing_ranges(self, symbol: str, interval: str,
                       start_ts: int, end_ts: int,
                       market: str = "futures") -> list[tuple[int, int]]:
        """把复核区间拆成连续缺失段，返回 [(start_ts, end_ts), ...]。

        用于部分成功修复：只把真正仍缺的区间重新入队，不重拉整段。
        """
        from .kline_integrity import expected_next

        rows = self.load_bars(symbol, interval, start_ts, end_ts, market=market)
        out: list[tuple[int, int]] = []
        seg_start: int | None = None
        last_missing: int | None = None
        cursor = int(start_ts)
        end = int(end_ts)
        while cursor <= end:
            if cursor not in rows:
                if seg_start is None:
                    seg_start = cursor
                last_missing = cursor
            elif seg_start is not None and last_missing is not None:
                out.append((seg_start, last_missing))
                seg_start = None
            nxt = expected_next(cursor, interval)
            if nxt <= cursor:
                break
            cursor = nxt
        if seg_start is not None and last_missing is not None:
            out.append((seg_start, last_missing))
        return out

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
                       reason: str, *, priority: int = 0, detail: str = "",
                       market: str = "futures", force: bool = False) -> bool:
        """入队一个缺口任务。重复窗口/重叠窗口会被合并，返回是否新增。

        `market` 参与去重与合并：Spot 与 Futures 同 symbol/interval 是两条独立序列，
        绝不能互相合并或覆盖。
        """
        # 单根缺口 start_ts == end_ts 是合法任务（区间按周期起点、闭区间）。
        if end_ts < start_ts:
            return False
        now = _now_ms()
        with self._lock:
            # 只合并尚未执行的 pending；正在执行的任务是 immutable snapshot，
            # 新缺口只能生成后续 pending，避免 worker 执行到被改写的区间。
            pending = self._conn.execute(
                "SELECT id FROM repair_tasks "
                "WHERE symbol=? AND market=? AND interval=? AND status='pending' "
                "AND start_ts<=? AND end_ts>=? ORDER BY priority DESC LIMIT 1",
                (symbol, market, interval, end_ts, start_ts),
            ).fetchone()
            if pending is not None:
                # 只扩大区间、抬优先级，**不动 attempts/next_ts**。
                #
                # 曾经这里写死 `attempts=0, next_ts=0`：任务因"归档未发布"退避到
                # 次日零点后，随便打开一次图表（缺口重扫→入队→合并）就把它重新点火，
                # 于是 404 空转、退避形同虚设（实测 attempts 在 0/1 之间反复跳）。
                # 只有显式 force（用户点"修复"）才允许立即重试。
                sql = ("UPDATE repair_tasks SET start_ts=MIN(start_ts,?), "
                       "end_ts=MAX(end_ts,?), priority=MAX(priority,?), updated_at=?, "
                       "detail=?")
                params: list = [start_ts, end_ts, priority, now, detail]
                if force:
                    sql += ", attempts=0, next_ts=0"
                sql += " WHERE id=?"
                params.append(pending[0])
                self._conn.execute(sql, tuple(params))
                self._conn.commit()
                return False
            running = self._conn.execute(
                "SELECT 1 FROM repair_tasks WHERE symbol=? AND market=? AND interval=? "
                "AND status='running' AND start_ts<=? AND end_ts>=? LIMIT 1",
                (symbol, market, interval, end_ts, start_ts),
            ).fetchone()
            if running is not None:
                # 同一个完整窗口已经在执行：无需重复排队。
                same = self._conn.execute(
                    "SELECT 1 FROM repair_tasks WHERE symbol=? AND market=? AND interval=? "
                    "AND status='running' AND start_ts=? AND end_ts=? LIMIT 1",
                    (symbol, market, interval, start_ts, end_ts),
                ).fetchone()
                if same is not None:
                    return False
            # 已有 done 的同窗口任务：复活为 pending，否则唯一索引会阻止重新入队。
            done = self._conn.execute(
                "SELECT id FROM repair_tasks WHERE symbol=? AND market=? AND interval=? "
                "AND start_ts=? AND end_ts=? AND reason=? AND status='done' LIMIT 1",
                (symbol, market, interval, start_ts, end_ts, reason),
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
            try:
                self._conn.execute(
                    "INSERT INTO repair_tasks (symbol, market, interval, start_ts, end_ts, "
                    "reason, priority, status, attempts, next_ts, created_at, updated_at, detail) "
                    "VALUES (?,?,?,?,?,?,?,'pending',0,0,?,?,?)",
                    (symbol, market, interval, start_ts, end_ts, reason, priority,
                     now, now, detail),
                )
                self._conn.commit()
            except sqlite3.IntegrityError:
                # 唯一索引竞争（多线程同时入队）：视为已存在，不重复插入。
                self._conn.rollback()
                return False
            return True

    def list_symbols(self, *, market: str = "futures",
                     interval: str | None = None) -> list[str]:
        """列出某市场（可选周期）下有数据的标的。只读，供横截面扫描用。"""
        with self._lock:
            if interval is None:
                rows = self._conn.execute(
                    "SELECT DISTINCT symbol FROM bars WHERE market=? ORDER BY symbol",
                    (market,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT DISTINCT symbol FROM bars WHERE market=? AND interval=? "
                    "ORDER BY symbol", (market, interval),
                ).fetchall()
        return [r[0] for r in rows]

    def next_repair(self, now: Optional[float] = None) -> Optional[dict]:
        # now 必须与 next_ts 同单位（毫秒）。曾用 time.time()（秒）来比，
        # `next_ts <= now` 对任何"退避到未来"的任务恒为假 —— 失败过的任务
        # 永远不会再被取到，等于静默丢弃（被"合并时把 next_ts 清零"的旧逻辑
        # 掩盖了很久）。
        now = _now_ms() if now is None else now
        with self._lock:
            row = self._conn.execute(
                "SELECT id, symbol, market, interval, start_ts, end_ts, reason, priority, attempts "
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
            "id": int(row[0]), "symbol": row[1], "market": row[2], "interval": row[3],
            "start_ts": int(row[4]), "end_ts": int(row[5]),
            "reason": row[6], "priority": int(row[7]), "attempts": int(row[8]),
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
            self._purge_closed()
            self._conn.commit()

    def defer_repair(self, task_id: int, *, next_ts: float, detail: str = "") -> None:
        """延后重试，但**不增加 attempts**。

        限频/归档未发布属于"现在取不到"，不是"取失败了"。
        旧实现复用 finish_repair（attempts+1），一轮长时间封禁就能把重试次数烧光，
        任务被误判成 failed —— 用户看到的「重试 7 次未完成：执行器返回失败」就是这么来的。
        """
        with self._lock:
            self._conn.execute(
                "UPDATE repair_tasks SET status='pending', next_ts=?, updated_at=?, detail=? "
                "WHERE id=?",
                (next_ts, _now_ms(), detail, task_id),
            )
            self._purge_closed()
            self._conn.commit()

    def close_repair(self, task_id: int, *, status: str, detail: str = "") -> None:
        """把任务以**明确的终态**关闭，而不是借用 ok=True 假装成功。

        三种终态：
        - `done`    复核后确认不缺口（真成功）
        - `skipped` 上游本来就没有这段数据（上市前区间 / 归档缺失），非错误
        - `failed`  重试到上限仍缺，需要人看 —— 之前记成 done，
                    导致 `done` 计数虚高、缺口被静默吞掉
        """
        if status not in ("done", "skipped", "failed"):
            raise ValueError(f"未知终态：{status}")
        with self._lock:
            self._conn.execute(
                "UPDATE repair_tasks SET status=?, attempts=attempts+1, next_ts=0, "
                "updated_at=?, detail=? WHERE id=?",
                (status, _now_ms(), detail, task_id),
            )
            self._purge_closed()
            self._conn.commit()

    def _purge_closed(self) -> None:
        """保留终态任务用于健康统计，过期清理。

        done/skipped 留 1 天，failed 留 7 天（要留够时间让人看到并处理）。
        """
        now = _now_ms()
        self._conn.execute(
            "DELETE FROM repair_tasks WHERE status IN ('done','skipped') AND updated_at<?",
            (now - 86_400_000,),
        )
        self._conn.execute(
            "DELETE FROM repair_tasks WHERE status='failed' AND updated_at<?",
            (now - 7 * 86_400_000,),
        )

    def unpark_deferred(self) -> int:
        """把"等待归档发布"的任务立刻解锁（归档刚发布时调用）。"""
        now = _now_ms()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE repair_tasks SET next_ts=0, updated_at=? "
                "WHERE status='pending' AND next_ts>? AND detail LIKE '等待归档发布%'",
                (now, now))
            self._conn.commit()
            return int(cur.rowcount or 0)

    def repair_stats(self) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, COUNT(*) FROM repair_tasks GROUP BY status"
            ).fetchall()
            by_status = {r[0]: int(r[1]) for r in rows}
            oldest = self._conn.execute(
                "SELECT MIN(created_at) FROM repair_tasks WHERE status='pending'"
            ).fetchone()
            # 反复失败的任务：attempts 高说明"执行器一直在失败"，不是排队慢。
            # 只看等待时长会把"退避重试"误判成"积压"。
            stuck = self._conn.execute(
                "SELECT COUNT(*), COALESCE(MAX(attempts), 0) FROM repair_tasks "
                "WHERE status='pending' AND attempts >= 3"
            ).fetchone()
            last_error = self._conn.execute(
                "SELECT detail FROM repair_tasks WHERE status='pending' AND detail<>'' "
                "ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            # 只统计近 24 小时放弃的：历史失败留 7 天供排查，但不应天天报警。
            recent_cut = int(time.time() * 1000) - 86_400_000
            failed_row = self._conn.execute(
                "SELECT COUNT(*) FROM repair_tasks WHERE status='failed' AND updated_at>=?",
                (recent_cut,)).fetchone()
            failed_recent = int(failed_row[0] or 0) if failed_row else 0
            failed_detail = self._conn.execute(
                "SELECT detail FROM repair_tasks WHERE status='failed' "
                "ORDER BY updated_at DESC LIMIT 1").fetchone()
        oldest_ms = int(oldest[0]) if oldest and oldest[0] else 0
        now_ms = int(time.time() * 1000)
        return {
            "pending": by_status.get("pending", 0),
            "running": by_status.get("running", 0),
            "done": by_status.get("done", 0),
            # 最老任务等了多久：判断"是不是卡住了"比 pending 数量更有用
            "oldest_pending_wait_s": (
                round((now_ms - oldest_ms) / 1000, 1) if oldest_ms else None),
            "retrying": int(stuck[0] or 0) if stuck else 0,
            "max_attempts": int(stuck[1] or 0) if stuck else 0,
            "last_error": (last_error[0] if last_error else "") or "",
            # 终态统计：failed 是"放弃且仍缺"，必须能看见（done 不再混入）
            "skipped": by_status.get("skipped", 0),
            "failed": by_status.get("failed", 0),
            "failed_recent": failed_recent,
            "failed_detail": (failed_detail[0] if failed_detail else "") or "",
        }

    def pending_repairs(self, symbol: str | None = None, limit: int = 20,
                        market: str | None = None) -> list[dict]:
        sql = ("SELECT symbol, market, interval, start_ts, end_ts, reason, status, attempts "
               "FROM repair_tasks WHERE status IN ('pending','running')")
        params: list = []
        if symbol is not None:
            sql += " AND symbol=?"
            params.append(symbol)
        if market is not None:
            sql += " AND market=?"
            params.append(market)
        sql += " ORDER BY priority DESC, id ASC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            {"symbol": r[0], "market": r[1], "interval": r[2], "start_ts": int(r[3]),
             "end_ts": int(r[4]), "reason": r[5], "status": r[6],
             "attempts": int(r[7])}
            for r in rows
        ]

    # ------------------------------------------------------- storage health

    def db_stats(self) -> dict:
        """数据库实际占用、WAL 大小与各 market 的根数（只读，不触发清理）。"""
        with self._lock:
            page_count = self._conn.execute("PRAGMA page_count").fetchone()[0]
            page_size = self._conn.execute("PRAGMA page_size").fetchone()[0]
            wal_path = Path(str(self.path) + "-wal")
            shm_path = Path(str(self.path) + "-shm")
            by_market = {
                row[0] or "unknown": int(row[1])
                for row in self._conn.execute(
                    "SELECT market, COUNT(*) FROM bars GROUP BY market"
                ).fetchall()
            }
            bars_total = self._conn.execute("SELECT COUNT(*) FROM bars").fetchone()[0]
        try:
            disk = shutil.disk_usage(self.path.parent)
            disk_free, disk_total = int(disk.free), int(disk.total)
        except OSError:
            disk_free = disk_total = 0
        return {
            "path": str(self.path),
            "db_bytes": int(page_count * page_size),
            "wal_bytes": wal_path.stat().st_size if wal_path.exists() else 0,
            "shm_bytes": shm_path.stat().st_size if shm_path.exists() else 0,
            "bars_total": int(bars_total),
            "bars_by_market": by_market,
            "journal_mode": "wal",
            "disk_free_bytes": disk_free,
            "disk_total_bytes": disk_total,
        }

    def retention_plan(self, *, keep_days: dict[str, int] | None = None,
                       now_ms: Optional[int] = None) -> dict:
        """计算按周期保留策略会删除的根数，不执行删除。

        默认只给计划；真正删除必须显式调用 `apply_retention(confirm=True)`。
        事件历史（source='archive' 的 1d 及以上）不参与自动清理。
        """
        keep_days = keep_days or DEFAULT_RETENTION_DAYS
        now_ms = _now_ms() if now_ms is None else int(now_ms)
        plan: list[dict] = []
        total = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT market, symbol, interval, COUNT(*), MIN(ts), MAX(ts) "
                "FROM bars GROUP BY market, symbol, interval"
            ).fetchall()
        for market, symbol, interval, count, min_ts, max_ts in rows:
            days = keep_days.get(interval)
            if days is None or interval in {"1d", "3d", "1w", "1M", "1y"}:
                continue
            cutoff = now_ms - int(days) * 86_400_000
            # 只删已收盘且早于 cutoff 的根；未收盘根永远保留。
            with self._lock:
                old = self._conn.execute(
                    "SELECT COUNT(*) FROM bars WHERE market=? AND symbol=? AND interval=? "
                    "AND ts<? AND closed=1", (market, symbol, interval, cutoff)
                ).fetchone()[0]
            if old:
                plan.append({
                    "market": market, "symbol": symbol, "interval": interval,
                    "keep_days": days, "would_delete": int(old), "bars": int(count),
                    "coverage_start": int(min_ts) if min_ts is not None else None,
                    "coverage_end": int(max_ts) if max_ts is not None else None,
                })
                total += int(old)
        return {"keep_days": keep_days, "would_delete": total, "items": plan,
                "applied": False}

    def apply_retention(self, *, keep_days: dict[str, int] | None = None,
                        now_ms: Optional[int] = None, confirm: bool = False) -> dict:
        """执行保留策略。`confirm=False` 时只返回计划，绝不删除历史。"""
        plan = self.retention_plan(keep_days=keep_days, now_ms=now_ms)
        if not confirm:
            return plan
        keep_days = plan["keep_days"]
        now_ms = _now_ms() if now_ms is None else int(now_ms)
        deleted = 0
        with self._lock:
            for item in plan["items"]:
                cutoff = now_ms - int(keep_days[item["interval"]]) * 86_400_000
                cur = self._conn.execute(
                    "DELETE FROM bars WHERE market=? AND symbol=? AND interval=? "
                    "AND ts<? AND closed=1",
                    (item["market"], item["symbol"], item["interval"], cutoff),
                )
                deleted += cur.rowcount
            self._conn.commit()
        plan["applied"] = True
        plan["deleted"] = deleted
        return plan

    def checkpoint(self) -> None:
        """手动 WAL checkpoint；用于长时间运行后限制 WAL 体积。"""
        with self._lock:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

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
