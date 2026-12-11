"""Telegram 推送：把 1ms / EquationNews 的全部新消息转发到指定会话。

Token / Chat ID 只保存在本机（600），不会下发前端。
"""
from __future__ import annotations

import asyncio
import time
import logging
from typing import Any, Optional

import httpx

from .live_news import load_key
from .paths import data_dir, env

log = logging.getLogger(__name__)

TOKEN_FILE = data_dir() / "telegram_bot_token"
CHAT_FILE = data_dir() / "telegram_chat_id"
API_BASE = "https://api.telegram.org"
NEWS_1MS_API = "https://api.1ms.news"
SEND_INTERVAL = 1.1
CHUNK_SIZE = 3800
# 有界队列：长跑时资讯永不停止，避免积压消息无上限占用内存。
TELEGRAM_QUEUE_MAX = 1000
# 429 最多重试 5 次（首次发送不算重试），每次等待按 retry_after 递增。
TELEGRAM_MAX_429_RETRIES = 5


def load_token() -> str:
    return env("TELEGRAM_TOKEN").strip() or (
        TOKEN_FILE.read_text(encoding="utf-8").strip() if TOKEN_FILE.exists() else ""
    )


def load_chat_id() -> str:
    return env("TELEGRAM_CHAT_ID").strip() or (
        CHAT_FILE.read_text(encoding="utf-8").strip() if CHAT_FILE.exists() else ""
    )


def _sentiment(value: str) -> str:
    return {"up": "利多", "down": "利空", "neutral": "中性"}.get(value, "中性")


def format_message(item: dict[str, Any]) -> str:
    provider = "1MS" if item.get("provider") == "1ms" else "EQN"
    ts = int(item.get("ts") or 0)
    time_text = ""
    if ts > 0:
        try:
            from datetime import datetime
            time_text = datetime.fromtimestamp(ts / 1000).strftime("%H:%M")
        except Exception:  # noqa: BLE001
            time_text = ""
    title = str(item.get("title") or "").strip()
    if not title:
        return ""
    source = str((item.get("source") or {}).get("name") or "").strip()
    sentiment = _sentiment(str(item.get("sentiment") or "neutral"))
    importance = item.get("importance")
    importance_text = " · 重要" if importance is not None and int(importance) >= 2 else ""
    head = f"[{provider}] {time_text} {sentiment}{importance_text}"
    if source:
        head += f" · {source}"
    lines = [head, title]
    summary = str(item.get("summary") or "").strip()
    if summary:
        lines.append("")
        lines.append(summary)
    original = str(item.get("original") or "").strip()
    if original and original not in summary:
        lines.append("")
        lines.append("原文：")
        lines.append(original)
    symbols = [str(x) for x in (item.get("symbols") or []) if x]
    if symbols:
        lines.append("")
        lines.append(" ".join(symbols))
    url = str(item.get("url") or "").strip()
    event = item.get("event") or {}
    event_id = event.get("id") if isinstance(event, dict) else None
    event_title = str(event.get("title") or "").strip() if isinstance(event, dict) else ""
    event_sources = event.get("sources") if isinstance(event, dict) else None
    event_messages = event.get("messages") if isinstance(event, dict) else None
    if event_id and (event_title and event_title != title or event_sources or event_messages):
        lines.append("")
        detail = f"事件：{event_title or title}"
        if event_sources or event_messages:
            detail += f"（{event_sources or 0} 个渠道 / {event_messages or 0} 条报道）"
        lines.append(detail)
    links = []
    if url:
        links.append(f"原文：{url}")
    if event_id:
        links.append(f"1ms：https://1ms.news/events/{event_id}")
    if links:
        lines.append("")
        lines.extend(links)
    return "\n".join(lines)


def split_text(text: str, limit: int = CHUNK_SIZE) -> list[str]:
    parts: list[str] = []
    remaining = text.strip()
    while len(remaining) > limit:
        cut = remaining.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = remaining.rfind(" ", 0, limit)
        if cut < limit // 2:
            cut = limit
        part = remaining[:cut].rstrip()
        if part:
            parts.append(part)
        remaining = remaining[cut:].lstrip("\n")
    if remaining:
        parts.append(remaining)
    return parts


