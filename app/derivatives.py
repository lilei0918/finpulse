"""永续合约资金面数据：本地采集与存储。

覆盖：
- OI 历史（交易所只保留 30 天，超出部分必须本地积累）
- 资金费率历史（结算点）
- 强平事件（无历史接口，只能从本地开始积累，必须带 coverage_start）

原则：
- 缺失值存 NULL，不写 0。
- 强平只统计「本地观测到的」，对外必须标明覆盖范围。
- 写入批量提交，禁止逐条 commit。
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

from .paths import cache_dir, env
from .sources.binance_ws import BinanceWSConnection, ConnState

log = logging.getLogger(__name__)

DB_FILE = "derivatives.db"
OI_RETENTION_DAYS = 365
LIQUIDATION_RETENTION_DAYS = 365
FUNDING_RETENTION_DAYS = 3650

REST_BASE = "https://fapi.binance.com"
WS_MARKET = "wss://fstream.binance.com/market/stream"

SCHEMA = """
CREATE TABLE IF NOT EXISTS oi_history (
    symbol TEXT NOT NULL,
    ts INTEGER NOT NULL,
    oi REAL NOT NULL,
    oi_value REAL,
    source TEXT NOT NULL DEFAULT 'binance-fapi',
    PRIMARY KEY (symbol, ts)
);
CREATE INDEX IF NOT EXISTS idx_oi_symbol_ts ON oi_history(symbol, ts);

CREATE TABLE IF NOT EXISTS funding_history (
    symbol TEXT NOT NULL,
    funding_time INTEGER NOT NULL,
    rate REAL NOT NULL,
    mark_price REAL,
    PRIMARY KEY (symbol, funding_time)
);

