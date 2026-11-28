"""本地资讯库：SQLite + 共享 JSONL 归档导入。

默认位置：``/run/media/lilei/DATATB/TradingNews``（可用 ``TBOARD_NEWS_DIR`` 覆盖）。
- 增量导入同目录 ``archive/*.jsonl``（trading-news-hub / newsboard 的共享归档）。
- 新抓取的资讯写入 ``tboard_news.db``，按 symbol 建立索引。
- 只保留最近 ``RETENTION_DAYS`` 天，查询窗口默认 200 天。
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Iterable

from ..paths import cache_dir, news_dir
from .feeds import NewsItem
from .symbols import match

log = logging.getLogger(__name__)

RETENTION_DAYS = 400
MATCHER_VERSION = "2026-11-26.2"
DEFAULT_DIR = news_dir()
LOCAL_FALLBACK_DIR = cache_dir() / "TradingNews"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
# 参考项目 newsboard 的历史缓存（只读导入；文件不存在时自动跳过）
LEGACY_CACHES: tuple[Path, ...] = (
    Path.home() / ".local" / "share" / "newsboard" / "news_cache.json",
    PROJECT_ROOT.parent / "newsboard" / "data" / "news_cache.json",
)


def _resolve_paths() -> tuple[Path, Path]:
    base = Path(os.environ.get("TBOARD_NEWS_DIR") or DEFAULT_DIR)
    db = Path(os.environ.get("TBOARD_NEWS_DB") or (base / "tboard_news.db"))
    archive = Path(os.environ.get("TBOARD_NEWS_ARCHIVE") or (base / "archive"))
    try:
        base.mkdir(parents=True, exist_ok=True)
        archive.mkdir(parents=True, exist_ok=True)
        return db, archive
    except OSError as exc:
        log.warning("资讯目录不可写 (%s): %s；改用本地回退目录", base, exc)
        base = LOCAL_FALLBACK_DIR
        base.mkdir(parents=True, exist_ok=True)
        (base / "archive").mkdir(parents=True, exist_ok=True)
        return base / "tboard_news.db", base / "archive"


class NewsStore:
    def __init__(self, db_path: Path | None = None, archive_dir: Path | None = None) -> None:
        resolved_db, resolved_archive = _resolve_paths()
        self.db_path = Path(db_path) if db_path else resolved_db
        self.archive_dir = Path(archive_dir) if archive_dir else resolved_archive
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.conn = sqlite3.connect(
            str(self.db_path), timeout=10, check_same_thread=False,
        )
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.execute("PRAGMA journal_mode=DELETE")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA busy_timeout=10000")
            self._create_schema()

    # ---------------------------------------------------------------- schema
    def _create_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS news (
                id           TEXT PRIMARY KEY,
                title        TEXT NOT NULL,
                summary      TEXT NOT NULL DEFAULT '',
                url          TEXT NOT NULL DEFAULT '',
                source       TEXT NOT NULL DEFAULT '',
                source_id    TEXT NOT NULL DEFAULT '',
                category     TEXT NOT NULL DEFAULT '',
                lang         TEXT NOT NULL DEFAULT 'en',
                tier         TEXT NOT NULL DEFAULT 'normal',
                published_at INTEGER NOT NULL,
                fetched_at   INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_news_published ON news(published_at DESC);
            CREATE TABLE IF NOT EXISTS news_symbols (
                news_id  TEXT NOT NULL,
                symbol   TEXT NOT NULL,
                in_title INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (news_id, symbol)
            );
            CREATE INDEX IF NOT EXISTS idx_news_symbols_symbol
                ON news_symbols(symbol, news_id);
            CREATE TABLE IF NOT EXISTS meta (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        cols = [r[1] for r in self.conn.execute("PRAGMA table_info(news_symbols)")]
        if "in_title" not in cols:
            self.conn.execute(
                "ALTER TABLE news_symbols ADD COLUMN in_title INTEGER NOT NULL DEFAULT 0"
            )
        self.conn.commit()

    # ---------------------------------------------------------------- write
    def add_items(self, items: Iterable[NewsItem]) -> int:
        """写入一批资讯；返回新增条数（重复 id 自动忽略）。"""
        rows: list[tuple] = []
        links: list[tuple[str, str, int]] = []
        now = int(time.time())
        for it in items:
            if not it.id or not it.title or not it.published_at:
                continue
            ts = int(it.published_at)
            if ts < now - RETENTION_DAYS * 86400:
                continue
            rows.append((it.id, it.title, it.summary, it.url, it.source,
                         it.source_id, it.category, it.lang, it.tier, ts, now))
            title_hits = set(match(it.title))
            for sym in match(it.title + " " + it.summary):
                links.append((it.id, sym, 1 if sym in title_hits else 0))
        if not rows:
            return 0
        with self._lock:
            try:
                ids = list({row[0] for row in rows})
                existing: set[str] = set()
                for i in range(0, len(ids), 500):
                    chunk = ids[i:i + 500]
                    placeholders = ",".join("?" for _ in chunk)
                    existing.update(
                        r[0] for r in self.conn.execute(
                            f"SELECT id FROM news WHERE id IN ({placeholders})", chunk
                        )
                    )
                inserted = len(ids) - len(existing)
                self.conn.execute("BEGIN")
                for row in rows:
                    self.conn.execute(
                        """
                        INSERT INTO news
                            (id, title, summary, url, source, source_id,
                             category, lang, tier, published_at, fetched_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            title=excluded.title,
                            summary=excluded.summary,
                            url=excluded.url,
                            published_at=excluded.published_at,
                            fetched_at=excluded.fetched_at
                        """,
                        row,
                    )
                for nid, sym, in_title in links:
                    self.conn.execute(
                        "INSERT INTO news_symbols (news_id, symbol, in_title) "
                        "VALUES (?, ?, ?) "
                        "ON CONFLICT(news_id, symbol) DO UPDATE SET in_title=excluded.in_title",
                        (nid, sym, in_title),
                    )
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
        return inserted

    def prune(self, days: int = RETENTION_DAYS) -> int:
        cutoff = int(time.time()) - days * 86400
        with self._lock:
            cur = self.conn.execute("DELETE FROM news WHERE published_at < ?", (cutoff,))
            self.conn.execute(
                "DELETE FROM news_symbols WHERE news_id NOT IN (SELECT id FROM news)"
            )
            self.conn.commit()
        return cur.rowcount

    # ---------------------------------------------------------------- archive
    def import_archive(self, force: bool = False) -> dict[str, int]:
        """增量导入归档 JSONL + newsboard 历史缓存。"""
        stats = {"files": 0, "items": 0, "skipped": 0,
                 "cache_files": 0, "cache_items": 0}
        self._ensure_symbol_index()
        self._ensure_watchlist_index()
        if self.archive_dir.exists():
            for path in sorted(self.archive_dir.glob("*.jsonl")):
                try:
                    st = path.stat()
                except OSError:
                    continue
                state_key = f"archive:{path.name}"
                state_val = f"{st.st_mtime_ns}:{st.st_size}"
                if not force and self._get_meta(state_key) == state_val:
                    continue
                items = self._read_archive_file(path)
                stats["files"] += 1
                stats["items"] += len(items)
                added = self.add_items(items)
                with self._lock:
                    self.conn.execute(
                        "INSERT INTO meta (key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (state_key, state_val),
                    )
                    self.conn.commit()
                log.info("资讯归档导入 %s: %d 条（新增 %d）", path.name, len(items), added)
        self._import_legacy_caches(stats, force)
        return stats

    def _import_legacy_caches(self, stats: dict[str, int], force: bool) -> None:
        seen_paths: set[Path] = set()
        for path in LEGACY_CACHES:
            try:
                resolved = path.resolve()
            except OSError:
                continue
            if resolved in seen_paths or not resolved.exists():
                continue
            seen_paths.add(resolved)
            try:
                st = resolved.stat()
            except OSError:
                continue
            state_key = f"cache:{resolved}"
            state_val = f"{st.st_mtime_ns}:{st.st_size}"
            if not force and self._get_meta(state_key) == state_val:
                continue
            items = self._read_newsboard_cache(resolved)
            stats["cache_files"] += 1
            stats["cache_items"] += len(items)
            added = self.add_items(items)
            with self._lock:
                self.conn.execute(
                    "INSERT INTO meta (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (state_key, state_val),
                )
                self.conn.commit()
            log.info("newsboard 缓存导入 %s: %d 条（新增 %d）", resolved, len(items), added)

    def _read_newsboard_cache(self, path: Path) -> list[NewsItem]:
        items: list[NewsItem] = []
        cutoff = int(time.time()) - RETENTION_DAYS * 86400
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("读取 newsboard 缓存失败 %s: %s", path, exc)
            return items
        for it in payload.get("items") or []:
            if not isinstance(it, dict):
                continue
            title = str(it.get("title") or "").strip()
            ts = int(float(it.get("ts") or 0))
            if not title or ts <= 0 or ts < cutoff:
                continue
            items.append(NewsItem(
                id=str(it.get("id") or f"nb:{ts}:{title[:40]}"),
                title=title[:300],
                summary=str(it.get("summary") or "")[:900],
                url=str(it.get("url") or ""),
                source=str(it.get("source") or ""),
                source_id=str(it.get("sourceId") or ""),
                category=str(it.get("category") or ""),
                lang=str(it.get("lang") or "en"),
                published_at=ts,
                tier=str(it.get("tier") or "normal"),
            ))
        return items

    def _read_archive_file(self, path: Path) -> list[NewsItem]:
        items: list[NewsItem] = []
        cutoff = int(time.time()) - RETENTION_DAYS * 86400
        try:
            with path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if rec.get("kind") != "board":
                        continue
                    data = rec.get("data") or {}
                    title = str(data.get("title") or "").strip()
                    ts = int(float(data.get("ts") or 0))
                    if not title or ts <= 0 or ts < cutoff:
                        continue
                    items.append(NewsItem(
                        id=str(data.get("id") or f"archive:{ts}:{title[:40]}"),
                        title=title[:300],
                        summary=str(data.get("summary") or "")[:900],
                        url=str(data.get("url") or ""),
                        source=str(data.get("source") or ""),
                        source_id=str(data.get("source_id") or ""),
                        category=str(data.get("category") or ""),
                        lang=str(data.get("lang") or "en"),
                        published_at=ts,
                        tier=str(data.get("tier") or "normal"),
                    ))
        except OSError as exc:
            log.warning("读取归档失败 %s: %s", path, exc)
        return items

    def _get_meta(self, key: str) -> str | None:
        with self._lock:
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def _ensure_symbol_index(self) -> None:
        """别名表变化后，基于已有标题/摘要重建 symbol 索引。"""
        if self._get_meta("matcher_version") == MATCHER_VERSION:
            return
        self.reindex_symbols()
        with self._lock:
            self.conn.execute(
                "INSERT INTO meta (key, value) VALUES ('matcher_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (MATCHER_VERSION,),
            )
            self.conn.commit()

    def reindex_symbols(self) -> None:
        """用当前别名表重建所有 news→symbol 关联（新增自选后调用）。"""
        with self._lock:
            rows = self.conn.execute("SELECT id, title, summary FROM news").fetchall()
            self.conn.execute("DELETE FROM news_symbols")
            for row in rows:
                title_hits = set(match(row["title"]))
                for sym in match(row["title"] + " " + row["summary"]):
                    self.conn.execute(
                        "INSERT OR IGNORE INTO news_symbols (news_id, symbol, in_title) "
                        "VALUES (?, ?, ?)",
                        (row["id"], sym, 1 if sym in title_hits else 0),
                    )
            self.conn.commit()
        log.info("资讯 symbol 索引已重建: %d 条", len(rows))

    def _ensure_watchlist_index(self) -> None:
        """自选文件变化（手动编辑/新增）后，重建一次资讯索引。"""
        try:
            from ..watchlist import path as watchlist_path
            p = watchlist_path()
            sig = f"{p.stat().st_mtime_ns}:{p.stat().st_size}" if p.exists() else "none"
        except Exception:  # noqa: BLE001
            sig = "none"
        if self._get_meta("watchlist_sig") == sig:
            return
        self.reindex_symbols()
        with self._lock:
            self.conn.execute(
                "INSERT INTO meta (key, value) VALUES ('watchlist_sig', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (sig,),
            )
            self.conn.commit()

    # ---------------------------------------------------------------- read
    def recent(self, limit: int = 50) -> list[dict]:
        """最新全局资讯（不限定 symbol），用于实时资讯栏的兜底。"""
        limit = max(1, min(int(limit), 200))
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM news ORDER BY published_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def query(self, symbol: str, days: int = 200, limit: int = 200,
              offset: int = 0, keyword: str | None = None) -> dict:
        symbol = symbol.upper()
        cutoff = int(time.time()) - max(1, min(days, 400)) * 86400
        limit = max(1, min(limit, 500))
        offset = max(0, offset)
        where = "s.symbol=? AND n.published_at >= ?"
        params: list = [symbol, cutoff]
        keyword = (keyword or "").strip()
        if keyword:
            where += " AND (n.title LIKE ? OR n.summary LIKE ?)"
            like = f"%{keyword}%"
            params.extend([like, like])
        with self._lock:
            total = self.conn.execute(
                f"SELECT COUNT(*) FROM news n JOIN news_symbols s ON n.id=s.news_id "
                f"WHERE {where}",
                params,
            ).fetchone()[0]
            rows = self.conn.execute(
                f"SELECT n.*, s.in_title FROM news n JOIN news_symbols s ON n.id=s.news_id "
                f"WHERE {where} "
                "ORDER BY s.in_title DESC, n.published_at DESC LIMIT ? OFFSET ?",
                params + [limit, offset],
            ).fetchall()
            first = self.conn.execute(
                f"SELECT MIN(n.published_at) FROM news n JOIN news_symbols s ON n.id=s.news_id "
                f"WHERE {where}",
                params,
            ).fetchone()[0]
            last = self.conn.execute(
                f"SELECT MAX(n.published_at) FROM news n JOIN news_symbols s ON n.id=s.news_id "
                f"WHERE {where}",
                params,
            ).fetchone()[0]
            active_days = self.conn.execute(
                f"SELECT COUNT(DISTINCT date(n.published_at, 'unixepoch')) "
                f"FROM news n JOIN news_symbols s ON n.id=s.news_id WHERE {where}",
                params,
            ).fetchone()[0]
        span_days = 0
        if first and last:
            span_days = max(1, round((int(last) - int(first)) / 86400) + 1)
        return {
            "symbol": symbol,
            "days": days,
            "keyword": keyword or None,
            "total": int(total),
            "offset": offset,
            "limit": limit,
            "first_published_at": first,
            "last_published_at": last,
            "active_days": int(active_days),
            "span_days": span_days,
            "items": [dict(r) for r in rows],
        }

    def coverage(self) -> dict:
        with self._lock:
            total = self.conn.execute("SELECT COUNT(*) FROM news").fetchone()[0]
            first = self.conn.execute("SELECT MIN(published_at) FROM news").fetchone()[0]
            last = self.conn.execute("SELECT MAX(published_at) FROM news").fetchone()[0]
            symbols = self.conn.execute(
                "SELECT COUNT(DISTINCT symbol) FROM news_symbols"
            ).fetchone()[0]
        return {
            "total": int(total),
            "first_published_at": first,
            "last_published_at": last,
            "symbols": int(symbols),
            "db_path": str(self.db_path),
            "archive_dir": str(self.archive_dir),
        }

    def close(self) -> None:
        with self._lock:
            self.conn.close()
