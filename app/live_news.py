"""1ms.news WebSocket 实时新闻。

Key 只保存在后端（~/.config/finpulse/1ms_key 或 FINPULSE_1MS_KEY 环境变量），不会下发给浏览器。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import random
import ssl
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Optional

import certifi
import httpx
import websockets

from .paths import data_dir, env

log = logging.getLogger(__name__)

API_BASE = "https://api.1ms.news"
WS_URL = "wss://api.1ms.news/v1/ws"
KEY_FILE = data_dir() / "1ms_key"
STATE_FILE = data_dir() / "1ms_last_id"
EQN_API = "https://api.eqn.news/public/v1"
EQN_WS = "wss://api.eqn.news/public/ws"

# 启动后只广播"发布时刻 >= 启动基线"的新闻，避免开机/重连时把历史或
# 离线积压（预加载失败时 ids 为空）全部推给 Telegram。留 60s 容差应对时钟偏差。
STARTUP_GRACE_MS = 60_000


def _spawn_broadcast(tasks: set[asyncio.Task], coro) -> None:
    """登记 fire-and-forget 广播任务：完成即移除，异常被消费，shutdown 可取消。"""
    task = asyncio.create_task(coro)
    tasks.add(task)

    def _done(done: asyncio.Task) -> None:
        tasks.discard(done)
        if not done.cancelled():
            exc = done.exception()
            if exc is not None:
                log.debug("资讯广播失败: %s", exc)

    task.add_done_callback(_done)


async def _cancel_broadcasts(tasks: set[asyncio.Task]) -> None:
    """停止时取消并等待全部在途广播，避免 loop 关闭后残留 pending task。"""
    pending = tuple(tasks)
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


def _after_start(item: dict[str, Any], baseline_ms: int) -> bool:
    if baseline_ms <= 0:
        return True
    try:
        ts = int(item.get("ts") or 0)
    except (TypeError, ValueError):
        ts = 0
    if ts <= 0:
        return True
    return ts >= baseline_ms


def load_key() -> str:
    return (
        env("1MS_KEY").strip()
        or os.environ.get("ONE_MS_API_KEY", "").strip()
        or (KEY_FILE.read_text(encoding="utf-8").strip() if KEY_FILE.exists() else "")
    )


def _last_id() -> Optional[int]:
    try:
        value = int(STATE_FILE.read_text(encoding="utf-8").strip())
        return value if value > 0 else None
    except Exception:  # noqa: BLE001
        return None


def _save_last_id(value: Optional[int]) -> None:
    if value is None:
        return
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(str(value) + "\n", encoding="utf-8")
        os.chmod(STATE_FILE, 0o600)
    except Exception:  # noqa: BLE001
        pass


def _parse_time_ms(value: Any) -> int:
    raw = str(value or "")
    if not raw:
        return 0
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except Exception:  # noqa: BLE001
        return 0


def _compact(item: dict[str, Any]) -> dict[str, Any]:
    source = item.get("source") or {}
    event = item.get("event") or {}
    try:
        ts = int(item.get("ts") or 0)
    except (TypeError, ValueError):
        ts = 0
    if ts <= 0:
        ts = _parse_time_ms(item.get("time"))
    return {
        "provider": "1ms",
        "id": item.get("id"),
        "ts": ts,
        "time": item.get("time") or "",
        "title": str(item.get("title") or ""),
        "summary": str(item.get("summary") or ""),
        "original": str(item.get("original") or ""),
        "category": item.get("category"),
        "tags": item.get("tags") or [],
        "sentiment": str(item.get("sentiment") or "neutral"),
        "importance": item.get("importance"),
        "symbols": item.get("symbols") or [],
        "source": {
            "id": source.get("id") if isinstance(source, dict) else "",
            "name": source.get("name") if isinstance(source, dict) else str(source or ""),
            "type": source.get("type") if isinstance(source, dict) else "",
        },
        "url": item.get("url") or "",
        "event": {
            "id": event.get("id") if isinstance(event, dict) else None,
            "sources": event.get("sources") if isinstance(event, dict) else None,
            "messages": event.get("messages") if isinstance(event, dict) else None,
        },
    }


class OneMsNews:
    def __init__(self, http: httpx.AsyncClient, broadcast: Callable[[dict], Awaitable[None]]):
        self.http = http
        self.broadcast = broadcast
        self.key = load_key()
        self.items: deque[dict[str, Any]] = deque(maxlen=200)
        self.ids: set[str] = set()
        self.last_id: Optional[int] = _last_id()
        self.connected = False
        self.last_error = ""
        self._task: Optional[asyncio.Task] = None
        self._stopping = False
        self._broadcast_tasks: set[asyncio.Task] = set()
        self.baseline_ms = 0

    def snapshot(self, limit: int = 80) -> dict[str, Any]:
        return {
            "type": "news_1ms_snapshot",
            "connected": self.connected,
            "last_error": self.last_error,
            "data": list(self.items)[:max(1, limit)],
        }

    async def start(self) -> None:
        if not self.key:
            log.warning("1ms.news 未配置 Key，实时消息停用")
            return
        self.baseline_ms = int(time.time() * 1000) - STARTUP_GRACE_MS
        await self._fetch_recent()
        # 首拉期间已连接的窗口只拿到空快照；完成后补发一次完整历史。
        # 快照类型不会被 Telegram 处理，历史消息也不会逐条重放。
        await self.broadcast(self.snapshot())
        self._task = asyncio.create_task(self._run(), name="1ms-news")
        log.info("1ms.news 实时消息已启动")

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        # 主任务取消后不会再产生新广播，再统一清理在途广播。
        await _cancel_broadcasts(self._broadcast_tasks)

    async def _fetch_recent(self) -> None:
        try:
            r = await self.http.get(
                f"{API_BASE}/v1/news",
                params={"limit": 80, "fields": "compact"},
                headers={"Authorization": f"Bearer {self.key}"},
            )
            r.raise_for_status()
            payload = r.json()
            rows = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(rows, list):
                for raw in reversed(rows):
                    self._add(raw, broadcast=False)
                log.info("1ms.news 预加载 %d 条", len(rows))
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"预加载失败: {type(exc).__name__}"
            log.warning("1ms.news 预加载失败: %s", exc)

    def _add(self, raw: dict[str, Any], broadcast: bool = True) -> None:
        if not isinstance(raw, dict):
            return
        item = _compact(raw)
        item_id = str(item.get("id") or "")
        if not item_id or item_id in self.ids:
            return
        self.ids.add(item_id)
        self.items.appendleft(item)
        if len(self.ids) > 500:
            self.ids = {str(x.get("id")) for x in self.items}
        try:
            n = int(item.get("id"))
            if self.last_id is None or n > self.last_id:
                self.last_id = n
                _save_last_id(n)
        except (TypeError, ValueError):
            pass
        if broadcast and _after_start(item, self.baseline_ms):
            _spawn_broadcast(
                self._broadcast_tasks,
                self.broadcast({"type": "news_1ms", "data": item}),
            )

    async def _run(self) -> None:
        backoff = 3
        while not self._stopping:
            try:
                ssl_context = ssl.create_default_context(cafile=certifi.where())
                async with websockets.connect(
                    WS_URL,
                    additional_headers={"Authorization": f"Bearer {self.key}"},
                    ssl=ssl_context,
                    ping_interval=20,
                    ping_timeout=20,
                    max_size=2**24,
                ) as ws:
                    self.connected = True
                    self.last_error = ""
                    backoff = 3
                    await self.broadcast({"type": "news_1ms_status", "connected": True, "last_error": ""})
                    subscribe: dict[str, Any] = {"op": "subscribe"}
                    if self.last_id:
                        subscribe["since_id"] = self.last_id
                    await ws.send(json.dumps(subscribe))
                    log.info("1ms.news 已连接")
                    async for raw in ws:
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        mtype = msg.get("type")
                        if mtype == "news":
                            self._add(msg.get("data") or {})
                        elif mtype in ("error", "auth_error"):
                            self.last_error = str(msg.get("error") or msg.get("message") or "auth error")
                            log.warning("1ms.news 服务端错误: %s", self.last_error)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"{type(exc).__name__}: {exc}"
                log.warning("1ms.news 连接异常: %s", exc)
            finally:
                if self.connected:
                    self.connected = False
                    await self.broadcast({
                        "type": "news_1ms_status",
                        "connected": False,
                        "last_error": self.last_error,
                    })
            if self._stopping:
                break
            await asyncio.sleep(backoff)
            backoff = min(30, backoff + 3)


def _eqn_time(value: Any) -> tuple[int, str]:
    raw = str(value or "")
    if not raw:
        return 0, ""
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000), raw
    except Exception:  # noqa: BLE001
        return 0, raw


def _eqn_summary(item: dict[str, Any]) -> str:
    ai = item.get("ai") or {}
    summary = ai.get("summary") or {}
    points = summary.get("points") or []
    lines = []
    for point in points:
        if isinstance(point, dict):
            text = point.get("zh") or point.get("en")
            if text:
                lines.append(str(text))
    overview = ai.get("overview") or {}
    zh = overview.get("zh") or {}
    paragraphs = zh.get("paragraphs") or []
    for paragraph in paragraphs:
        if isinstance(paragraph, dict) and paragraph.get("text"):
            lines.append(str(paragraph["text"]))
    return "\n".join(lines)


def _eqn_compact(item: dict[str, Any], ws: bool = False) -> dict[str, Any]:
    if ws:
        ts = int(item.get("timestamp") or 0) * 1000
        raw_time = ""
        title = str(item.get("news_title") or "")
        url = str(item.get("url") or "")
        digest = hashlib.sha1(f"{title}|{url}|{ts}".encode("utf-8")).hexdigest()[:10]
        no = None
        source_name = str(item.get("source_name") or "EquationNews")
        coins = item.get("coins_included") or []
        summary = ""
    else:
        ts, raw_time = _eqn_time(item.get("time"))
        no = item.get("no")
        title = str(item.get("zh") or item.get("en") or "")
        url = str(item.get("url") or "")
        digest = hashlib.sha1(f"{title}|{url}|{ts}".encode("utf-8")).hexdigest()[:10]
        source_name = str(item.get("source") or "EquationNews")
        coins = item.get("coins") or []
        summary = _eqn_summary(item)
    return {
        "provider": "eqn",
        "id": f"eqn:{no}" if no is not None else f"eqn:ws:{digest}",
        "ts": ts,
        "time": raw_time if not ws else "",
        "title": title,
        "summary": summary,
        "original": "" if ws else str(item.get("body") or ""),
        "category": (item.get("channels") or [None])[0] if isinstance(item.get("channels"), list) else None,
        "tags": [],
        "sentiment": "neutral",
        "importance": None,
        "symbols": [str(x) for x in coins if x],
        "source": {"id": "eqn", "name": source_name, "type": "eqn"},
        "url": url,
        "event": None,
        "_dedupe": f"{title.strip().lower()}|{ts // 300000}",
    }


class EqnNews:
    """EquationNews 公开 WebSocket（无 Key）+ REST 预加载。"""

    def __init__(self, http: httpx.AsyncClient, broadcast: Callable[[dict], Awaitable[None]]):
        self.http = http
        self.broadcast = broadcast
        self.items: deque[dict[str, Any]] = deque(maxlen=200)
        self.ids: set[str] = set()
        self.dedupe: set[str] = set()
        self.connected = False
        self.last_error = ""
        self._task: Optional[asyncio.Task] = None
        self._poll_task: Optional[asyncio.Task] = None
        self._stopping = False
        self._broadcast_tasks: set[asyncio.Task] = set()
        self.baseline_ms = 0

    def snapshot(self, limit: int = 60) -> dict[str, Any]:
        return {
            "type": "news_eqn_snapshot",
            "connected": self.connected,
            "last_error": self.last_error,
            "data": list(self.items)[:max(1, limit)],
        }

    async def start(self) -> None:
        self.baseline_ms = int(time.time() * 1000) - STARTUP_GRACE_MS
        await self._fetch_recent()
        await self.broadcast(self.snapshot())
        self._task = asyncio.create_task(self._run(), name="eqn-news-ws")
        self._poll_task = asyncio.create_task(self._poll(), name="eqn-news-poll")
        log.info("EquationNews 实时消息已启动")

    async def stop(self) -> None:
        self._stopping = True
        for task in (self._task, self._poll_task):
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        self._task = None
        self._poll_task = None
        # 主任务/轮询任务取消后不会再产生新广播，再统一清理在途广播。
        await _cancel_broadcasts(self._broadcast_tasks)

    async def _poll(self) -> None:
        """WS 只推主频道；价格异动/公告等频道靠 REST 每 2 秒补齐。"""
        await asyncio.sleep(2)
        while not self._stopping:
            try:
                r = await self.http.get(f"{EQN_API}/news", params={"channel": "all", "limit": 50})
                r.raise_for_status()
                rows = (r.json() or {}).get("items")
                if isinstance(rows, list):
                    # 旧的在前，保持和新消息一致的入队顺序
                    for raw in reversed(rows):
                        self._add(_eqn_compact(raw))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("EquationNews REST 轮询失败: %s", exc)
            await asyncio.sleep(2)

    async def _fetch_recent(self) -> None:
        try:
            r = await self.http.get(f"{EQN_API}/news", params={"limit": 50})
            r.raise_for_status()
            rows = (r.json() or {}).get("items")
            if isinstance(rows, list):
                for raw in reversed(rows):
                    self._add(_eqn_compact(raw), broadcast=False)
                log.info("EquationNews 预加载 %d 条", len(rows))
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"预加载失败: {type(exc).__name__}"
            log.warning("EquationNews 预加载失败: %s", exc)

    def _add(self, item: dict[str, Any], broadcast: bool = True) -> None:
        item_id = str(item.get("id") or "")
        dedupe = str(item.get("_dedupe") or "")
        if not item_id or item_id in self.ids or (dedupe and dedupe in self.dedupe):
            return
        item.pop("_dedupe", None)
        if dedupe:
            self.dedupe.add(dedupe)
            if len(self.dedupe) > 600:
                self.dedupe.clear()
        self.ids.add(item_id)
        self.items.appendleft(item)
        if broadcast and _after_start(item, self.baseline_ms):
            _spawn_broadcast(
                self._broadcast_tasks,
                self.broadcast({"type": "news_eqn", "data": item}),
            )

    async def _ping(self, ws) -> None:
        while True:
            await asyncio.sleep(30)
            await ws.send("ping")

    async def _run(self) -> None:
        backoff = 1.0
        ssl_context = ssl.create_default_context(cafile=certifi.where())
        while not self._stopping:
            ping_task: Optional[asyncio.Task] = None
            try:
                async with websockets.connect(
                    EQN_WS,
                    ssl=ssl_context,
                    ping_interval=None,
                    ping_timeout=None,
                    max_size=2**24,
                ) as ws:
                    self.connected = True
                    self.last_error = ""
                    await self.broadcast({"type": "news_eqn_status", "connected": True, "last_error": ""})
                    log.info("EquationNews 已连接")
                    ping_task = asyncio.create_task(self._ping(ws))
                    async for raw in ws:
                        if raw == "pong":
                            continue
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(msg, dict) and msg.get("news_title"):
                            self._add(_eqn_compact(msg, ws=True))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"{type(exc).__name__}: {exc}"
                log.warning("EquationNews 连接异常: %s", exc)
            finally:
                if ping_task is not None:
                    ping_task.cancel()
                    await asyncio.gather(ping_task, return_exceptions=True)
                if self.connected:
                    self.connected = False
                    await self.broadcast({
                        "type": "news_eqn_status",
                        "connected": False,
                        "last_error": self.last_error,
                    })
            if self._stopping:
                break
            await asyncio.sleep(backoff + random.random())
            backoff = min(30.0, backoff * 2)
