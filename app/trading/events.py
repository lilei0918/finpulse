"""Small asyncio event bus used by the trading subsystem."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)


def _log_listener_failure(task: asyncio.Task) -> None:
    """异步订阅者的异常必须落日志，否则只会被 GC 静默吞掉。"""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        log.warning("trading async event listener failed: %s", exc)


@dataclass
class TradingEvent:
    type: str
    payload: dict[str, Any]
    ts: int = field(default_factory=lambda: int(time.time() * 1000))


class EventBus:
    def __init__(self, queue_size: int = 1000) -> None:
        self._subscribers: list[Callable[[TradingEvent], Any]] = []
        self._queue: Optional[asyncio.Queue[TradingEvent]] = None
        self._task: Optional[asyncio.Task] = None
        self.queue_size = queue_size
        self.dropped = 0

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._queue = asyncio.Queue(maxsize=self.queue_size)
        self._task = asyncio.create_task(self._run(), name="trading-event-bus")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._queue = None

    def subscribe(self, callback: Callable[[TradingEvent], Any]) -> None:
        self._subscribers.append(callback)

    def unsubscribe(self, callback: Callable[[TradingEvent], Any]) -> None:
        try:
            self._subscribers.remove(callback)
        except ValueError:
            pass

    def publish(self, event: TradingEvent) -> None:
        if self._queue is None:
            # Direct dispatch keeps unit tests and synchronous reconciliation usable.
            for callback in tuple(self._subscribers):
                self._dispatch(callback, event)
            return
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            self.dropped += 1
            log.warning("trading event bus full; dropped %s", event.type)

    async def _run(self) -> None:
        assert self._queue is not None
        while True:
            event = await self._queue.get()
            for callback in tuple(self._subscribers):
                self._dispatch(callback, event)
            self._queue.task_done()

    def _dispatch(self, callback: Callable[[TradingEvent], Any], event: TradingEvent) -> None:
        try:
            result = callback(event)
            if asyncio.iscoroutine(result):
                # 异步订阅者不能裸 create_task：协程里抛的异常没人 await，
                # 只会留下 "Task exception was never retrieved"，事件链静默死掉。
                task = asyncio.create_task(result)
                task.add_done_callback(_log_listener_failure)
        except Exception as exc:  # noqa: BLE001 - one bad listener must not stop others
            log.warning("trading event listener failed: %s", exc)

    def stats(self) -> dict:
        return {"subscribers": len(self._subscribers),
                "queue_size": self._queue.qsize() if self._queue else 0,
                "dropped": self.dropped}
