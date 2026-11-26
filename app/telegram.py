"""Telegram 推送：把 1ms / EquationNews 的全部新消息转发到指定会话。

Token / Chat ID 只保存在本机（600），不会下发前端。
"""
from __future__ import annotations

import asyncio
import html
import logging
import os
from pathlib import Path
from typing import Any, Optional

import httpx

log = logging.getLogger(__name__)

TOKEN_FILE = Path.home() / ".config" / "tboard" / "telegram_bot_token"
CHAT_FILE = Path.home() / ".config" / "tboard" / "telegram_chat_id"
API_BASE = "https://api.telegram.org"
SEND_INTERVAL = 1.1
MAX_TEXT = 3800


def load_token() -> str:
    return os.environ.get("TBOARD_TELEGRAM_TOKEN", "").strip() or (
        TOKEN_FILE.read_text(encoding="utf-8").strip() if TOKEN_FILE.exists() else ""
    )


def load_chat_id() -> str:
    return os.environ.get("TBOARD_TELEGRAM_CHAT_ID", "").strip() or (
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
    head = f"<b>[{provider}] {time_text} {sentiment}{importance_text}</b>"
    if source:
        head += f" · {html.escape(source)}"
    lines = [head, html.escape(title)]
    summary = str(item.get("summary") or "").strip()
    if summary:
        lines.append("")
        lines.append(html.escape(summary[:600]))
    symbols = [str(x) for x in (item.get("symbols") or []) if x]
    if symbols:
        lines.append("")
        lines.append(" ".join(html.escape(x) for x in symbols[:8]))
    url = str(item.get("url") or "").strip()
    if url:
        lines.append("")
        lines.append(f'<a href="{html.escape(url, quote=True)}">打开原文</a>')
    text = "\n".join(lines)
    return text[:MAX_TEXT]


class TelegramNotifier:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.token = load_token()
        self.chat_id = load_chat_id()
        self.enabled = bool(self.token and self.chat_id)
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.seen: set[str] = set()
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
        self.queue.put_nowait(dict(item, provider=provider))

    async def _send(self, text: str) -> None:
        url = f"{API_BASE}/bot{self.token}/sendMessage"
        try:
            r = await self.http.post(url, data={
                "chat_id": self.chat_id,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            })
            if r.status_code == 429:
                try:
                    retry = int((r.json() or {}).get("parameters", {}).get("retry_after", 3))
                except Exception:  # noqa: BLE001
                    retry = 3
                log.warning("Telegram 限频，等待 %ss", retry)
                await asyncio.sleep(max(1, retry))
                await self._send(text)
                return
            r.raise_for_status()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("Telegram 发送失败: %s", exc)

    async def _run(self) -> None:
        while not self._stopping:
            item = await self.queue.get()
            try:
                text = format_message(item)
                if text:
                    await self._send(text)
                else:
                    log.debug("Telegram 跳过空消息: %s", item.get("id"))
            finally:
                self.queue.task_done()
            await asyncio.sleep(SEND_INTERVAL)
