"""Longbridge 行情源（美股 / A股 / 港股）。

- 使用 AsyncQuoteContext 的推送回调（不用轮询替代实时订阅）。
- 盘前/盘后/夜盘：Config.from_apikey(..., enable_overnight=True)，
  push 的 trade_session 与本地交易时段表共同决定 session 字段。
- 当前凭证可能已过期：连不上时进入 degraded 状态并每 5 分钟重试，
  不影响其他数据源（BTC/ETH 照常）。
- 绝不调用任何交易/下单接口。

符号格式（实测/文档）：TSLA.US / 600519.SH / 000001.SZ / .VIX.US
"""
from __future__ import annotations

import asyncio
import inspect
import logging
from datetime import datetime, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from ..models import (
    QUALITY_REALTIME,
    SESSION_CLOSED,
    SourceStatus,
    Tick,
)
from .base import DataSource, EmitFn, now_ms

log = logging.getLogger(__name__)

US_TZ = ZoneInfo("America/New_York")
CN_TZ = ZoneInfo("Asia/Shanghai")

_SESSION_MAP = {
    "Intraday": "regular",
    "Pre": "pre",
    "Post": "post",
    "Overnight": "overnight",
}


def schedule_session(market: str, ts_ms: int) -> str:
    """本地交易时段表（不处理节假日；节假日会显示为延迟而非休市）。"""
    dt_utc = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    if market == "us_index":
        # 现金指数只在美股常规时段(09:30-16:00 ET)更新，盘前/盘后视为休市
        dt = dt_utc.astimezone(US_TZ)
        if dt.weekday() >= 5:
            return SESSION_CLOSED
        m = dt.hour * 60 + dt.minute
        return "regular" if 9 * 60 + 30 <= m < 16 * 60 else SESSION_CLOSED
    if market == "us":
        dt = dt_utc.astimezone(US_TZ)
        if dt.weekday() >= 5:
            return SESSION_CLOSED
        m = dt.hour * 60 + dt.minute
        if 4 * 60 <= m < 9 * 60 + 30:
            return "pre"
        if 9 * 60 + 30 <= m < 16 * 60:
            return "regular"
        if 16 * 60 <= m < 20 * 60:
            return "post"
        return "overnight"
    if market in ("cn", "hk"):
        dt = dt_utc.astimezone(CN_TZ)
        if dt.weekday() >= 5:
            return SESSION_CLOSED
        m = dt.hour * 60 + dt.minute
        if market == "cn":
            if (9 * 60 + 30 <= m < 11 * 60 + 30) or (13 * 60 <= m < 15 * 60):
                return "regular"
            return SESSION_CLOSED
        # HK: 09:30-12:00, 13:00-16:00
        if (9 * 60 + 30 <= m < 12 * 60) or (13 * 60 <= m < 16 * 60):
            return "regular"
        return SESSION_CLOSED
    return SESSION_CLOSED


async def _maybe_await(v: Any) -> Any:
    if inspect.isawaitable(v):
        return await v
    return v


