"""SQLite storage for V2-native metrics and provenance.

Kline bars continue to live in :class:`app.kline_db.KlineStore`; this database
only owns exchange-native derivative/research series that the legacy
``derivatives.db`` cannot represent without losing units/provenance.  No table
is written by both engines at once.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Iterable, Optional

from ..paths import cache_dir, env
from .model import FundingPoint, LiquidationEvent, OpenInterestPoint, RatioPoint

log = logging.getLogger(__name__)

DB_FILE = "market_data_v2.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS oi_points (
    exchange TEXT NOT NULL,
    market_type TEXT NOT NULL,
    symbol TEXT NOT NULL,
    interval TEXT NOT NULL,
    ts INTEGER NOT NULL,
    amount REAL,
    amount_unit TEXT NOT NULL,
    value REAL,
    value_currency TEXT,
    base_quantity REAL,
    native_sampling INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL,
    collected_at INTEGER NOT NULL,
    raw_json TEXT,
    PRIMARY KEY (exchange, market_type, symbol, interval, ts)
);
CREATE INDEX IF NOT EXISTS idx_v2_oi_lookup
    ON oi_points(exchange, market_type, symbol, interval, ts);

CREATE TABLE IF NOT EXISTS funding_points (
    exchange TEXT NOT NULL,
    market_type TEXT NOT NULL,
    symbol TEXT NOT NULL,
    ts INTEGER NOT NULL,
    rate REAL,
    mark_price REAL,
    source TEXT NOT NULL,
    collected_at INTEGER NOT NULL,
    raw_json TEXT,
    PRIMARY KEY (exchange, market_type, symbol, ts)
);

CREATE TABLE IF NOT EXISTS ratio_points (
    exchange TEXT NOT NULL,
    market_type TEXT NOT NULL,
    symbol TEXT NOT NULL,
    kind TEXT NOT NULL,
    interval TEXT NOT NULL,
    ts INTEGER NOT NULL,
    long_value REAL,
    short_value REAL,
    ratio REAL,
    buy_value REAL,
    sell_value REAL,
    source TEXT NOT NULL,
    collected_at INTEGER NOT NULL,
    raw_json TEXT,
    PRIMARY KEY (exchange, market_type, symbol, kind, interval, ts)
);

CREATE TABLE IF NOT EXISTS liquidation_events (
    exchange TEXT NOT NULL,
    market_type TEXT NOT NULL,
    symbol TEXT NOT NULL,
    event_id TEXT NOT NULL,
    ts INTEGER NOT NULL,
    side TEXT NOT NULL,
    price REAL,
    quantity REAL,
    notional REAL,
    source TEXT NOT NULL,
    raw_json TEXT,
    PRIMARY KEY (exchange, market_type, symbol, event_id)
);
CREATE INDEX IF NOT EXISTS idx_v2_liq_lookup
    ON liquidation_events(exchange, market_type, symbol, ts);

CREATE TABLE IF NOT EXISTS health_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope TEXT NOT NULL,
    ts INTEGER NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v2_health_scope ON health_snapshots(scope, ts);

CREATE TABLE IF NOT EXISTS vision_checks (
    symbol TEXT NOT NULL,
    interval TEXT NOT NULL,
    day TEXT NOT NULL,
    checked_at INTEGER NOT NULL,
    quality TEXT NOT NULL,
    local_count INTEGER NOT NULL DEFAULT 0,
    vision_count INTEGER NOT NULL DEFAULT 0,
    compared INTEGER NOT NULL DEFAULT 0,
    mismatch_count INTEGER NOT NULL DEFAULT 0,
    details_json TEXT,
    PRIMARY KEY (symbol, interval, day)
);

CREATE TABLE IF NOT EXISTS shadow_quote_stats (
    hour_ts INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    compared INTEGER NOT NULL,
    mismatched INTEGER NOT NULL,
    sum_bps REAL NOT NULL,
    max_bps REAL NOT NULL,
    last_v1 REAL,
    last_cryptofeed REAL,
    last_ts INTEGER,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (hour_ts, symbol)
);
CREATE INDEX IF NOT EXISTS idx_v2_shadow_quotes ON shadow_quote_stats(hour_ts, symbol);

CREATE TABLE IF NOT EXISTS series_meta (
    exchange TEXT NOT NULL,
    market_type TEXT NOT NULL,
    symbol TEXT NOT NULL,
    interval TEXT NOT NULL,
    coverage_start INTEGER,
    coverage_end INTEGER,
    last_sync_at INTEGER,
    last_error TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (exchange, market_type, symbol, interval)
);
"""


