"""富途 OpenAPI 行情源（REST 批量快照轮询）。

- 认证：优先 Ed25519 AppKey（~/.config/tboard/futu_key.json），否则 OAuth token。
- 行情：POST /api/v1.0/quote/snapshot，一次批量取所有标的（≤400），每 2.5s 一轮。
  入口限频 100 次/分钟/类，这里约 24 次/分钟，安全。
- 时段：美股 pre/regular/post/overnight、A股、港股；无扩展成交视为休市。
- 只读：不调用任何交易接口。
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

import httpx

from ..futu_auth import API_HOST, FutuAuthError, FutuCredentials
from ..models import QUALITY_REALTIME, SESSION_247, SESSION_CLOSED, SourceStatus, Tick
from .base import DataSource, EmitFn, now_ms

log = logging.getLogger(__name__)

US_TZ = ZoneInfo("America/New_York")
CN_TZ = ZoneInfo("Asia/Shanghai")
HK_TZ = ZoneInfo("Asia/Hong_Kong")

POLL_INTERVAL = 2.5


class RateLimited(Exception):
    pass


def _market_of(code: str) -> str:
    return code.split(".", 1)[0].upper()


def session_for(code: str, ts_ms: int, snap: dict) -> str:
    market = _market_of(code)
    dt_utc = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    if market == "US":
        dt = dt_utc.astimezone(US_TZ)
        if dt.weekday() >= 5:
            return SESSION_CLOSED
        m = dt.hour * 60 + dt.minute
        if 4 * 60 <= m < 9 * 60 + 30:
            cal = "pre"
            if not snap.get("pre_price"):
                return SESSION_CLOSED
        elif 9 * 60 + 30 <= m < 16 * 60:
            cal = "regular"
        elif 16 * 60 <= m < 20 * 60:
            cal = "post"
            if not snap.get("after_price"):
                return SESSION_CLOSED
        else:
            cal = "overnight"
            if not snap.get("overnight_price"):
                return SESSION_CLOSED
        return cal
    if market in ("SH", "SZ", "BJ"):
        dt = dt_utc.astimezone(CN_TZ)
        if dt.weekday() >= 5:
            return SESSION_CLOSED
        m = dt.hour * 60 + dt.minute
        if (9 * 60 + 30 <= m < 11 * 60 + 30) or (13 * 60 <= m < 15 * 60):
            return "regular"
        return SESSION_CLOSED
    if market == "HK":
        dt = dt_utc.astimezone(HK_TZ)
        if dt.weekday() >= 5:
            return SESSION_CLOSED
        m = dt.hour * 60 + dt.minute
        if (9 * 60 + 30 <= m < 12 * 60) or (13 * 60 <= m < 16 * 60):
            return "regular"
        return SESSION_CLOSED
    return SESSION_247


class FutuSource(DataSource):
    name = "futu"

    def __init__(self, items, status_cb, creds: Optional[FutuCredentials] = None):
        self.items = [it for it in items if it.source == "futu"]
        self.by_symbol = {it.symbol: it for it in self.items}
        self.status_cb = status_cb
        self.creds = creds or FutuCredentials()
        self._emit: Optional[EmitFn] = None
        self._task: Optional[asyncio.Task] = None
        self._stop = False
        self._client: Optional[httpx.AsyncClient] = None
        self._connected = False
        self._detail = "未启动"
        self._last_msg_ts: Optional[int] = None
        self._error_count = 0
        self._reconnects = 0

    # ---------------- 生命周期 ----------------

    async def start(self, emit: EmitFn) -> None:
        self._emit = emit
        self._client = httpx.AsyncClient(timeout=15)
        if not self.items:
            self._detail = "无展示项"
            self._push_status()
            return
        self._task = asyncio.create_task(self._run(), name="futu")

    async def stop(self) -> None:
        self._stop = True
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._client:
            await self._client.aclose()
        self._connected = False
        self._push_status()

    def status(self) -> SourceStatus:
        return SourceStatus(
            name=self.name,
            connected=self._connected,
            last_msg_ts=self._last_msg_ts,
            error_count=self._error_count,
            reconnects=self._reconnects,
            detail=self._detail,
        )

    def _push_status(self) -> None:
        try:
            self.status_cb(self.status())
        except Exception:  # noqa: BLE001
            pass

    # ---------------- 动态自选 ----------------

    async def add_item(self, item) -> bool:
        if item.key in {it.key for it in self.items} or item.symbol in self.by_symbol:
            return False
        self.items.append(item)
        self.by_symbol[item.symbol] = item
        self._detail = f"{len(self.by_symbol)} 个标的（{self.creds.mode}）"
        self._push_status()
        return True

    async def remove_item(self, key: str) -> bool:
        item = next((it for it in self.items if it.key == key), None)
        if item is None:
            return False
        self.items.remove(item)
        self.by_symbol.pop(item.symbol, None)
        self._detail = f"{len(self.by_symbol)} 个标的（{self.creds.mode}）"
        self._push_status()
        return True

    # ---------------- 主循环 ----------------

    async def _run(self) -> None:
        backoff = POLL_INTERVAL
        while not self._stop:
            try:
                await self._poll()
                self._connected = True
                self._last_msg_ts = now_ms()
                self._detail = f"{len(self.by_symbol)} 个标的（{self.creds.mode}）"
                self._push_status()
                backoff = POLL_INTERVAL
                await asyncio.sleep(POLL_INTERVAL)
            except asyncio.CancelledError:
                raise
            except FutuAuthError as e:
                self._connected = False
                self._detail = str(e)
                self._push_status()
                log.warning("[%s] %s", self.name, e)
                await asyncio.sleep(60)
            except RateLimited:
                self._error_count += 1
                self._detail = "限频，退避重试"
                self._push_status()
                await asyncio.sleep(30)
            except Exception as e:  # noqa: BLE001
                self._error_count += 1
                self._reconnects += 1
                self._connected = False
                self._detail = f"{type(e).__name__}: {str(e)[:100]}"
                self._push_status()
                log.warning("[%s] 轮询失败: %s", self.name, self._detail)
                await asyncio.sleep(min(backoff * 2, 30))
                backoff = min(backoff * 2, 30)

    async def _poll(self) -> None:
        assert self._client is not None
        codes = list(self.by_symbol)
        if not codes:
            return
        body = json.dumps({"code_list": codes}, separators=(",", ":"), ensure_ascii=False).encode()
        path = "/api/v1.0/quote/snapshot"
        headers = await self.creds.headers("POST", path, body=body)
        headers["Content-Type"] = "application/json"
        r = await self._client.post(API_HOST + path, content=body, headers=headers)
        if r.status_code == 429:
            raise RateLimited()
        r.raise_for_status()
        d = r.json()
        ret = d.get("ret_code", d.get("code", 0))
        if ret == -11:
            raise RateLimited()
        if ret not in (0, None):
            raise RuntimeError(f"ret_code={ret} {d.get('ret_msg')}")
        for snap in (d.get("data") or {}).get("snapshot_list") or []:
            self._emit_snapshot(snap)

    # ---------------- 快照 → Tick ----------------

    def _emit_snapshot(self, s: dict[str, Any]) -> None:
        code = s.get("code", "")
        item = self.by_symbol.get(code)
        if item is None or self._emit is None:
            return
        try:
            last = float(s.get("last_price") or 0)
            prev = float(s.get("prev_close_price") or 0)
        except (TypeError, ValueError):
            return
        if last <= 0:
            return
        ts = int(s.get("update_time") or now_ms())
        sess = session_for(code, now_ms(), s)
        price = last
        change = ((last / prev - 1) * 100.0) if prev else None
        if sess == "pre" and s.get("pre_price"):
            price = float(s["pre_price"])
            change = s.get("pre_change_rate")
        elif sess == "post" and s.get("after_price"):
            price = float(s["after_price"])
            change = s.get("after_change_rate")
        elif sess == "overnight" and s.get("overnight_price"):
            price = float(s["overnight_price"])
            change = s.get("overnight_change_rate")

        extra: dict[str, Any] = {
            "name": s.get("sc_name") or s.get("name"),
            "volume": s.get("volume"),
            "turnover": s.get("turnover"),
        }
        for src, dst in (("pre_price", "pre_market"),
                         ("after_price", "after_market"),
                         ("overnight_price", "overnight")):
            if s.get(src):
                extra[dst] = {
                    "last": s[src],
                    "change_pct": s.get(src.replace("price", "change_rate")),
                }
        if s.get("future_valid"):
            extra["future_position"] = s.get("future_position")
            extra["future_last_settle"] = s.get("future_last_settle_price")

        scale = getattr(item, "scale", 1.0) or 1.0

        def _f(v):
            try:
                return float(v) if v not in (None, "") else None
            except (TypeError, ValueError):
                return None

        self._emit(Tick(
            key=item.key, source=self.name, symbol=code, market=item.market,
            price=float(price) * scale,
            change_pct=_f(change),
            bid=_f(s.get("bid_price")), ask=_f(s.get("ask_price")),
            volume=_f(s.get("volume")),
            session=sess,
            quality=item.quality or QUALITY_REALTIME,
            ts_exchange=ts,
            extra=extra,
        ))