class LongbridgeSource(DataSource):
    name = "longbridge"

    def __init__(self, items, status_cb, app_key: str, app_secret: str,
                 access_token: str, language: str = "zh-CN"):
        self.items = [it for it in items if it.source == "longbridge"]
        self.by_symbol = {it.symbol: it for it in self.items}
        self.status_cb = status_cb
        self.app_key = app_key
        self.app_secret = app_secret
        self.access_token = access_token
        self.language = language
        self._emit: Optional[EmitFn] = None
        self._task: Optional[asyncio.Task] = None
        self._stop = False
        self._ctx = None
        self._prev_close: dict[str, float] = {}
        self._session_override: dict[str, str] = {}
        self._connected = False
        self._detail = "未启动"
        self._last_msg_ts: Optional[int] = None
        self._error_count = 0
        self._reconnects = 0
        self._last_quote_refresh = 0.0

    # ---------------- 生命周期 ----------------

    async def start(self, emit: EmitFn) -> None:
        self._emit = emit
        if not self.items:
            self._detail = "无展示项"
            self._push_status()
            return
        if not (self.app_key and self.app_secret and self.access_token):
            self._detail = "凭证未配置（.env 缺 LONGBRIDGE_*）"
            self._push_status()
            return
        self._task = asyncio.create_task(self._run(), name="longbridge")

    async def stop(self) -> None:
        self._stop = True
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        self._ctx = None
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

    @staticmethod
    def _calendar(item) -> str:
        """按符号后缀判定交易时段（指数与 ETF/个股的时段不同）。"""
        sym = (item.symbol or "").upper()
        if sym.startswith(".") and sym.endswith(".US"):
            return "us_index"
        if sym.endswith(".US"):
            return "us"
        if sym.endswith((".SH", ".SZ", ".BJ")):
            return "cn"
        if sym.endswith(".HK"):
            return "hk"
        return item.market

    # ---------------- 主循环 ----------------

    async def _run(self) -> None:
        while not self._stop:
            try:
                await self._connect_and_subscribe()
                # 连接正常后长驻：会话 ticker + 周期性 REST 刷新
                await self._serve()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self._error_count += 1
                self._reconnects += 1
                self._connected = False
                msg = str(e)
                if any(k in msg for k in ("401003", "token expired", "401102", "revoked")):
                    friendly = "凭证已过期/失效，需续期（open.longbridge.com 或 longbridge auth login）"
                else:
                    friendly = f"{type(e).__name__}: {msg[:60]}"
                self._detail = f"{friendly}，5 分钟后重试"
                self._push_status()
                log.warning("[%s] 连接失败: %s", self.name, friendly)
                self._ctx = None
                try:
                    await asyncio.sleep(300)
                except asyncio.CancelledError:
                    raise

    def _oauth_client_id(self) -> str:
        import glob
        import os

        env = os.environ.get("LONGBRIDGE_CLIENT_ID", "")
        if env:
            return env
        files = glob.glob(os.path.expanduser("~/.longbridge/openapi/tokens/*"))
        return os.path.basename(files[0]) if files else ""

    async def _connect_and_subscribe(self) -> None:
        from longbridge.openapi import AsyncQuoteContext, Config, Language, OAuthBuilder, SubType

        lang = Language.ZH_CN if "zh" in self.language.lower() else Language.EN
        loop = asyncio.get_running_loop()
        symbols = list(self.by_symbol.keys())

        candidates = []
        client_id = self._oauth_client_id()
        if client_id:
            def _oauth_cfg():
                oauth = OAuthBuilder(client_id).build(lambda url: log.info("OAuth URL: %s", url))
                return Config.from_oauth(oauth)
            candidates.append(("OAuth", _oauth_cfg))
        if self.app_key and self.app_secret and self.access_token:
            candidates.append(("API Key", lambda: Config.from_apikey(
                app_key=self.app_key, app_secret=self.app_secret,
                access_token=self.access_token, language=lang,
                enable_overnight=True, enable_print_quote_packages=False,
            )))
        if not candidates:
            raise RuntimeError("未配置 Longbridge 凭证")

        last_err: Optional[Exception] = None
        for label, make_cfg in candidates:
            try:
                cfg = make_cfg()
                ctx = await _maybe_await(AsyncQuoteContext.create(cfg, loop_=loop))
                ctx.set_on_quote(self._on_push)
                # 先取一轮 REST，补齐 prev_close 与初始行情，再订阅推送，
                # 避免"首批推送早于 prev_close 缓存"导致涨跌幅为空。
                self._ctx = ctx
                await self._refresh_quotes(emit_initial=True)
                await _maybe_await(ctx.subscribe(symbols, [SubType.Quote]))
            except Exception as e:  # noqa: BLE001
                last_err = e
                self._ctx = None
                log.warning("[%s] %s 认证/订阅失败: %s", self.name, label, str(e)[:120])
                continue
            self._ctx = ctx
            self._connected = True
            self._detail = f"已订阅 {len(symbols)} 个符号（{label}）"
            self._push_status()
            log.info("[%s] 已连接并订阅 %d 个符号（%s）", self.name, len(symbols), label)
            await self._refresh_quotes()
            return
        raise last_err or RuntimeError("Longbridge 连接失败")

    async def _serve(self) -> None:
        """连接正常期间：每 5s 广播 session，每 60s 刷新 prev_close/扩展行情。"""
        last_session_push = 0.0
        while not self._stop:
            now = now_ms()
            if now - last_session_push > 5000:
                self._emit_sessions(now)
                last_session_push = now
            if now - self._last_quote_refresh * 1000 > 60_000:
                try:
                    await self._refresh_quotes()
                except Exception as e:  # noqa: BLE001
                    log.debug("[%s] 刷新报价失败: %s", self.name, e)
            await asyncio.sleep(1)

    def _emit_sessions(self, now: int) -> None:
        if not self._emit:
            return
        for it in self.items:
            self._emit(Tick(
                key=it.key, source=self.name, symbol=it.symbol, market=it.market,
                session=self._session_for(it, now), quality=it.quality or QUALITY_REALTIME,
            ))

    def _session_for(self, item, now: int) -> str:
        """盘前/盘后/夜盘若该品种无成交，则视为休市（不误报延迟）。"""
        cal = schedule_session(self._calendar(item), now)
        if cal in ("pre", "post", "overnight") and self._session_override.get(item.symbol) == SESSION_CLOSED:
            return SESSION_CLOSED
        return cal

    # ---------------- 推送与 REST ----------------

    def _on_push(self, symbol: str, event: Any) -> None:
        item = self.by_symbol.get(symbol)
        if item is None or self._emit is None:
            return
        try:
            last = float(event.last_done)
        except (TypeError, ValueError):
            return
        if last <= 0:
            return  # 无成交的推送，忽略，避免把价格覆盖成 0
        prev = self._prev_close.get(symbol)
        change = ((last / prev - 1) * 100.0) if prev else None
        sess = _SESSION_MAP.get(getattr(event.trade_session, "name", ""), None)
        if sess is None:
            sess = self._session_for(item, now_ms())
        ts = getattr(event, "timestamp", None)
        ts_ms = int(ts.timestamp() * 1000) if isinstance(ts, datetime) else now_ms()
        try:
            volume = float(event.volume)
        except (TypeError, ValueError):
            volume = None
        self._last_msg_ts = now_ms()
        self._emit(Tick(
            key=item.key, source=self.name, symbol=symbol, market=item.market,
            price=last, change_pct=change, volume=volume,
            session=sess, quality=item.quality or QUALITY_REALTIME,
            ts_exchange=ts_ms,
        ))

    async def _refresh_quotes(self, emit_initial: bool = False) -> None:
        if self._ctx is None:
            return
        symbols = list(self.by_symbol.keys())
        resp = await _maybe_await(self._ctx.quote(symbols))
        now = now_ms()
        for q in resp:
            symbol = str(getattr(q, "symbol", ""))
            item = self.by_symbol.get(symbol)
            if item is None:
                continue
            prev = None
            try:
                prev = float(q.prev_close)
                if prev:
                    self._prev_close[symbol] = prev
            except (TypeError, ValueError):
                pass

            # 判定当前扩展时段是否有成交（无成交则视为休市，避免误报延迟）
            cal = schedule_session(self._calendar(item), now)
            ext_attr = {"pre": "pre_market_quote", "post": "post_market_quote",
                        "overnight": "overnight_quote"}.get(cal)
            if ext_attr:
                ext = getattr(q, ext_attr, None)
                try:
                    ext_last = float(ext.last_done) if ext is not None else 0.0
                except (TypeError, ValueError):
                    ext_last = 0.0
                self._session_override[symbol] = SESSION_CLOSED if ext_last <= 0 else cal
            else:
                self._session_override.pop(symbol, None)

            if not emit_initial or self._emit is None:
                continue

            # 初始行情：用 REST 快照先填满表格（推送到达后再逐笔覆盖）
            try:
                last = float(q.last_done)
            except (TypeError, ValueError):
                continue
            if last <= 0:
                continue
            change = ((last / prev - 1) * 100.0) if prev else None
            ts = getattr(q, "timestamp", None)
            ts_ms = int(ts.timestamp() * 1000) if isinstance(ts, datetime) else now
            extra: dict[str, Any] = {}
            for attr, key in (("pre_market_quote", "pre_market"),
                              ("post_market_quote", "post_market"),
                              ("overnight_quote", "overnight")):
                obj = getattr(q, attr, None)
                if obj is None:
                    continue
                try:
                    ets = getattr(obj, "timestamp", None)
                    extra[key] = {
                        "last": float(obj.last_done),
                        "prev_close": float(obj.prev_close) if obj.prev_close else None,
                        "ts": int(ets.timestamp() * 1000) if isinstance(ets, datetime) else None,
                    }
                except (TypeError, ValueError):
                    pass
            self._emit(Tick(
                key=item.key, source=self.name, symbol=symbol, market=item.market,
                price=last, change_pct=change,
                session=self._session_for(item, now),
                quality=item.quality or QUALITY_REALTIME,
                ts_exchange=ts_ms, extra=extra,
            ))
        self._last_quote_refresh = now_ms() / 1000.0