class MarketDataV2Store:
    def __init__(self, path: Optional[Path] = None) -> None:
        override = env("MARKET_DATA_V2_DB")
        self.path = Path(path or override or (cache_dir() / DB_FILE))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def _json(self, raw) -> Optional[str]:
        if raw is None:
            return None
        try:
            return json.dumps(raw, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            return None

    def write_oi(self, exchange: str, market_type: str, symbol: str,
                 interval: str, points: Iterable[OpenInterestPoint]) -> int:
        rows = []
        now = int(time.time() * 1000)
        for point in points:
            if point.amount is None and point.value is None:
                continue
            rows.append((
                exchange, market_type, symbol, interval, point.ts, point.amount,
                point.amount_unit, point.value, point.value_currency,
                point.base_quantity, int(bool(point.native_sampling)),
                point.source, now, self._json(point.raw),
            ))
        if not rows:
            return 0
        with self._lock:
            self._conn.executemany(
                """INSERT INTO oi_points
                   (exchange, market_type, symbol, interval, ts, amount, amount_unit,
                    value, value_currency, base_quantity, native_sampling, source,
                    collected_at, raw_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(exchange, market_type, symbol, interval, ts) DO UPDATE SET
                     amount=excluded.amount, amount_unit=excluded.amount_unit,
                     value=excluded.value, value_currency=excluded.value_currency,
                     base_quantity=excluded.base_quantity,
                     native_sampling=excluded.native_sampling,
                     source=excluded.source, collected_at=excluded.collected_at,
                     raw_json=excluded.raw_json""", rows,
            )
            self._conn.commit()
        return len(rows)

    def write_funding(self, exchange: str, market_type: str, symbol: str,
                      points: Iterable[FundingPoint]) -> int:
        now = int(time.time() * 1000)
        rows = [(exchange, market_type, symbol, p.ts, p.rate, p.mark_price,
                 p.source, now, self._json(p.raw)) for p in points]
        if not rows:
            return 0
        with self._lock:
            self._conn.executemany(
                """INSERT INTO funding_points
                   (exchange, market_type, symbol, ts, rate, mark_price, source,
                    collected_at, raw_json)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(exchange, market_type, symbol, ts) DO UPDATE SET
                     rate=excluded.rate, mark_price=excluded.mark_price,
                     source=excluded.source, collected_at=excluded.collected_at,
                     raw_json=excluded.raw_json""", rows)
            self._conn.commit()
        return len(rows)

    def write_ratios(self, exchange: str, market_type: str, symbol: str,
                     kind: str, interval: str, points: Iterable[RatioPoint]) -> int:
        now = int(time.time() * 1000)
        rows = [(exchange, market_type, symbol, kind, interval, p.ts, p.long,
                 p.short, p.ratio, p.buy, p.sell, p.source, now, self._json(p.raw))
                for p in points]
        if not rows:
            return 0
        with self._lock:
            self._conn.executemany(
                """INSERT INTO ratio_points
                   (exchange, market_type, symbol, kind, interval, ts, long_value,
                    short_value, ratio, buy_value, sell_value, source, collected_at, raw_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(exchange, market_type, symbol, kind, interval, ts) DO UPDATE SET
                     long_value=excluded.long_value, short_value=excluded.short_value,
                     ratio=excluded.ratio, buy_value=excluded.buy_value,
                     sell_value=excluded.sell_value, source=excluded.source,
                     collected_at=excluded.collected_at, raw_json=excluded.raw_json""", rows)
            self._conn.commit()
        return len(rows)

    def oi_series(self, exchange: str, market_type: str, symbol: str,
                  interval: str, since_ms: int = 0, limit: int = 5000) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT ts, amount, amount_unit, value, value_currency, base_quantity,
                          native_sampling, source
                   FROM (
                     SELECT ts, amount, amount_unit, value, value_currency, base_quantity,
                            native_sampling, source
                     FROM oi_points
                     WHERE exchange=? AND market_type=? AND symbol=? AND interval=? AND ts>=?
                     ORDER BY ts DESC LIMIT ?
                   ) ORDER BY ts ASC""",
                (exchange, market_type, symbol, interval, int(since_ms), int(limit)),
            ).fetchall()
        return [{"ts": r[0], "amount": r[1], "amount_unit": r[2], "value": r[3],
                 "value_currency": r[4], "base_quantity": r[5],
                 "native_sampling": bool(r[6]), "source": r[7]} for r in rows]

    def latest_oi(self, exchange: str, market_type: str, symbol: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                """SELECT interval, ts, amount, amount_unit, value, value_currency,
                          base_quantity, native_sampling, source
                   FROM oi_points WHERE exchange=? AND market_type=? AND symbol=?
                   ORDER BY ts DESC LIMIT 1""",
                (exchange, market_type, symbol),
            ).fetchone()
        if not row:
            return None
        return {"interval": row[0], "ts": row[1], "amount": row[2],
                "amount_unit": row[3], "value": row[4], "value_currency": row[5],
                "base_quantity": row[6], "native_sampling": bool(row[7]),
                "source": row[8]}

    def funding_series(self, exchange: str, market_type: str, symbol: str,
                       limit: int = 200) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT ts, rate, mark_price, source FROM (
                     SELECT ts, rate, mark_price, source FROM funding_points
                     WHERE exchange=? AND market_type=? AND symbol=?
                     ORDER BY ts DESC LIMIT ?
                   ) ORDER BY ts ASC""",
                (exchange, market_type, symbol, int(limit)),
            ).fetchall()
        return [{"ts": r[0], "rate": r[1], "mark_price": r[2], "source": r[3]} for r in rows]

    def ratio_series(self, exchange: str, market_type: str, symbol: str,
                     kind: str, interval: str, limit: int = 500) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT ts, long_value, short_value, ratio, buy_value, sell_value, source
                   FROM (
                     SELECT ts, long_value, short_value, ratio, buy_value, sell_value, source
                     FROM ratio_points
                     WHERE exchange=? AND market_type=? AND symbol=? AND kind=? AND interval=?
                     ORDER BY ts DESC LIMIT ?
                   ) ORDER BY ts ASC""",
                (exchange, market_type, symbol, kind, interval, int(limit)),
            ).fetchall()
        return [{"ts": r[0], "long": r[1], "short": r[2], "ratio": r[3],
                 "buy": r[4], "sell": r[5], "source": r[6]} for r in rows]

    def set_series_meta(self, exchange: str, market_type: str, symbol: str,
                        interval: str, *, coverage_start: Optional[int] = None,
                        coverage_end: Optional[int] = None, last_error: str = "") -> None:
        with self._lock:
            old = self._conn.execute(
                """SELECT coverage_start FROM series_meta
                   WHERE exchange=? AND market_type=? AND symbol=? AND interval=?""",
                (exchange, market_type, symbol, interval)).fetchone()
            start = coverage_start
            if old and old[0] is not None and coverage_start is not None:
                start = min(old[0], coverage_start)
            self._conn.execute(
                """INSERT INTO series_meta
                   (exchange, market_type, symbol, interval, coverage_start,
                    coverage_end, last_sync_at, last_error)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(exchange, market_type, symbol, interval) DO UPDATE SET
                     coverage_start=excluded.coverage_start,
                     coverage_end=excluded.coverage_end,
                     last_sync_at=excluded.last_sync_at,
                     last_error=excluded.last_error""",
                (exchange, market_type, symbol, interval, start, coverage_end,
                 int(time.time() * 1000), last_error),
            )
            self._conn.commit()

    def record_health(self, scope: str, payload: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO health_snapshots(scope, ts, payload) VALUES (?,?,?)",
                (scope, int(time.time() * 1000), json.dumps(payload, ensure_ascii=False)),
            )
            self._conn.commit()

    def stats(self) -> dict:
        with self._lock:
            def count(table: str) -> int:
                return self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            size = self.path.stat().st_size if self.path.exists() else 0
            return {"path": str(self.path), "size_mb": round(size / 1024 / 1024, 2),
                    "oi_rows": count("oi_points"), "funding_rows": count("funding_points"),
                    "ratio_rows": count("ratio_points"),
                    "liquidation_rows": count("liquidation_events")}

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def write_liquidations(self, exchange: str, market_type: str, symbol: str,
                           events: Iterable["LiquidationEvent"]) -> int:
        rows = []
        for event in events:
            rows.append((exchange, market_type, symbol, event.exchange_event_id or f"{symbol}:{event.ts}:{event.side}",
                         event.ts, event.side, event.price, event.quantity,
                         event.notional, event.source, self._json(event.raw)))
        if not rows:
            return 0
        with self._lock:
            self._conn.executemany(
                """INSERT INTO liquidation_events
                   (exchange, market_type, symbol, event_id, ts, side, price,
                    quantity, notional, source, raw_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(exchange, market_type, symbol, event_id) DO UPDATE SET
                     ts=excluded.ts, side=excluded.side, price=excluded.price,
                     quantity=excluded.quantity, notional=excluded.notional,
                     source=excluded.source, raw_json=excluded.raw_json""", rows)
            self._conn.commit()
        return len(rows)

    def liquidations(self, exchange: str, market_type: str, symbol: str,
                     since_ms: int = 0, limit: int = 10_000) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT ts, side, price, quantity, notional, source
                   FROM liquidation_events
                   WHERE exchange=? AND market_type=? AND symbol=? AND ts>=?
                   ORDER BY ts DESC LIMIT ?""",
                (exchange, market_type, symbol, int(since_ms), int(limit)),
            ).fetchall()
        rows.reverse()
        return [{"ts": r[0], "side": r[1], "price": r[2], "quantity": r[3],
                 "notional": r[4], "source": r[5]} for r in rows]

    def liquidation_stats(self, exchange: str, market_type: str, symbol: str,
                          since_ms: int, bucket_ms: int) -> dict:
        rows = self.liquidations(exchange, market_type, symbol, since_ms, 100_000)
        long = sum(float(r["notional"] or 0) for r in rows if r["side"] == "long")
        short = sum(float(r["notional"] or 0) for r in rows if r["side"] == "short")
        buckets: dict[int, dict] = {}
        for row in rows:
            slot = row["ts"] // bucket_ms * bucket_ms
            bucket = buckets.setdefault(slot, {"ts": slot, "long": 0.0, "short": 0.0})
            bucket[row["side"]] += float(row["notional"] or 0)
        return {
            "long_notional": round(long, 2), "short_notional": round(short, 2),
            "total_notional": round(long + short, 2),
            "event_count": len(rows), "buckets": [buckets[k] for k in sorted(buckets)],
            "coverage_start": rows[0]["ts"] if rows else None,
            "note": "仅统计本地采集到的强平推送，不等于全市场清算总额",
        }


    def record_shadow_quotes(self, symbol: str, *, hour_ts: int, compared: int,
                             mismatched: int, sum_bps: float, max_bps: float,
                             last_v1: Optional[float] = None,
                             last_cryptofeed: Optional[float] = None,
                             last_ts: Optional[int] = None) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO shadow_quote_stats
                   (hour_ts, symbol, compared, mismatched, sum_bps, max_bps,
                    last_v1, last_cryptofeed, last_ts, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(hour_ts, symbol) DO UPDATE SET
                     compared=shadow_quote_stats.compared + excluded.compared,
                     mismatched=shadow_quote_stats.mismatched + excluded.mismatched,
                     sum_bps=shadow_quote_stats.sum_bps + excluded.sum_bps,
                     max_bps=MAX(shadow_quote_stats.max_bps, excluded.max_bps),
                     last_v1=excluded.last_v1,
                     last_cryptofeed=excluded.last_cryptofeed,
                     last_ts=excluded.last_ts,
                     updated_at=excluded.updated_at""",
                (int(hour_ts), symbol, int(compared), int(mismatched), float(sum_bps),
                 float(max_bps), last_v1, last_cryptofeed, last_ts,
                 int(time.time() * 1000)),
            )
            self._conn.commit()

    def shadow_quote_series(self, hours: int = 168, symbol: Optional[str] = None) -> list[dict]:
        since = int(time.time() * 1000) - max(1, min(int(hours), 24 * 30)) * 3_600_000
        query = ("SELECT hour_ts, symbol, compared, mismatched, sum_bps, max_bps, "
                 "last_v1, last_cryptofeed, last_ts FROM shadow_quote_stats WHERE hour_ts>=?")
        params: list = [since]
        if symbol:
            query += " AND symbol=?"
            params.append(symbol)
        query += " ORDER BY hour_ts ASC, symbol ASC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [{"hour_ts": r[0], "symbol": r[1], "compared": r[2],
                 "mismatched": r[3], "sum_bps": r[4], "max_bps": r[5],
                 "avg_bps": round(r[4] / r[2], 3) if r[2] else None,
                 "last_v1": r[6], "last_cryptofeed": r[7], "last_ts": r[8]}
                for r in rows]


    def record_vision_check(self, result: dict) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO vision_checks
                   (symbol, interval, day, checked_at, quality, local_count,
                    vision_count, compared, mismatch_count, details_json)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(symbol, interval, day) DO UPDATE SET
                     checked_at=excluded.checked_at, quality=excluded.quality,
                     local_count=excluded.local_count, vision_count=excluded.vision_count,
                     compared=excluded.compared, mismatch_count=excluded.mismatch_count,
                     details_json=excluded.details_json""",
                (result.get("symbol"), result.get("interval"), result.get("date"),
                 int(time.time() * 1000), result.get("quality", "insufficient"),
                 int(result.get("local_count") or 0), int(result.get("vision_count") or 0),
                 int(result.get("compared") or 0),
                 int(result.get("mismatch_count") or 0),
                 self._json({k: result.get(k) for k in
                             ("mismatches", "only_local", "only_vision", "reason", "url")})),
            )
            self._conn.commit()

    def vision_checks(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT symbol, interval, day, checked_at, quality, local_count,
                          vision_count, compared, mismatch_count, details_json
                   FROM vision_checks ORDER BY checked_at DESC LIMIT ?""",
                (int(limit),),
            ).fetchall()
        return [{"symbol": r[0], "interval": r[1], "date": r[2], "checked_at": r[3],
                 "quality": r[4], "local_count": r[5], "vision_count": r[6],
                 "compared": r[7], "mismatch_count": r[8]} for r in rows]