class TelegramNotifier:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.token = load_token()
        self.chat_id = load_chat_id()
        self.news_key = load_key()
        self.enabled = bool(self.token and self.chat_id)
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=TELEGRAM_QUEUE_MAX)
        self.seen: set[str] = set()
        self._alert_cooldown: dict[str, float] = {}
        self._task: Optional[asyncio.Task] = None
        self._stopping = False

    async def start(self) -> None:
        if not self.enabled:
            log.warning("Telegram 未配置 token/chat_id，跳过")
            return
        self._task = asyncio.create_task(self._run(), name="telegram")
        log.info("Telegram 推送已启动，chat_id=%s", self.chat_id)

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    def handle(self, payload: dict) -> None:
        if not self.enabled:
            return
        if payload.get("type") not in ("news_1ms", "news_eqn"):
            return
        item = payload.get("data") or {}
        provider = item.get("provider") or ("1ms" if payload.get("type") == "news_1ms" else "eqn")
        key = f"{provider}:{item.get('id')}"
        if not item.get("id") or key in self.seen:
            return
        self.seen.add(key)
        if len(self.seen) > 5000:
            self.seen.clear()
        # 队列满时丢弃最旧的待发消息：推送时效优先，最新资讯比积压旧闻更有用；
        # 丢弃后补一次 task_done()，保持队列计数与实际消费一致。
        dropped = 0
        while self.queue.full():
            try:
                self.queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            self.queue.task_done()
            dropped += 1
        if dropped:
            log.warning("Telegram 队列已满，丢弃 %d 条旧消息", dropped)
        self.queue.put_nowait(dict(item, provider=provider))

    async def send_text(self, text: str, *, dedup_key: str | None = None,
                        cooldown_s: float = 60.0) -> bool:
        """发一条纯文本告警（带冷却去重）。

        与新闻推送分开发：告警要"分级 + 冷却 + 恢复通知"，不能和资讯共用
        去重集合（否则同一秒的新闻会把告警挤掉）。
        """
        if not self.enabled:
            return False
        if dedup_key:
            now = time.monotonic()
            last = self._alert_cooldown.get(dedup_key, 0.0)
            if now - last < cooldown_s:
                return False
            self._alert_cooldown[dedup_key] = now
            if len(self._alert_cooldown) > 200:
                self._alert_cooldown.clear()
        try:
            await self._send_one(text)
            return True
        except Exception as exc:  # noqa: BLE001 - 告警失败不能影响主流程
            log.warning("Telegram 告警发送失败: %r", exc)
            return False

    async def _send_one(self, text: str) -> None:
        url = f"{API_BASE}/bot{self.token}/sendMessage"
        for attempt in range(TELEGRAM_MAX_429_RETRIES + 1):
            try:
                r = await self.http.post(url, data={
                    "chat_id": self.chat_id,
                    "text": text,
                    "disable_web_page_preview": "true",
                })
                if r.status_code == 429:
                    if attempt >= TELEGRAM_MAX_429_RETRIES:
                        log.warning(
                            "Telegram 限频重试 %d 次后仍失败，放弃本条消息",
                            TELEGRAM_MAX_429_RETRIES,
                        )
                        return
                    try:
                        retry = int((r.json() or {}).get("parameters", {}).get("retry_after", 3))
                    except Exception:  # noqa: BLE001
                        retry = 3
                    # 服务端 retry_after 为基础值，再按重试次数递增（上限 60s）。
                    delay = min(60, max(1, retry) * (2 ** attempt))
                    log.warning("Telegram 限频，第 %d/%d 次重试，等待 %ss",
                                attempt + 1, TELEGRAM_MAX_429_RETRIES, delay)
                    await asyncio.sleep(delay)
                    continue
                r.raise_for_status()
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                # 非限频错误保持原有行为：记录一次后放弃，不阻塞后续消息。
                log.warning("Telegram 发送失败: %s", exc)
                return

    async def _enrich(self, item: dict[str, Any]) -> dict[str, Any]:
        # 1ms WS 有时只给精简字段；用单条详情补全原文/摘要后再发 Telegram。
        if item.get("provider") != "1ms" or item.get("original") or not self.news_key:
            return item
        item_id = item.get("id")
        if item_id is None:
            return item
        try:
            r = await self.http.get(
                f"{NEWS_1MS_API}/v1/news/{item_id}",
                headers={"Authorization": f"Bearer {self.news_key}"},
            )
            r.raise_for_status()
            data = (r.json() or {}).get("data") or {}
            for field in ("title", "summary", "original", "url", "sentiment", "importance", "symbols", "source"):
                if data.get(field) not in (None, "", []):
                    item[field] = data[field]
        except Exception as exc:  # noqa: BLE001
            log.debug("1ms 单条补全失败 %s: %s", item_id, exc)
        return item

    async def _run(self) -> None:
        while not self._stopping:
            item = await self.queue.get()
            try:
                item = await self._enrich(item)
                text = format_message(item)
                if text:
                    parts = split_text(text)
                    for idx, part in enumerate(parts):
                        await self._send_one(part)
                        if idx < len(parts) - 1:
                            await asyncio.sleep(SEND_INTERVAL)
                else:
                    log.debug("Telegram 跳过空消息: %s", item.get("id"))
            finally:
                self.queue.task_done()
            await asyncio.sleep(SEND_INTERVAL)
