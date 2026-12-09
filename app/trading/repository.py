"""SQLite WAL persistence for orders, fills, positions and audit events."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Optional

from ..paths import data_dir, env
from .models import (AccountSnapshot, Fill, OrderState, PositionState, dec)

SCHEMA_VERSION = 7


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


class TradingRepository:
    def __init__(self, path: Optional[Path | str] = None) -> None:
        self.path = Path(path) if path is not None else (data_dir() / "trading.db")
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._configure()
        self._migrate()

    def _configure(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            # NORMAL 在 WAL 下会在掉电时丢掉最后一个（或几个）已提交事务；对行情
            # 库无所谓，对订单台账不行：交易所已经成交、本地却查不到这笔单，
            # 重启后既没有去重记录也没有对账基线。交易写入本就很低频，FULL 的
            # 每次 fsync 成本可以忽略。可用 TRADING_DB_SYNCHRONOUS 显式放开。
            synchronous = env("TRADING_DB_SYNCHRONOUS", "FULL").upper()
            if synchronous not in ("FULL", "NORMAL", "OFF"):
                synchronous = "FULL"
            self._conn.execute(f"PRAGMA synchronous={synchronous}")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")

    def _migrate(self) -> None:
        with self._lock:
            version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
            if version >= SCHEMA_VERSION:
                return
            if version < 1:
                self._migrate_v1()
            if version < 2:
                cols = {row[1] for row in self._conn.execute("PRAGMA table_info(fills)")}
                if "contract_size" not in cols:
                    self._conn.execute("ALTER TABLE fills ADD COLUMN contract_size TEXT NOT NULL DEFAULT '1'")
                if "notional" not in cols:
                    self._conn.execute("ALTER TABLE fills ADD COLUMN notional TEXT NOT NULL DEFAULT '0'")
                self._conn.execute("PRAGMA user_version=2")
                self._conn.commit()
            if version < 3:
                self._conn.execute("""
                    CREATE TABLE IF NOT EXISTS trade_notes(
                        local_id TEXT PRIMARY KEY,
                        note TEXT NOT NULL DEFAULT '',
                        reason TEXT NOT NULL DEFAULT '',
                        tags_json TEXT NOT NULL DEFAULT '[]',
                        screenshot TEXT NOT NULL DEFAULT '',
                        updated_at INTEGER NOT NULL
                    )
                """)
                self._conn.execute("PRAGMA user_version=3")
                self._conn.commit()
            if version < 4:
                self._conn.execute("""
                    CREATE TABLE IF NOT EXISTS fill_notes(
                        exchange_fill_id TEXT PRIMARY KEY,
                        note TEXT NOT NULL DEFAULT '',
                        tags_json TEXT NOT NULL DEFAULT '[]',
                        updated_at INTEGER NOT NULL
                    )
                """)
                self._conn.execute("PRAGMA user_version=4")
                self._conn.commit()
            if version < 5:
                self._conn.execute("""
                    CREATE TABLE IF NOT EXISTS conditional_orders(
                        id TEXT PRIMARY KEY,
                        account_id TEXT NOT NULL,
                        symbol TEXT NOT NULL,
                        side TEXT NOT NULL,
                        qty TEXT NOT NULL,
                        trigger_price TEXT NOT NULL,
                        trigger_direction TEXT NOT NULL,
                        order_type TEXT NOT NULL DEFAULT 'market',
                        limit_price TEXT,
                        reduce_only INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL DEFAULT 'ARMED',
                        linked_local_id TEXT,
                        error TEXT NOT NULL DEFAULT '',
                        created_at INTEGER NOT NULL,
                        triggered_at INTEGER
                    )
                """)
                self._conn.execute("PRAGMA user_version=5")
                self._conn.commit()
            if version < 6:
                cols = {row[1] for row in self._conn.execute("PRAGMA table_info(conditional_orders)")}
                for name, ddl in (
                    ("native", "ALTER TABLE conditional_orders ADD COLUMN native INTEGER NOT NULL DEFAULT 0"),
                    ("algo_id", "ALTER TABLE conditional_orders ADD COLUMN algo_id TEXT"),
                    ("kind", "ALTER TABLE conditional_orders ADD COLUMN kind TEXT NOT NULL DEFAULT 'local'"),
                    ("callback_ratio", "ALTER TABLE conditional_orders ADD COLUMN callback_ratio TEXT"),
                ):
                    if name not in cols:
                        self._conn.execute(ddl)
                self._conn.execute("PRAGMA user_version=6")
                self._conn.commit()
            if version < 7:
                cols = {row[1] for row in self._conn.execute("PRAGMA table_info(positions)")}
                if "position_side" not in cols:
                    self._conn.execute("ALTER TABLE positions RENAME TO positions_v6")
                    self._conn.execute("""
                        CREATE TABLE positions (
                            account_id TEXT NOT NULL,
                            exchange TEXT NOT NULL,
                            symbol TEXT NOT NULL,
                            qty TEXT NOT NULL,
                            entry_price TEXT NOT NULL,
                            mark_price TEXT,
                            leverage TEXT NOT NULL DEFAULT '1',
                            margin_mode TEXT NOT NULL DEFAULT 'cross',
                            unrealized_pnl TEXT,
                            liquidation_price TEXT,
                            raw_json TEXT,
                            updated_at INTEGER NOT NULL,
                            position_side TEXT NOT NULL DEFAULT 'both',
                            PRIMARY KEY(account_id, symbol, position_side)
                        )
                    """)
                    self._conn.execute("""
                        INSERT INTO positions(account_id, exchange, symbol, qty, entry_price,
                            mark_price, leverage, margin_mode, unrealized_pnl,
                            liquidation_price, raw_json, updated_at, position_side)
                        SELECT account_id, exchange, symbol, qty, entry_price,
                            mark_price, leverage, margin_mode, unrealized_pnl,
                            liquidation_price, raw_json, updated_at, 'both'
                        FROM positions_v6
                    """)
                    self._conn.execute("DROP TABLE positions_v6")
                self._conn.execute("PRAGMA user_version=7")
                self._conn.commit()

    def _migrate_v1(self) -> None:
        with self._lock:
            self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS accounts (
                account_id TEXT PRIMARY KEY,
                exchange TEXT NOT NULL,
                label TEXT NOT NULL DEFAULT '',
                mode TEXT NOT NULL DEFAULT 'readonly',
                metadata_json TEXT,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS orders (
                local_id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                exchange TEXT NOT NULL,
                symbol TEXT NOT NULL,
                client_order_id TEXT NOT NULL,
                exchange_order_id TEXT,
                side TEXT NOT NULL,
                order_type TEXT NOT NULL,
                status TEXT NOT NULL,
                qty TEXT NOT NULL,
                price TEXT,
                filled_qty TEXT NOT NULL DEFAULT '0',
                avg_price TEXT,
                leverage TEXT NOT NULL DEFAULT '1',
                margin_mode TEXT NOT NULL DEFAULT 'cross',
                reduce_only INTEGER NOT NULL DEFAULT 0,
                time_in_force TEXT NOT NULL DEFAULT 'GTC',
                stop_loss TEXT,
                take_profit TEXT,
                strategy_tag TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                raw_json TEXT,
                UNIQUE(account_id, client_order_id)
            );
            CREATE INDEX IF NOT EXISTS idx_orders_account_status
                ON orders(account_id, status, updated_at DESC);
            CREATE INDEX IF NOT EXISTS idx_orders_symbol
                ON orders(symbol, updated_at DESC);
            CREATE TABLE IF NOT EXISTS fills (
                local_id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_local_id TEXT NOT NULL REFERENCES orders(local_id),
                exchange_fill_id TEXT NOT NULL,
                qty TEXT NOT NULL,
                price TEXT NOT NULL,
                fee TEXT NOT NULL DEFAULT '0',
                fee_currency TEXT NOT NULL DEFAULT '',
                ts INTEGER NOT NULL,
                raw_json TEXT,
                UNIQUE(order_local_id, exchange_fill_id)
            );
            CREATE TABLE IF NOT EXISTS positions (
                account_id TEXT NOT NULL,
                exchange TEXT NOT NULL,
                symbol TEXT NOT NULL,
                qty TEXT NOT NULL,
                entry_price TEXT NOT NULL,
                mark_price TEXT,
                leverage TEXT NOT NULL DEFAULT '1',
                margin_mode TEXT NOT NULL DEFAULT 'cross',
                unrealized_pnl TEXT,
                liquidation_price TEXT,
                raw_json TEXT,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY(account_id, symbol)
            );
            CREATE TABLE IF NOT EXISTS order_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                local_id TEXT NOT NULL,
                from_status TEXT,
                to_status TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                data_json TEXT,
                ts INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_order_events_local ON order_events(local_id, id);
            CREATE TABLE IF NOT EXISTS risk_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                symbol TEXT NOT NULL,
                allowed INTEGER NOT NULL,
                rule TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                payload_json TEXT,
                ts INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS balances (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                exchange TEXT NOT NULL,
                mode TEXT NOT NULL,
                total_equity TEXT NOT NULL,
                wallet_balance TEXT NOT NULL,
                available_balance TEXT NOT NULL,
                used_margin TEXT NOT NULL,
                unrealized_pnl TEXT NOT NULL,
                raw_json TEXT,
                ts INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_balances_account ON balances(account_id, ts DESC);
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor TEXT NOT NULL DEFAULT 'system',
                action TEXT NOT NULL,
                target TEXT NOT NULL DEFAULT '',
                detail TEXT NOT NULL DEFAULT '',
                payload_json TEXT,
                ts INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS trading_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            PRAGMA user_version=1;
            """)
            self._conn.commit()

    # ---------------------------------------------------------------- accounts
    def save_account(self, account_id: str, exchange: str, *, label: str = "",
                     mode: str = "readonly", metadata: Optional[dict] = None) -> None:
        now = int(time.time() * 1000)
        with self._lock:
            if metadata is None:
                # Registration must never clear user flags (disabled/deleted).
                self._conn.execute("""
                    INSERT INTO accounts(account_id, exchange, label, mode, metadata_json,
                                         created_at, updated_at)
                    VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(account_id) DO UPDATE SET
                      exchange=excluded.exchange, label=excluded.label,
                      mode=excluded.mode, metadata_json=accounts.metadata_json,
                      updated_at=excluded.updated_at
                """, (account_id, exchange, label, mode, _json({}), now, now))
            else:
                self._conn.execute("""
                    INSERT INTO accounts(account_id, exchange, label, mode, metadata_json,
                                         created_at, updated_at)
                    VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(account_id) DO UPDATE SET
                      exchange=excluded.exchange, label=excluded.label,
                      mode=excluded.mode, metadata_json=excluded.metadata_json,
                      updated_at=excluded.updated_at
                """, (account_id, exchange, label, mode, _json(metadata), now, now))
            self._conn.commit()

    def list_accounts(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM accounts ORDER BY updated_at DESC").fetchall()
        return [dict(row) for row in rows]

    # ---------------------------------------------------------------- orders
    def save_order(self, order: OrderState) -> None:
        with self._lock:
            self._conn.execute("""
                INSERT INTO orders(
                  local_id, account_id, exchange, symbol, client_order_id,
                  exchange_order_id, side, order_type, status, qty, price,
                  filled_qty, avg_price, leverage, margin_mode, reduce_only,
                  time_in_force, stop_loss, take_profit, strategy_tag, reason,
                  created_at, updated_at, raw_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(local_id) DO UPDATE SET
                  exchange_order_id=excluded.exchange_order_id,
                  status=excluded.status, qty=excluded.qty, price=excluded.price,
                  filled_qty=excluded.filled_qty, avg_price=excluded.avg_price,
                  leverage=excluded.leverage, margin_mode=excluded.margin_mode,
                  reduce_only=excluded.reduce_only,
                  time_in_force=excluded.time_in_force,
                  stop_loss=excluded.stop_loss, take_profit=excluded.take_profit,
                  strategy_tag=excluded.strategy_tag, reason=excluded.reason,
                  updated_at=excluded.updated_at, raw_json=excluded.raw_json
            """, (
                order.local_id, order.account_id, order.exchange, order.symbol,
                order.client_order_id, order.exchange_order_id, order.side.value,
                order.order_type.value, order.status.value, str(order.qty),
                None if order.price is None else str(order.price),
                str(order.filled_qty),
                None if order.avg_price is None else str(order.avg_price),
                str(order.leverage), order.margin_mode.value,
                int(order.reduce_only), order.time_in_force.value,
                None if order.stop_loss is None else str(order.stop_loss),
                None if order.take_profit is None else str(order.take_profit),
                order.strategy_tag, order.reason, order.created_at,
                order.updated_at, _json(order.raw),
            ))
            self._conn.commit()

    @staticmethod
    def _row_to_order(row: sqlite3.Row) -> OrderState:
        from .models import (MarginMode, OrderStatus, OrderType, Side, TimeInForce)
        raw = json.loads(row["raw_json"] or "{}")
        return OrderState(
            local_id=row["local_id"], account_id=row["account_id"],
            exchange=row["exchange"], symbol=row["symbol"],
            client_order_id=row["client_order_id"], exchange_order_id=row["exchange_order_id"],
            side=Side(row["side"]), order_type=OrderType(row["order_type"]),
            status=OrderStatus(row["status"]), qty=dec(row["qty"]),
            price=None if row["price"] is None else dec(row["price"]),
            filled_qty=dec(row["filled_qty"]),
            avg_price=None if row["avg_price"] is None else dec(row["avg_price"]),
            leverage=dec(row["leverage"]), margin_mode=MarginMode(row["margin_mode"]),
            reduce_only=bool(row["reduce_only"]), time_in_force=TimeInForce(row["time_in_force"]),
            stop_loss=None if row["stop_loss"] is None else dec(row["stop_loss"]),
            take_profit=None if row["take_profit"] is None else dec(row["take_profit"]),
            strategy_tag=row["strategy_tag"], reason=row["reason"],
            created_at=row["created_at"], updated_at=row["updated_at"], raw=raw,
        )

    def get_order(self, local_id: str) -> Optional[OrderState]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM orders WHERE local_id=?", (local_id,)).fetchone()
        return self._row_to_order(row) if row else None

    def get_by_client_id(self, account_id: str, client_order_id: str) -> Optional[OrderState]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM orders WHERE account_id=? AND client_order_id=?",
                (account_id, client_order_id)).fetchone()
        return self._row_to_order(row) if row else None

    def get_by_exchange_id(self, account_id: str, exchange_order_id: str) -> Optional[OrderState]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM orders WHERE account_id=? AND exchange_order_id=?",
                (account_id, exchange_order_id)).fetchone()
        return self._row_to_order(row) if row else None

    def list_orders(self, *, account_id: Optional[str] = None,
                    statuses: Optional[Iterable[str]] = None,
                    symbol: Optional[str] = None,
                    since: Optional[int] = None,
                    until: Optional[int] = None,
                    limit: int = 100) -> list[OrderState]:
        sql = "SELECT * FROM orders"
        clauses, args = [], []
        if account_id:
            clauses.append("account_id=?")
            args.append(account_id)
        if statuses:
            vals = list(statuses)
            clauses.append("status IN (" + ",".join("?" for _ in vals) + ")")
            args.extend(vals)
        if symbol:
            clauses.append("symbol=?")
            args.append(symbol)
        if since is not None:
            clauses.append("created_at>=?")
            args.append(int(since))
        if until is not None:
            clauses.append("created_at<=?")
            args.append(int(until))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [self._row_to_order(row) for row in rows]

    def add_event(self, local_id: str, from_status: Optional[str], to_status: str,
                  *, reason: str = "", data: Optional[dict] = None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO order_events(local_id, from_status, to_status, reason, data_json, ts) "
                "VALUES(?,?,?,?,?,?)",
                (local_id, from_status, to_status, reason, _json(data or {}),
                 int(time.time() * 1000)))
            self._conn.commit()

    def list_events(self, local_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM order_events WHERE local_id=? ORDER BY id", (local_id,)).fetchall()
        return [dict(row) for row in rows]

    # ---------------------------------------------------------------- fills
    def add_fill(self, fill: Fill) -> bool:
        with self._lock:
            cur = self._conn.execute("""
                INSERT OR IGNORE INTO fills(order_local_id, exchange_fill_id, qty, price,
                                            fee, fee_currency, ts, raw_json,
                                            contract_size, notional)
                VALUES(?,?,?,?,?,?,?,?,?,?)
            """, (fill.order_local_id, fill.exchange_fill_id, str(fill.qty), str(fill.price),
                  str(fill.fee), fill.fee_currency, fill.ts, _json(fill.raw),
                  str(fill.contract_size), str(fill.notional)))
            if cur.rowcount == 0 and fill.notional > 0:
                self._conn.execute(
                    "UPDATE fills SET contract_size=?, notional=? "
                    "WHERE order_local_id=? AND exchange_fill_id=?",
                    (str(fill.contract_size), str(fill.notional),
                     fill.order_local_id, fill.exchange_fill_id))
            self._conn.commit()
            return cur.rowcount > 0

    def list_fills(self, order_local_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM fills WHERE order_local_id=? ORDER BY ts", (order_local_id,)).fetchall()
        return [dict(row) for row in rows]

    def get_fill(self, exchange_fill_id: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM fills WHERE exchange_fill_id=? LIMIT 1",
                (exchange_fill_id,)).fetchone()
        return dict(row) if row else None

    def list_account_fills(self, account_id: str, limit: int = 100, *,
                           symbol: Optional[str] = None,
                           since: Optional[int] = None,
                           until: Optional[int] = None) -> list[dict]:
        clauses = ["o.account_id=?"]
        args: list[Any] = [account_id]
        if symbol:
            clauses.append("o.symbol=?")
            args.append(symbol)
        if since is not None:
            clauses.append("f.ts>=?")
            args.append(int(since))
        if until is not None:
            clauses.append("f.ts<=?")
            args.append(int(until))
        sql = """
            SELECT f.exchange_fill_id, f.qty, f.price, f.fee, f.fee_currency, f.ts,
                   f.contract_size, f.notional,
                   o.local_id, o.account_id, o.exchange, o.symbol, o.side, o.order_type
            FROM fills f JOIN orders o ON o.local_id = f.order_local_id
            WHERE """ + " AND ".join(clauses) + " ORDER BY f.ts DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [dict(row) for row in rows]

    # ---------------------------------------------------------------- positions
    def save_positions(self, account_id: str, exchange: str,
                       positions: Iterable[PositionState], *,
                       updated_symbols: Optional[set[str]] = None) -> None:
        now = int(time.time() * 1000)
        with self._lock, self._conn:
            if updated_symbols is None:
                self._conn.execute("DELETE FROM positions WHERE account_id=?", (account_id,))
            else:
                self._conn.executemany("DELETE FROM positions WHERE account_id=? AND symbol=?",
                                       ((account_id, symbol) for symbol in updated_symbols))
            for p in positions:
                self._conn.execute("""
                    INSERT INTO positions(account_id, exchange, symbol, qty, entry_price,
                                           mark_price, leverage, margin_mode, unrealized_pnl,
                                           liquidation_price, raw_json, updated_at, position_side)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, (account_id, exchange, p.symbol, str(p.qty), str(p.entry_price),
                      None if p.mark_price is None else str(p.mark_price), str(p.leverage),
                      p.margin_mode.value,
                      None if p.unrealized_pnl is None else str(p.unrealized_pnl),
                      None if p.liquidation_price is None else str(p.liquidation_price),
                      _json(p.raw), now, p.position_side))

    def list_positions(self, account_id: Optional[str] = None) -> list[dict]:
        sql = "SELECT * FROM positions"
        args: list[Any] = []
        if account_id:
            sql += " WHERE account_id=?"
            args.append(account_id)
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [dict(row) for row in rows]

    # ---------------------------------------------------------------- account snapshots
    def record_balance(self, snapshot: AccountSnapshot) -> None:
        with self._lock:
            self._conn.execute("""
                INSERT INTO balances(account_id, exchange, mode, total_equity,
                                     wallet_balance, available_balance, used_margin,
                                     unrealized_pnl, raw_json, ts)
                VALUES(?,?,?,?,?,?,?,?,?,?)
            """, (snapshot.account_id, snapshot.exchange, snapshot.mode,
                  str(snapshot.total_equity), str(snapshot.wallet_balance),
                  str(snapshot.available_balance), str(snapshot.used_margin),
                  str(snapshot.unrealized_pnl), _json(snapshot.raw), snapshot.ts))
            self._conn.commit()

    def latest_balance(self, account_id: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM balances WHERE account_id=? ORDER BY ts DESC LIMIT 1",
                (account_id,)).fetchone()
        return dict(row) if row else None

    def list_balances(self, account_id: str, limit: int = 500) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM balances WHERE account_id=? ORDER BY ts ASC LIMIT ?",
                (account_id, int(limit))).fetchall()
        return [dict(row) for row in rows]

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO trading_meta(key, value) VALUES(?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
            self._conn.commit()

    def get_meta(self, key: str) -> Optional[str]:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM trading_meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def save_note(self, local_id: str, *, note: str = "", reason: str = "",
                  tags: Optional[list[str]] = None, screenshot: str = "") -> None:
        with self._lock:
            self._conn.execute("""
                INSERT INTO trade_notes(local_id, note, reason, tags_json, screenshot, updated_at)
                VALUES(?,?,?,?,?,?)
                ON CONFLICT(local_id) DO UPDATE SET
                  note=excluded.note, reason=excluded.reason,
                  tags_json=excluded.tags_json, screenshot=excluded.screenshot,
                  updated_at=excluded.updated_at
            """, (local_id, note, reason, _json(tags or []), screenshot,
                  int(time.time() * 1000)))
            self._conn.commit()

    def get_note(self, local_id: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM trade_notes WHERE local_id=?", (local_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["tags"] = json.loads(data.pop("tags_json") or "[]")
        return data

    def list_notes(self, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM trade_notes ORDER BY updated_at DESC LIMIT ?",
                (int(limit),)).fetchall()
        out = []
        for row in rows:
            data = dict(row)
            data["tags"] = json.loads(data.pop("tags_json") or "[]")
            out.append(data)
        return out

    def save_fill_note(self, exchange_fill_id: str, *, note: str = "",
                       tags: Optional[list[str]] = None) -> None:
        with self._lock:
            self._conn.execute("""
                INSERT INTO fill_notes(exchange_fill_id, note, tags_json, updated_at)
                VALUES(?,?,?,?)
                ON CONFLICT(exchange_fill_id) DO UPDATE SET
                  note=excluded.note, tags_json=excluded.tags_json,
                  updated_at=excluded.updated_at
            """, (exchange_fill_id, note, _json(tags or []),
                  int(time.time() * 1000)))
            self._conn.commit()

    def get_fill_note(self, exchange_fill_id: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM fill_notes WHERE exchange_fill_id=?",
                (exchange_fill_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["tags"] = json.loads(data.pop("tags_json") or "[]")
        return data

    def list_fill_notes(self, limit: int = 500) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM fill_notes ORDER BY updated_at DESC LIMIT ?",
                (int(limit),)).fetchall()
        out = []
        for row in rows:
            data = dict(row)
            data["tags"] = json.loads(data.pop("tags_json") or "[]")
            out.append(data)
        return out

    def save_conditional(self, row: dict) -> None:
        with self._lock:
            self._conn.execute("""
                INSERT INTO conditional_orders(id, account_id, symbol, side, qty,
                    trigger_price, trigger_direction, order_type, limit_price,
                    reduce_only, status, linked_local_id, error, created_at, triggered_at,
                    native, algo_id, kind, callback_ratio)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                  status=excluded.status, linked_local_id=excluded.linked_local_id,
                  error=excluded.error, triggered_at=excluded.triggered_at,
                  algo_id=excluded.algo_id, native=excluded.native
            """, (row["id"], row["account_id"], row["symbol"], row["side"], str(row["qty"]),
                  str(row["trigger_price"]), row["trigger_direction"], row["order_type"],
                  None if row.get("limit_price") in (None, "") else str(row["limit_price"]),
                  int(bool(row.get("reduce_only"))), row["status"],
                  row.get("linked_local_id"), row.get("error", ""),
                  int(row["created_at"]), row.get("triggered_at"),
                  int(bool(row.get("native"))), row.get("algo_id"),
                  row.get("kind", "local"), row.get("callback_ratio")))
            self._conn.commit()

    def list_conditionals(self, *, account_id: Optional[str] = None,
                          statuses: Optional[list[str]] = None) -> list[dict]:
        clauses, args = [], []
        if account_id:
            clauses.append("account_id=?")
            args.append(account_id)
        if statuses:
            clauses.append("status IN (" + ",".join("?" for _ in statuses) + ")")
            args.extend(statuses)
        sql = "SELECT * FROM conditional_orders"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC"
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [dict(row) for row in rows]

    def get_conditional(self, cid: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM conditional_orders WHERE id=?", (cid,)).fetchone()
        return dict(row) if row else None

    def update_conditional(self, cid: str, **fields) -> None:
        if not fields:
            return
        allowed = {"status", "linked_local_id", "error", "triggered_at",
                   "algo_id", "native"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        sets = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            self._conn.execute(
                f"UPDATE conditional_orders SET {sets} WHERE id=?",
                (*[fields[k] for k in fields], cid))
            self._conn.commit()

    # ---------------------------------------------------------------- risk/audit
    def record_risk_event(self, account_id: str, symbol: str, allowed: bool,
                          rule: str, detail: str = "", payload: Optional[dict] = None) -> None:
        with self._lock:
            self._conn.execute("""
                INSERT INTO risk_events(account_id, symbol, allowed, rule, detail,
                                        payload_json, ts)
                VALUES(?,?,?,?,?,?,?)
            """, (account_id, symbol, int(allowed), rule, detail, _json(payload or {}),
                  int(time.time() * 1000)))
            self._conn.commit()

    def record_audit(self, action: str, *, target: str = "", detail: str = "",
                     actor: str = "system", payload: Optional[dict] = None) -> None:
        with self._lock:
            self._conn.execute("""
                INSERT INTO audit_log(actor, action, target, detail, payload_json, ts)
                VALUES(?,?,?,?,?,?)
            """, (actor, action, target, detail, _json(payload or {}),
                  int(time.time() * 1000)))
            self._conn.commit()

    def list_audit(self, limit: int = 200, action: str = "") -> list[dict]:
        sql = "SELECT * FROM audit_log"
        args: list[Any] = []
        if action:
            sql += " WHERE action LIKE ?"
            args.append(f"{action}%")
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [dict(row) for row in rows]

    def list_risk_events(self, account_id: Optional[str] = None,
                          limit: int = 200) -> list[dict]:
        sql = "SELECT * FROM risk_events"
        args: list[Any] = []
        if account_id:
            sql += " WHERE account_id=?"
            args.append(account_id)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        return [dict(row) for row in rows]

    def health(self) -> dict:
        with self._lock:
            counts = {}
            for table in ("accounts", "orders", "fills", "positions",
                          "order_events", "risk_events", "balances", "audit_log"):
                counts[table] = self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            version = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
        return {"path": str(self.path), "schema_version": version,
                "counts": counts, "ok": True}

    def close(self) -> None:
        with self._lock:
            self._conn.close()
