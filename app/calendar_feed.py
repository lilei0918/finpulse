"""Google 日历（iCal 订阅）只读接入。

不保存 Google 账号凭据：用户在 Google Calendar 里复制「秘密 iCal 地址」，
FINPULSE 只请求该只读 ICS，并在本地缓存。URL 保存在共享数据目录，
不写日志；未配置时接口返回 available=false。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

from .paths import data_dir

CALENDAR_FILE = "calendar.json"
MAX_ICS_BYTES = 4 * 1024 * 1024
MAX_EVENTS = 500
CACHE_TTL = 300.0
_CACHE: tuple[str, int, float, list[dict[str, Any]]] = ("", 0, 0.0, [])
_ALLOWED_HOSTS = {"calendar.google.com", "www.google.com"}


def calendar_path() -> Path:
    return data_dir() / CALENDAR_FILE


def normalize_url(value: Any) -> str:
    url = str(value or "").strip()
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_HOSTS:
        raise ValueError("只支持 Google Calendar 的 https iCal 地址")
    if len(url) > 2000:
        raise ValueError("iCal 地址过长")
    return url


def _load_url() -> str:
    try:
        raw = json.loads(calendar_path().read_text(encoding="utf-8"))
        return normalize_url(raw.get("ical_url"))
    except FileNotFoundError:
        return ""
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return ""


def load_config() -> dict[str, Any]:
    """公开配置状态；绝不回显 iCal 秘密地址。"""
    return {"configured": bool(_load_url())}


def load_url() -> str:
    """仅服务端内部使用，不进入 API 响应。"""
    return _load_url()


def save_config(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("配置必须是对象")
    url = normalize_url(payload.get("ical_url"))
    path = calendar_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".calendar-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"ical_url": url}, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
    return {"configured": bool(url)}


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _prop(line: str) -> tuple[str, dict[str, str], str] | None:
    if ":" not in line:
        return None
    head, value = line.split(":", 1)
    parts = head.split(";")
    params: dict[str, str] = {}
    for part in parts[1:]:
        if "=" in part:
            key, val = part.split("=", 1)
            params[key.upper()] = val.strip('"')
    return parts[0].upper(), params, value


def _unescape(value: str) -> str:
    return (value.replace("\\n", "\n").replace("\\N", "\n")
            .replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\").strip())


def _parse_dt(value: str, params: dict[str, str]) -> tuple[Optional[datetime], bool]:
    value = value.strip()
    if not value:
        return None, False
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", value):
        try:
            return datetime.strptime(value[:8], "%Y%m%d").replace(tzinfo=timezone.utc), True
        except ValueError:
            return None, True
    try:
        if value.endswith("Z"):
            return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc), False
        dt = datetime.strptime(value, "%Y%m%dT%H%M%S")
        tzid = params.get("TZID")
        if tzid:
            try:
                return dt.replace(tzinfo=ZoneInfo(tzid)), False
            except Exception:  # noqa: BLE001
                pass
        return dt.replace(tzinfo=timezone.utc), False
    except ValueError:
        return None, False


def _event_from(lines: list[str], now: datetime) -> Optional[dict[str, Any]]:
    fields: dict[str, tuple[dict[str, str], str]] = {}
    for line in lines:
        parsed = _prop(line)
        if parsed:
            fields[parsed[0]] = (parsed[1], parsed[2])
    if not fields.get("DTSTART"):
        return None
    if (fields.get("STATUS", ({}, ""))[1] or "").upper() == "CANCELLED":
        return None
    start, all_day = _parse_dt(fields["DTSTART"][1], fields["DTSTART"][0])
    if start is None:
        return None
    end = None
    if fields.get("DTEND"):
        end, _ = _parse_dt(fields["DTEND"][1], fields["DTEND"][0])
    if end is None:
        end = start + (timedelta(days=1) if all_day else timedelta(hours=1))
    title = _unescape(fields.get("SUMMARY", ({}, ""))[1]) or "未命名日程"
    start_date = start.strftime("%Y-%m-%d") if all_day else None
    end_date = end.strftime("%Y-%m-%d") if all_day else None
    return {
        "id": _unescape(fields.get("UID", ({}, ""))[1]) or f"{start.isoformat()}:{title}",
        "title": title[:300],
        "start": int(start.timestamp() * 1000),
        "end": int(end.timestamp() * 1000),
        "start_date": start_date,
        "end_date": end_date,
        "all_day": all_day,
        "location": _unescape(fields.get("LOCATION", ({}, ""))[1])[:300],
        "description": _unescape(fields.get("DESCRIPTION", ({}, ""))[1])[:1000],
        "recurring": "RRULE" in fields,
    }


def parse_events(text: str, now: Optional[datetime] = None, days: int = 45) -> list[dict[str, Any]]:
    if "BEGIN:VCALENDAR" not in text:
        raise ValueError("invalid_calendar")
    now = now or datetime.now(timezone.utc)
    horizon = now + timedelta(days=max(1, min(365, days)))
    events: list[dict[str, Any]] = []
    current: list[str] = []
    inside = False
    saw_calendar_end = False
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            if inside:
                raise ValueError("truncated_calendar")
            inside = True
            current = []
            continue
        if line == "END:VEVENT":
            if inside:
                event = _event_from(current, now)
                if event:
                    end = datetime.fromtimestamp(event["end"] / 1000, timezone.utc)
                    start = datetime.fromtimestamp(event["start"] / 1000, timezone.utc)
                    if end >= now - timedelta(days=1) and start <= horizon:
                        events.append(event)
            inside = False
            current = []
            continue
        if line == "END:VCALENDAR":
            if inside:
                raise ValueError("truncated_calendar")
            saw_calendar_end = True
            continue
        if inside:
            current.append(line)
    # 文件在事件中途结束或缺少日历结束标记都属于读取不完整，不能当空日历缓存。
    if inside or not saw_calendar_end:
        raise ValueError("truncated_calendar")
    dedup: dict[str, dict[str, Any]] = {}
    for event in events:
        dedup[event["id"]] = event
    return sorted(dedup.values(), key=lambda item: item["start"])[:MAX_EVENTS]


async def fetch_events(client: httpx.AsyncClient, url: str, days: int = 45,
                       now: Optional[datetime] = None) -> dict[str, Any]:
    global _CACHE
    now_ts = time.time()
    days = max(1, min(365, days))
    if _CACHE[0] == url and _CACHE[1] == days and now_ts - _CACHE[2] < CACHE_TTL:
        return {"available": True, "cached": True, "events": _CACHE[3], "source": "google-ical"}
    chunks: list[bytes] = []
    total = 0
    async with client.stream("GET", url, headers={"User-Agent": "FINPULSE/1.0 (+personal)"}, timeout=15) as response:
        response.raise_for_status()
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > MAX_ICS_BYTES:
                raise ValueError("calendar_too_large")
            chunks.append(chunk)
    text = b"".join(chunks).decode("utf-8", errors="replace")
    if "BEGIN:VCALENDAR" not in text:
        raise ValueError("invalid_calendar")
    # ICS 解析是 CPU 工作，不能阻塞行情 WebSocket 所在事件循环。
    events = await asyncio.to_thread(parse_events, text, now, days)
    _CACHE = (url, days, now_ts, events)
    return {"available": True, "cached": False, "events": events, "source": "google-ical"}


def error_reason(exc: Exception) -> str:
    """把内部解析错误映射成可公开展示的原因，不包含 URL/上游响应。"""
    code = str(exc)
    return {
        "invalid_calendar": "日历格式无效",
        "truncated_calendar": "日历文件不完整，请重试",
        "calendar_too_large": "日历文件过大",
    }.get(code, "日历源读取失败，请检查订阅地址或网络")
