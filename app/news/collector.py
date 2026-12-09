"""资讯采集器：归档导入 + RSS/财联社轮询 + 本地 SQLite 落库。"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any

from ..paths import env
from .feeds import FEEDS, Fetcher
from .store import NewsStore

log = logging.getLogger(__name__)


class NewsCollector:
    def __init__(self, store: NewsStore, poll_seconds: int | None = None) -> None:
        self.store = store
        self.poll_seconds = int(
            poll_seconds if poll_seconds is not None
            else env("NEWS_POLL_SEC", "120")
        )
        self.poll_seconds = max(30, self.poll_seconds)
        self._task: asyncio.Task[Any] | None = None
        self._stop = asyncio.Event()
        self.feed_health: dict[str, dict[str, Any]] = {}
        self.polls = 0
        self.new_items = 0
        self.last_poll_at: str | None = None
        self.last_error: str | None = None
        self.started_at = _now()
        self.archive_stats: dict[str, int] = {}
        self._last_prune = 0.0
        self._init_done = threading.Event()
        self._init_thread: threading.Thread | None = None
        self._init_error: BaseException | None = None

    # ---------------------------------------------------------------- lifecycle
    def _init_worker(self) -> None:
        """归档导入 + 首次清理放到独立线程；shutdown 可等待它真正退出。"""
        try:
            self.archive_stats = self.store.import_archive()
            self.store.prune()
            self._last_prune = time.monotonic()
        except BaseException as exc:  # noqa: BLE001 - 交给 start() 重新抛出
            self._init_error = exc
        finally:
            self._init_done.set()

    async def start(self) -> None:
        self._init_done.clear()
        self._init_thread = threading.Thread(
            target=self._init_worker, name="tboard-news-init", daemon=True,
        )
        self._init_thread.start()
        try:
            while not self._init_done.is_set():
                await asyncio.sleep(0.02)
        except asyncio.CancelledError:
            # asyncio.to_thread 的任务取消不会终止底层线程；等它读完归档，
            # lifespan 才能安全关闭 SQLite 连接。
            await asyncio.to_thread(self._init_done.wait)
            raise
        if self._init_error is not None:
            raise self._init_error
        log.info("资讯归档导入完成: %s", self.archive_stats)
        self._task = asyncio.create_task(self._run(), name="tboard-news")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
        if self._init_thread is not None and self._init_thread.is_alive():
            await asyncio.to_thread(self._init_thread.join)

    # ------------------------------------------------------------------ loop
    async def _run(self) -> None:
        try:
            async with Fetcher() as fetcher:
                while not self._stop.is_set():
                    try:
                        results = await fetcher.fetch_all()
                        await self._ingest(results)
                        self.last_error = None
                        # 被限流的源会进入冷却；暴露出来便于健康面板观察，
                        # 避免「某个源悄悄停了」只能靠翻日志发现。
                        self.feed_cooldowns = fetcher.cooldowns()
                    except Exception as exc:  # noqa: BLE001 - 循环必须存活
                        self.last_error = f"{type(exc).__name__}: {exc}"
                        log.exception("资讯轮询异常")
                    self.polls += 1
                    self.last_poll_at = _now()
                    # 清理旧数据不必每轮都做（NOT IN 在大库上较重）：每 6 小时一次
                    if time.monotonic() - self._last_prune > 6 * 3600:
                        try:
                            await asyncio.to_thread(self.store.prune)
                            self._last_prune = time.monotonic()
                        except Exception:  # noqa: BLE001
                            log.debug("资讯库清理失败", exc_info=True)
                    try:
                        await asyncio.wait_for(self._stop.wait(), timeout=self.poll_seconds)
                    except asyncio.TimeoutError:
                        pass
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("资讯采集器退出（后续可通过重启恢复）")

    async def _ingest(self, results: dict) -> None:
        added = 0
        for feed_id, items in results.items():
            self.feed_health[feed_id] = {
                "ok": bool(items),
                "count": len(items),
                "last_poll_at": _now(),
            }
            if items:
                added += await asyncio.to_thread(self.store.add_items, items)
        self.new_items += added
        log.info("资讯轮询 #%d: %s，新增 %d 条，DB %d 条", self.polls + 1,
                 {k: len(v) for k, v in results.items()}, added,
                 self.store.coverage()["total"])

    # ------------------------------------------------------------------ status
    def status(self) -> dict:
        cov = self.store.coverage()
        return {
            "started_at": self.started_at,
            "polls": self.polls,
            "new_items": self.new_items,
            "last_poll_at": self.last_poll_at,
            "last_error": self.last_error,
            "poll_seconds": self.poll_seconds,
            "feeds": [{"id": f.id, "name": f.name} for f in FEEDS],
            "feed_health": self.feed_health,
            "feed_cooldowns": getattr(self, "feed_cooldowns", {}),
            "archive": self.archive_stats,
            **cov,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