CREATE TABLE IF NOT EXISTS liquidations (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    ts INTEGER NOT NULL,
    side TEXT NOT NULL,
    price REAL NOT NULL,
    qty REAL NOT NULL,
    notional REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_liq_symbol_ts ON liquidations(symbol, ts);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class DerivativeStore:
    """SQLite 存储（WAL，批量提交）。"""

    def __init__(self, path: Optional[Path] = None) -> None:
        if path is not None:
            target = Path(path)
        else:
            override = env("DERIVATIVES_DB")
            target = Path(override).expanduser() if override else (cache_dir() / DB_FILE)
        self.path = target
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    # ---------------------------------------------------------------- OI

    def record_oi(self, symbol: str, rows: list[tuple[int, float, Optional[float]]]) -> int:
        """rows = [(ts, oi, oi_value)]，INSERT OR REPLACE。"""
        if not rows:
            return 0
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO oi_history(symbol, ts, oi, oi_value) VALUES (?,?,?,?)",
                [(symbol, ts, oi, value) for ts, oi, value in rows],
            )
            self._conn.commit()
        return len(rows)

    def oi_series(self, symbol: str, since_ms: int = 0, limit: int = 2000) -> list[dict]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT ts, oi, oi_value FROM oi_history WHERE symbol=? AND ts>=? "
                "ORDER BY ts DESC LIMIT ?",
                (symbol, since_ms, limit),
            )
            rows = cur.fetchall()
        rows.reverse()
        return [{"ts": r[0], "oi": r[1], "oi_value": r[2]} for r in rows]

    def oi_latest(self, symbol: str) -> Optional[dict]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT ts, oi, oi_value FROM oi_history WHERE symbol=? ORDER BY ts DESC LIMIT 1",
                (symbol,),
            )
            row = cur.fetchone()
        return {"ts": row[0], "oi": row[1], "oi_value": row[2]} if row else None

    # ---------------------------------------------------------------- 资金费率

    def record_funding(self, symbol: str, rows: list[tuple[int, float, Optional[float]]]) -> int:
        if not rows:
            return 0
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO funding_history(symbol, funding_time, rate, mark_price) "
                "VALUES (?,?,?,?)",
                [(symbol, t, rate, mark) for t, rate, mark in rows],
            )
            self._conn.commit()
        return len(rows)

    def funding_series(self, symbol: str, limit: int = 100) -> list[dict]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT funding_time, rate, mark_price FROM funding_history "
                "WHERE symbol=? ORDER BY funding_time DESC LIMIT ?",
                (symbol, limit),
            )
            rows = cur.fetchall()
        rows.reverse()
        return [{"ts": r[0], "rate": r[1], "mark_price": r[2]} for r in rows]

    # ---------------------------------------------------------------- 强平

    def record_liquidations(self, events: list[dict]) -> int:
        if not events:
            return 0
        # 覆盖范围从第一次观测到强平开始计，对外必须标明
        self.ensure_coverage_start(min(int(e["ts"]) for e in events))
        with self._lock:
            self._conn.executemany(
                "INSERT OR IGNORE INTO liquidations(id, symbol, ts, side, price, qty, notional) "
                "VALUES (?,?,?,?,?,?,?)",
                [
                    (e["id"], e["symbol"], e["ts"], e["side"], e["price"], e["qty"], e["notional"])
                    for e in events
                ],
            )
            self._conn.commit()
        return len(events)

    def liquidations(self, symbol: str, since_ms: int) -> list[dict]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT ts, side, price, qty, notional FROM liquidations "
                "WHERE symbol=? AND ts>=? ORDER BY ts",
                (symbol, since_ms),
            )
            rows = cur.fetchall()
        return [
            {"ts": r[0], "side": r[1], "price": r[2], "qty": r[3], "notional": r[4]}
            for r in rows
        ]

    def liquidation_stats(self, symbol: str, since_ms: int, bucket_ms: int) -> dict:
        events = self.liquidations(symbol, since_ms)
        buckets: dict[int, dict] = {}
        long_notional = 0.0
        short_notional = 0.0
        largest = 0.0
        for e in events:
            notional = float(e["notional"] or 0)
            if e["side"] == "long":
                long_notional += notional
            else:
                short_notional += notional
            largest = max(largest, notional)
            slot = e["ts"] // bucket_ms * bucket_ms
            bucket = buckets.setdefault(slot, {"ts": slot, "long": 0.0, "short": 0.0})
            bucket[e["side"]] += notional
        return {
            "symbol": symbol,
            "long_notional": round(long_notional, 2),
            "short_notional": round(short_notional, 2),
            "total_notional": round(long_notional + short_notional, 2),
            "largest_single": round(largest, 2),
            "event_count": len(events),
            "buckets": [buckets[k] for k in sorted(buckets)],
            "coverage_start": self.coverage_start(),
            "note": "仅统计本地采集到的强平推送，不等于全市场清算总额",
        }

    # ---------------------------------------------------------------- 元信息

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?,?)", (key, value)
            )
            self._conn.commit()

    def get_meta(self, key: str) -> Optional[str]:
        with self._lock:
            cur = self._conn.execute("SELECT value FROM meta WHERE key=?", (key,))
            row = cur.fetchone()
        return row[0] if row else None

    def coverage_start(self) -> Optional[int]:
        value = self.get_meta("liquidation_coverage_start")
        return int(value) if value else None

    def ensure_coverage_start(self, ts: int) -> None:
        if self.get_meta("liquidation_coverage_start") is None:
            self.set_meta("liquidation_coverage_start", str(ts))

    # ---------------------------------------------------------------- 维护

    def prune(self, now_ms: Optional[int] = None) -> dict:
        now = now_ms or int(time.time() * 1000)
        day = 86_400_000
        cut_oi = now - OI_RETENTION_DAYS * day
        cut_liq = now - LIQUIDATION_RETENTION_DAYS * day
        cut_funding = now - FUNDING_RETENTION_DAYS * day
        with self._lock:
            oi = self._conn.execute("DELETE FROM oi_history WHERE ts < ?", (cut_oi,)).rowcount
            liq = self._conn.execute("DELETE FROM liquidations WHERE ts < ?", (cut_liq,)).rowcount
            fund = self._conn.execute(
                "DELETE FROM funding_history WHERE funding_time < ?", (cut_funding,)
            ).rowcount
            self._conn.commit()
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return {"oi_deleted": oi, "liquidations_deleted": liq, "funding_deleted": fund}

    def stats(self) -> dict:
        with self._lock:
            def count(table: str) -> int:
                return self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

            # 注意：这里不能调用 self.coverage_start()，它会再次获取同一把非重入锁。
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key=?", ("liquidation_coverage_start",)
            ).fetchone()
            coverage = int(row[0]) if row and row[0] else None
            size = self.path.stat().st_size if self.path.exists() else 0
            return {
                "path": str(self.path),
                "size_mb": round(size / 1024 / 1024, 2),
                "oi_rows": count("oi_history"),
                "funding_rows": count("funding_history"),
                "liquidation_rows": count("liquidations"),
                "coverage_start": coverage,
            }

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class DerivativeCollector:
    """后台采集器：OI / 资金费率 / 强平。"""

    def __init__(
        self,
        store: DerivativeStore,
        client,
        symbols: list[str],
        oi_interval_s: int = 300,
        funding_interval_s: int = 900,
        enable_liquidation: bool = True,
        gateway=None,
        collect_oi: bool = True,
        collect_funding: bool = True,
    ) -> None:
        self.store = store
        self.gateway = gateway
        self.client = client
        self.symbols = list(dict.fromkeys(symbols))
        self.oi_interval_s = oi_interval_s
        self.funding_interval_s = funding_interval_s
        self.enable_liquidation = enable_liquidation
        self.collect_oi = collect_oi
        self.collect_funding = collect_funding
        self._tasks: list[asyncio.Task] = []
        self._ws: Optional[BinanceWSConnection] = None
        self.liq_state = ConnState()
        self.oi_writes = 0
        self.funding_writes = 0
        self.liquidation_writes = 0
        self.last_error: Optional[str] = None
        # 强平事件先入内存队列，由后台任务批量落库；WS 回调禁止同步写 SQLite。
        self._liq_buffer: list[dict] = []
        self._liq_flush_task: Optional[asyncio.Task] = None
        self._maint_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        if not self.symbols:
            log.info("[derivatives] 无可采集标的，跳过")
            return
        if self.collect_oi:
            self._tasks.append(asyncio.create_task(self._oi_loop(), name="deriv-oi"))
        if self.collect_funding:
            self._tasks.append(asyncio.create_task(
                self._funding_loop(), name="deriv-funding"))
        if self.enable_liquidation:
            self._liq_flush_task = asyncio.create_task(
                self._liq_flush_loop(), name="deriv-liq-flush")
            self._maint_task = asyncio.create_task(
                self._maintenance_loop(), name="deriv-maintenance")
            self._ws = BinanceWSConnection(
                label="liquidation",
                url=WS_MARKET,
                streams=["!forceOrder@arr"],
                on_data=self._on_force_order,
                state=self.liq_state,
            )
            await self._ws.start()
        log.info("[derivatives] 采集已启动：%d 个标的", len(self.symbols))

    async def stop(self) -> None:
        for task in (self._liq_flush_task, self._maint_task):
            if task is not None:
                task.cancel()
        self._liq_flush_task = None
        self._maint_task = None
        if self._ws is not None:
            await self._ws.stop()
            self._ws = None
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks.clear()

    # ---------------------------------------------------------------- OI

    # ------------------------------------------------------------ 强平落库

    async def _flush_liquidations(self) -> int:
        if not self._liq_buffer:
            return 0
        batch = self._liq_buffer[:]
        self._liq_buffer.clear()
        try:
            written = await asyncio.to_thread(self.store.record_liquidations, batch)
        except Exception as exc:  # noqa: BLE001 - 落库失败不影响实时流
            log.warning("[derivatives] 强平落库失败 %d 条: %r", len(batch), exc)
            return 0
        self.liquidation_writes += written
        return written

    async def _liq_flush_loop(self) -> None:
        """每 2 秒或积攒 100 条批量落库，避免高波动时按事件同步 commit。"""
        while True:
            try:
                await asyncio.sleep(2.0)
                await self._flush_liquidations()
            except asyncio.CancelledError:
                await self._flush_liquidations()
                raise
            except Exception as exc:  # noqa: BLE001
                log.debug("[derivatives] 强平批量落库异常: %r", exc)

    async def _maintenance_loop(self) -> None:
        """按保留策略清理衍生品历史（OI/强平 365 天、费率 730 天）。"""
        while True:
            try:
                await asyncio.sleep(3600)
                result = await asyncio.to_thread(self.store.prune)
                if any(result.values()):
                    log.info("[derivatives] 保留策略清理: %s", result)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("[derivatives] 保留策略清理失败: %r", exc)

    async def _oi_loop(self) -> None:
        await self._backfill_oi()
        while True:
            try:
                await self._poll_oi()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"oi: {exc!r}"
                log.warning("[derivatives] OI 轮询失败: %r", exc)
            await asyncio.sleep(self.oi_interval_s)

    async def _backfill_oi(self) -> None:
        """启动时回补最近 30 天（官方上限 500 条 × 5m ≈ 41 小时）。"""
        for symbol in self.symbols:
            try:
                rows = await self._fetch_oi_hist(symbol, limit=500)
                if rows:
                    self.oi_writes += self.store.record_oi(symbol, rows)
            except Exception as exc:  # noqa: BLE001
                log.debug("[derivatives] OI 回补失败 %s: %r", symbol, exc)
            await asyncio.sleep(0.15)

    async def _poll_oi(self) -> None:
        for symbol in self.symbols:
            rows = await self._fetch_oi_hist(symbol, limit=2)
            if rows:
                self.oi_writes += self.store.record_oi(symbol, rows)
            await asyncio.sleep(0.1)

    async def _fetch_oi_hist(self, symbol: str, limit: int = 2) -> list[tuple[int, float, Optional[float]]]:
        params = {"symbol": symbol, "period": "5m", "limit": limit}
        if self.gateway is not None:
            r = await self.gateway.get(
                f"{REST_BASE}/futures/data/openInterestHist",
                params=params, scope="futures_data", timeout=10)
        else:
            r = await self.client.get(
                f"{REST_BASE}/futures/data/openInterestHist",
                params=params, timeout=10)
        if r.status_code in (418, 429, 451):
            raise RuntimeError(f"rate limited: {r.status_code}")
        r.raise_for_status()
        data = r.json()
        out: list[tuple[int, float, Optional[float]]] = []
        for item in data or []:
            try:
                ts = int(item["timestamp"])
                oi = float(item["sumOpenInterest"])
            except (KeyError, TypeError, ValueError):
                continue
            value = item.get("sumOpenInterestValue")
            out.append((ts, oi, float(value) if value not in (None, "") else None))
        return out

    # ---------------------------------------------------------------- 资金费率

    async def _funding_loop(self) -> None:
        while True:
            try:
                await self._poll_funding()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"funding: {exc!r}"
                log.warning("[derivatives] 资金费率轮询失败: %r", exc)
            await asyncio.sleep(self.funding_interval_s)

    async def _poll_funding(self) -> None:
        for symbol in self.symbols:
            try:
                params = {"symbol": symbol, "limit": 2}
                if self.gateway is not None:
                    r = await self.gateway.get(
                        f"{REST_BASE}/fapi/v1/fundingRate",
                        params=params, scope="futures", timeout=10)
                else:
                    r = await self.client.get(
                        f"{REST_BASE}/fapi/v1/fundingRate",
                        params=params, timeout=10)
                if r.status_code in (418, 429, 451):
                    return
                r.raise_for_status()
                rows = []
                for item in r.json() or []:
                    try:
                        rows.append((
                            int(item["fundingTime"]),
                            float(item["fundingRate"]),
                            float(item["markPrice"]) if item.get("markPrice") else None,
                        ))
                    except (KeyError, TypeError, ValueError):
                        continue
                if rows:
                    self.funding_writes += self.store.record_funding(symbol, rows)
            except Exception as exc:  # noqa: BLE001
                log.debug("[derivatives] funding %s 失败: %r", symbol, exc)
            await asyncio.sleep(0.12)

    # ---------------------------------------------------------------- 强平

    async def _on_force_order(self, data: dict) -> None:
        if data.get("e") != "forceOrder":
            return
        order = data.get("o") or {}
        symbol = order.get("s")
        if symbol not in self.symbols:
            return
        try:
            price = float(order["p"])
            qty = float(order["q"])
        except (KeyError, TypeError, ValueError):
            return
        ts = int(order.get("T") or data.get("E") or time.time() * 1000)
        # 币安：S=SELL 表示多单被强平；S=BUY 表示空单被强平
        side = "long" if order.get("S") == "SELL" else "short"
        event = {
            "id": f"{symbol}:{ts}:{order.get('q', '')}:{price}",
            "symbol": symbol,
            "ts": ts,
            "side": side,
            "price": price,
            "qty": qty,
            "notional": price * qty,
        }
        # 只入队，不在 WS 协程里同步读 meta / 写 SQLite。
        self._liq_buffer.append(event)
        if len(self._liq_buffer) >= 100:
            try:
                self.liquidation_writes += await self._flush_liquidations()
            except Exception as exc:  # noqa: BLE001
                log.debug("[derivatives] 强平即时落库失败: %r", exc)

    # ---------------------------------------------------------------- 状态

    def stats(self) -> dict:
        return {
            "symbols": len(self.symbols),
            "collect_oi": self.collect_oi,
            "collect_funding": self.collect_funding,
            "oi_writes": self.oi_writes,
            "funding_writes": self.funding_writes,
            "liquidation_writes": self.liquidation_writes,
            "liquidation_connected": self.liq_state.connected,
            "liquidation_messages": self.liq_state.msg_count,
            "last_error": self.last_error,
            "store": self.store.stats(),
        }


def parse_force_order(data: dict) -> Optional[dict]:
    """把币安强平推送解析成统一事件（供测试直接调用）。"""
    if data.get("e") != "forceOrder":
        return None
    order = data.get("o") or {}
    try:
        price = float(order["p"])
        qty = float(order["q"])
        symbol = str(order["s"])
    except (KeyError, TypeError, ValueError):
        return None
    ts = int(order.get("T") or data.get("E") or 0)
    side = "long" if order.get("S") == "SELL" else "short"
    return {
        "id": f"{symbol}:{ts}:{order.get('q', '')}:{price}",
        "symbol": symbol,
        "ts": ts,
        "side": side,
        "price": price,
        "qty": qty,
        "notional": price * qty,
    }


def dumps(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False)
