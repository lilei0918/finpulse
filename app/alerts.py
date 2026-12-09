"""提醒：后端持久化 + 后台监控。

提醒文件默认 ~/.config/finpulse/alerts.json（600；旧 tboard 目录自动兼容），结构：
{
  "alerts": [...],
  "events": [...]
}

提醒只读行情，不会触发任何交易。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from collections import deque
from copy import deepcopy
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional
from uuid import uuid4

from .paths import data_dir, env

log = logging.getLogger(__name__)

DEFAULT_PATH = data_dir() / "alerts.json"
_LOCK = threading.Lock()
_EVENT_LIMIT = 200
_HISTORY_LIMIT = 20


def path() -> Path:
    return Path(env("ALERTS_PATH", str(DEFAULT_PATH))).expanduser()


def now_ms() -> int:
    return int(time.time() * 1000)


def _empty() -> dict[str, Any]:
    return {"alerts": [], "events": []}


def _load() -> dict[str, Any]:
    p = path()
    out = _empty()
    if not p.exists():
        return out
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        log.warning("读取提醒失败 %s: %s", p, exc)
        return out
    if isinstance(data, list):
        out["alerts"] = [a for a in data if isinstance(a, dict)]
    elif isinstance(data, dict):
        if isinstance(data.get("alerts"), list):
            out["alerts"] = [a for a in data["alerts"] if isinstance(a, dict)]
        if isinstance(data.get("events"), list):
            out["events"] = [e for e in data["events"] if isinstance(e, dict)]
    return out


def _save(data: dict[str, Any]) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(p)
    os.chmod(p, 0o600)


def list_alerts() -> list[dict[str, Any]]:
    return deepcopy(_load()["alerts"])


def list_events(limit: int = 100) -> list[dict[str, Any]]:
    events = _load()["events"]
    return deepcopy(events[-max(1, min(int(limit), _EVENT_LIMIT)):])


def _number(value: Any) -> Optional[float]:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if n == n and abs(n) != float("inf") else None


def normalize_alert(payload: dict[str, Any], existing: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    base = deepcopy(existing or {})
    key = str(payload.get("key") or base.get("key") or "").strip()
    if not key:
        raise ValueError("missing key")
    kind = str(payload.get("kind") or base.get("kind") or "price")
    if kind not in ("price", "change"):
        raise ValueError("kind must be price or change")
    direction = str(payload.get("dir") or base.get("dir") or "above")
    if direction not in ("above", "below"):
        raise ValueError("dir must be above or below")
    threshold = _number(payload.get("threshold", base.get("threshold")))
    if threshold is None or threshold <= 0:
        raise ValueError("threshold must be > 0")
    window_min = int(_number(payload.get("windowMin", base.get("windowMin", 0))) or 0)
    if kind == "change":
        window_min = max(1, min(window_min or 5, 120))
    else:
        window_min = 0
    cooldown = int(_number(payload.get("cooldownSec", base.get("cooldownSec", 300))) or 300)
    cooldown = max(30, min(cooldown, 86_400))
    created = int(base.get("createdAt") or now_ms())
    # 有效期：可空（永不）；给了就必须是未来时间，且不超过 1 年，避免手滑写成毫秒/秒混用。
    raw_expiry = payload.get("expiresAt", base.get("expiresAt"))
    expires_at = None
    if raw_expiry is not None:
        try:
            value = int(raw_expiry)
        except (TypeError, ValueError):
            raise ValueError("expiresAt must be a millisecond timestamp") from None
        if value > 0:
            if value <= now_ms():
                raise ValueError("expiresAt must be in the future")
            if value > now_ms() + 365 * 86_400_000:
                raise ValueError("expiresAt too far in the future (max 1 year)")
            expires_at = value
    enabled = bool(payload.get("enabled", base.get("enabled", True)))
    alert = {
        "id": str(base.get("id") or payload.get("id") or f"{now_ms()}-{uuid4().hex[:8]}"),
        "key": key,
        "symbol": str(payload.get("symbol") or base.get("symbol") or key),
        "label": str(payload.get("label") or base.get("label") or key)[:80],
        "kind": kind,
        "dir": direction,
        "threshold": threshold,
        "windowMin": window_min,
        "enabled": enabled,
        "repeat": bool(payload.get("repeat", base.get("repeat", False))),
        "cooldownSec": cooldown,
        "createdAt": created,
        "expiresAt": expires_at,
        "triggeredAt": base.get("triggeredAt"),
        "lastTriggeredAt": base.get("lastTriggeredAt"),
        "triggerCount": int(base.get("triggerCount") or 0),
        "history": list(base.get("history") or [])[-_HISTORY_LIMIT:],
    }
    if payload.get("enabled") is True and not base.get("enabled", True):
        alert["triggeredAt"] = None
    return alert


def create(payload: dict[str, Any]) -> dict[str, Any]:
    alert = normalize_alert(payload)
    with _LOCK:
        data = _load()
        if any(a.get("id") == alert["id"] for a in data["alerts"]):
            alert["id"] = f"{now_ms()}-{uuid4().hex[:8]}"
        data["alerts"].insert(0, alert)
        _save(data)
    return deepcopy(alert)


def update(alert_id: str, patch: dict[str, Any]) -> Optional[dict[str, Any]]:
    with _LOCK:
        data = _load()
        for i, old in enumerate(data["alerts"]):
            if old.get("id") != alert_id:
                continue
            try:
                alert = normalize_alert(patch, old)
            except ValueError:
                return None
            data["alerts"][i] = alert
            _save(data)
            return deepcopy(alert)
    return None


def remove(alert_id: str) -> bool:
    with _LOCK:
        data = _load()
        before = len(data["alerts"])
        data["alerts"] = [a for a in data["alerts"] if a.get("id") != alert_id]
        if len(data["alerts"]) == before:
            return False
        _save(data)
        return True


def bulk(action: str, ids: Optional[list[str]] = None) -> int:
    selected = {str(x) for x in (ids or [])}
    with _LOCK:
        data = _load()
        if action == "delete":
            before = len(data["alerts"])
            data["alerts"] = [a for a in data["alerts"] if a.get("id") not in selected] if selected else []
            _save(data)
            return before - len(data["alerts"])
        if action not in ("enable", "disable"):
            raise ValueError("action must be enable, disable or delete")
        count = 0
        for alert in data["alerts"]:
            if selected and alert.get("id") not in selected:
                continue
            alert["enabled"] = action == "enable"
            if alert["enabled"]:
                alert["triggeredAt"] = None
            count += 1
        _save(data)
        return count


class AlertEngine:
    """每秒检查一次快照；价格穿越/区间涨跌幅满足时广播提醒事件。"""

    def __init__(self, store, broadcast: Callable[[dict], Awaitable[None]]):
        self.store = store
        self.broadcast = broadcast
        self._prices: dict[str, deque[tuple[int, float]]] = {}
        self._last_price: dict[str, float] = {}
        self._last_change: dict[str, float] = {}
        self._task: asyncio.Task | None = None
        self._stopping = False

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="alert-engine")

    async def stop(self) -> None:
        self._stopping = True
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _run(self) -> None:
        while not self._stopping:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("提醒引擎检查失败")
            await asyncio.sleep(1.0)

    @staticmethod
    def _condition(alert: dict[str, Any], value: float) -> bool:
        threshold = float(alert["threshold"])
        if alert["kind"] == "change":
            return value >= threshold if alert["dir"] == "above" else value <= -threshold
        return value >= threshold if alert["dir"] == "above" else value <= threshold

    def _append_price(self, key: str, ts: int, price: float, cutoff: int) -> None:
        hist = self._prices.get(key)
        if hist is None:
            hist = self._prices[key] = deque()
        if hist and hist[-1][0] == ts:
            hist[-1] = (ts, price)
        else:
            hist.append((ts, price))
        while len(hist) > 2 and hist[0][0] < cutoff:
            hist.popleft()

    def _change_value(self, alert: dict[str, Any], now: int) -> Optional[float]:
        hist = self._prices.get(alert["key"])
        if not hist or len(hist) < 2:
            return None
        window = max(1, int(alert.get("windowMin") or 5)) * 60_000
        cutoff = now - window
        base = None
        for ts, price in hist:
            if ts <= cutoff:
                base = price
            else:
                break
        if base is None or base <= 0:
            return None
        if hist[-1][0] - hist[0][0] < min(window * 0.8, 30_000):
            return None
        return (hist[-1][1] / base - 1.0) * 100.0

    def _expire(self, alert: dict[str, Any]) -> None:
        """到有效期就停用并落盘：列表显示「已过期」，用户仍可手动重新启用。"""
        with _LOCK:
            data = _load()
            for i, item in enumerate(data["alerts"]):
                if item.get("id") != alert.get("id"):
                    continue
                if not item.get("enabled"):
                    continue
                item["enabled"] = False
                item["expiredAt"] = int(item.get("expiresAt") or now_ms())
                data["alerts"][i] = item
                _save(data)
                log.info("提醒到期停用 %s %s", item.get("key"), item.get("id"))
                return

    async def _trigger(self, alert: dict[str, Any], value: float) -> None:
        ts = now_ms()
        with _LOCK:
            data = _load()
            target = None
            for a in data["alerts"]:
                if a.get("id") == alert.get("id"):
                    target = a
                    break
            if target is None or not target.get("enabled", False):
                return
            target["triggeredAt"] = target.get("triggeredAt") or ts
            target["lastTriggeredAt"] = ts
            target["triggerCount"] = int(target.get("triggerCount") or 0) + 1
            target.setdefault("history", []).append({
                "ts": ts,
                "value": round(float(value), 8),
            })
            target["history"] = target["history"][-_HISTORY_LIMIT:]
            if not target.get("repeat", False):
                target["enabled"] = False
            event = {
                "id": f"{ts}-{uuid4().hex[:6]}",
                "alertId": target["id"],
                "key": target.get("key"),
                "symbol": target.get("symbol"),
                "label": target.get("label"),
                "kind": target.get("kind"),
                "dir": target.get("dir"),
                "threshold": target.get("threshold"),
                "value": round(float(value), 8),
                "ts": ts,
            }
            data.setdefault("events", []).append(event)
            data["events"] = data["events"][-_EVENT_LIMIT:]
            _save(data)
        log.info("提醒触发 %s %s %.6g", alert.get("key"), alert.get("id"), value)
        await self.broadcast({
            "type": "alert",
            "alert": deepcopy(target),
            "event": event,
            "value": round(float(value), 8),
            "server_ts": ts,
        })

    async def _tick(self) -> None:
        # 只需要价格与新鲜度：用轻量读取代替 snapshot()。
        # snapshot() 会深拷贝全部标的、重算基差并转 dict，每秒做一次纯属浪费。
        prices = self.store.prices()
        ts = now_ms()
        cutoff = ts - 65 * 60_000
        for key, (price, _stale, _online) in prices.items():
            self._append_price(key, ts, price, cutoff)

        alerts = [a for a in list_alerts() if a.get("enabled")]
        # 过期即停用：到点后不再检查，并把 enabled 落盘，列表里显示「已过期」。
        expired = [a for a in alerts
                   if a.get("expiresAt") and int(a["expiresAt"]) <= ts]
        for alert in expired:
            self._expire(alert)
        if expired:
            alerts = [a for a in alerts if a not in expired]
        for alert in alerts:
            key = alert.get("key")
            entry = prices.get(key)
            if entry is None:
                continue
            price, stale, online = entry
            if stale or not online:
                continue
            if alert["kind"] == "price":
                prev = self._last_price.get(key)
                self._last_price[key] = price
                if prev is None:
                    continue
                value = price
                cond = self._condition(alert, value)
                prev_cond = self._condition(alert, prev)
            else:
                value = self._change_value(alert, ts)
                if value is None:
                    continue
                prev = self._last_change.get(alert["id"])
                self._last_change[alert["id"]] = value
                if prev is None:
                    continue
                cond = self._condition(alert, value)
                prev_cond = self._condition(alert, prev)
            if not cond:
                continue
            last = int(alert.get("lastTriggeredAt") or 0)
            cooled = not last or ts - last >= int(alert.get("cooldownSec") or 300) * 1000
            if cond and cooled and (not prev_cond or alert.get("repeat")):
                await self._trigger(alert, value)


def events_payload(limit: int = 100) -> dict[str, Any]:
    return {"alerts": list_alerts(), "events": list_events(limit)}
