"""FastAPI 入口：装配数据源、内存快照、WebSocket 推送、/healthz。"""
from __future__ import annotations

from pathlib import Path

import asyncio
import json
import os
import logging
import re
import socket
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
import contextlib
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx

# NixOS can expose a CA bundle that aiohttp/cryptofeed rejects.  Set the
# certifi bundle before Cryptofeed/aiohttp builds their TLS contexts.
try:
    import certifi
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    os.environ.setdefault("REQUESTS_CA_BUNDLE", certifi.where())
except Exception:  # pragma: no cover
    pass

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import alerts as alert_store
from . import calendar_feed
from . import extended_last
from . import user_settings
from . import watchlist
from .alerts import AlertEngine
from .binance_client import BinanceAPIError, BinanceClient, BinanceRealTradingDisabledError, build_client
from .config import (
    MARKET_SESSION_RULES_COVERAGE_START_MS,
    DisplayItem,
    load_config,
)
from .derivatives import DerivativeCollector, DerivativeStore
from .failover import CryptoFailover
from .indicators import (
    EventEngine,
    IndicatorEngine,
    IndicatorSpec,
    SeriesIdentity,
    registry_payload,
    snapshot_state,
)
from .indicators.judge import JUDGE_PLANS, judge_snapshot
from .indicators.types import Candle as IndicatorCandle
from .kline_cache import KlineCache
from .kline_integrity import analyze
from .binance_ratelimit import (
    BinanceRateLimit, BinanceRateLimitError, kline_request_weight,
)
from .binance_gateway import BinanceRequestGateway
from .market_data.ban_registry import BanRegistry
from .market_data.gate import RequestGate
from .kline_db import KlineStore
from .kline_repair import KlineRepairQueue
from .market_data.engine import MarketDataEngine, engine_mode
from .market_data.ccxt_adapter import CcxtAdapter as V2CcxtAdapter
def resolve_quotes_mode(raw_mode: str, *, cryptofeed_enabled: bool) -> tuple[str, bool]:
    """把"是否允许 cryptofeed"折算成实际报价模式。

    返回 (实际模式, 是否降级)。cryptofeed 是 AGPL-3.0（含 §7(b) 附加署名），
    对外提供服务或分发时需要评估；关掉它只影响**报价**，K 线走自有 Binance WS，
    完全不经 cryptofeed。
    """
    mode = (raw_mode or "").strip().lower()
    if mode == "v2" and not cryptofeed_enabled:
        return "off", True
    return mode, False


def _default_v2_quotes_mode() -> str:
    """V2 mode uses Cryptofeed quotes by default when the runtime supports it."""
    if engine_mode() != "v2":
        return "v1"
    import sys
    if sys.version_info < (3, 13):
        return "v1"
    import importlib.util
    return "v2" if importlib.util.find_spec("cryptofeed") is not None else "v1"


from .market_data.freqtrade_adapter import FreqtradeHistoryAdapter
from .market_data.model import Bar
from .market_data.okx_klines import OkxKlineService, OkxKlineStream
from .market_data.source_router import SourceRouter, Tier
from .market_data.quote_source import CryptofeedQuoteSource
from .market_data.cutover import evaluate_quote_cutover
from .market_data.health import health_center_payload
from .market_data.history import audit_kline_series, audit_many, first_repair_gap
from .market_data.history_guard import HistoryGuard, parse_intervals
from .market_data.vision import validate_day
from .market_data.vision_guard import VisionGuard
from .okx_trading import (OkxTradingClient, OkxTradingError, account_summary, build_quick_plan, execute_quick_plan, settings as okx_settings)
from .trading.service import TradingService, TradingServiceError
from .market_data.instruments import instrument_for_source, instruments_for_items
from .market_data.realtime_shadow import RealtimeShadow
from .market_data.scheduler import MarketDataV2Scheduler
from .live_news import EqnNews, OneMsNews
from .market_sessions import all_sessions, session_for
from .news import NewsCollector, NewsStore
from .news.history import HistoryNewsService, HistoryNewsStore
from .news.symbols import normalize_symbol, register_alias
from .paper_trading import PaperTradingEngine
from .paths import cache_dir, env, web_dist
from .premium import premium_batch, premium_for, yahoo_for
from .search import (UNDERLYING_TAG, binance_universe, binance_universe_state,
                     search_binance, search_tencent)
from .health_rules import repair_problems, source_problems
from .sources.binance_futures import BinanceFuturesSource, BinanceUsPerpsSource
from .sources.futures_klines import DAY_AGG_INTERVALS, FuturesKlines, aggregate_rows
from .sources.okx_market import OkxMarketSource
from .sources.hyperliquid_ws import HyperliquidReference
from .watchdog import Watchdog
from .sources.okx_ws import OkxSwapSource
from .sources.stock_cn import CnStockSource, fetch_klines as fetch_cn_klines
from .sources.sina_index_futures import INDEX_FUTURES, fetch_index_futures
from .sources.stock_global import (
    GlobalStockSource,
    current_daily_row,
    fetch_klines_with_source as fetch_global_klines_with_source,
    fetch_extended_quotes,
    fetch_stock_profile,
    fetch_yahoo_extended,
)
from .sources.binance_spot import BinanceSpotSource
from .store import SnapshotStore
from .telegram import TelegramNotifier
from . import tts as tts_service

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-5s [%(name)s] %(message)s",
)
# 降低第三方库噪音
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("websockets").setLevel(logging.WARNING)
log = logging.getLogger("tboard")

WEB_DIST = web_dist()
BINANCE_FAPI = "https://fapi.binance.com"
BINANCE_VISION = "https://data-api.binance.vision"
KLINE_CACHE_TTL = 30
KLINE_STALE_TTL = 900
# 本地优先命中后的尾部增量同步节流（秒）。
# 前端图表按秒级轮询 K 线；不节流会把币安请求权重打满，
# 节流后同一标的同一周期最多 20 秒同步一次尾部。
KLINE_SYNC_INTERVAL_S = 20
# 本地历史短于请求窗口时仍可先返回的最小根数。
# 长周期天然根数少（BTC 的 1y 只有 8 根），按周期给下限。
KLINE_MIN_LOCAL_BARS = 120
KLINE_MIN_LOCAL_BARS_BY_INTERVAL = {"3d": 30, "1w": 30, "1M": 12, "1y": 5}
# 后台补历史的节流窗口（秒）：避免每次切周期都为同一序列重拉全窗口。
KLINE_BACKFILL_INTERVAL_S = 600
KL_INTERVALS = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w", "1M", "1y"}
# 线上构建可执行 `FINPULSE_BUILD_SHA=<git sha>` 启动；未设置时明确标 dev。
APP_VERSION = "2.0.0"
APP_BUILD = env("BUILD_SHA", "") or "dev"


class ClientSender:
    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.pending: deque[tuple[str, str]] = deque()
        self.ready = asyncio.Event()

    def enqueue(self, kind: str, message: str) -> None:
        if kind == "snapshot":
            self.pending = deque(entry for entry in self.pending if entry[0] != kind)
        self.pending.append((kind, message))
        self.ready.set()

    async def run(self) -> None:
        while True:
            await self.ready.wait()
            while self.pending:
                _, message = self.pending.popleft()
                await asyncio.wait_for(self.ws.send_text(message), timeout=10)
            self.ready.clear()


class ConnectionManager:
    def __init__(self) -> None:
        self.active: set[ClientSender] = set()

    async def broadcast(self, payload: dict) -> None:
        if self.active:
            message = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            for sender in self.active:
                sender.enqueue(payload["type"], message)


manager = ConnectionManager()


_reindex_task = None


async def _broadcast_watchlist(store: SnapshotStore) -> None:
    # 只广播 meta（分组/展示项变化）。行情快照由 _broadcaster 每 0.3s 推送，
    # 这里再调用一次全量 snapshot() 属于重复计算，是自选增删卡顿的来源之一。
    await manager.broadcast(store.meta())


def _schedule_news_reindex(news_store) -> None:
    """后台重建资讯 symbol 索引，并合并短时间内的多次增删（不阻塞自选接口）。"""
    global _reindex_task
    if _reindex_task is not None and not _reindex_task.done():
        return

    async def _run() -> None:
        await asyncio.sleep(2.0)
        try:
            await asyncio.to_thread(news_store.reindex_symbols)
        except Exception as exc:  # noqa: BLE001
            log.warning("重建资讯索引失败: %s", exc)

    _reindex_task = asyncio.create_task(_run())


async def _open_news_store():
    """在线程中打开 SQLite；构造器会设置 PRAGMA/建索引，不能阻塞事件循环。

    取消时等待线程真正结束；若连接已建成则先关闭，避免持锁库或 fd 泄漏。
    """
    outcome: dict = {}
    done = threading.Event()

    def worker() -> None:
        try:
            outcome["store"] = NewsStore()
        except BaseException as exc:  # noqa: BLE001 - 交回 async 侧处理
            outcome["error"] = exc
        finally:
            done.set()

    threading.Thread(target=worker, name="tboard-news-open", daemon=True).start()
    try:
        while not done.is_set():
            await asyncio.sleep(0.02)
    except asyncio.CancelledError:
        await asyncio.to_thread(done.wait)
        store = outcome.get("store")
        if store is not None:
            await asyncio.to_thread(store.close)
        raise
    if "error" in outcome:
        raise outcome["error"]
    return outcome["store"]


def _note_news_watchlist_change(state, news_store) -> None:
    """自选变动后安排索引重建；资讯库未就绪时先记下待办。"""
    if news_store is None:
        return
    if getattr(state, "news_ready", False):
        _schedule_news_reindex(news_store)
    else:
        state.news_reindex_pending = True


async def _drain_pending_news_reindex(state, news_store) -> None:
    """资讯就绪前新增的自选，在同一次启动内补跑索引重建。"""
    while getattr(state, "news_reindex_pending", False):
        state.news_reindex_pending = False
        await asyncio.to_thread(news_store.reindex_symbols)


async def _fetch_spot_klines(symbol: str, interval: str, limit: int) -> list:
    client = app.state.http
    params = {"symbol": symbol, "interval": interval, "limit": max(10, min(limit, 1000))}
    gateway = getattr(app.state, "binance_gateway", None)
    if gateway is not None:
        r = await gateway.get(
            f"{BINANCE_VISION}/api/v3/klines", params=params, scope="spot",
            weight=kline_request_weight(params["limit"]))
        data = r.json()
        return data if isinstance(data, list) else []
    limiter: BinanceRateLimit | None = getattr(app.state, "binance_limiter", None)
    if limiter is not None:
        await limiter.acquire()
    r = await client.get(f"{BINANCE_VISION}/api/v3/klines", params=params)
    if limiter is not None:
        limited = limiter.observe_response(
            r.status_code, getattr(r, "headers", None), getattr(r, "text", ""))
        if limited:
            app.state.binance_ban_until = limiter.state.ban_until_ms
    r.raise_for_status()
    data = r.json()
    return data if isinstance(data, list) else []


async def _fallback_klines(item, symbol: str, interval: str, limit: int,
                           spot: bool = False) -> tuple[list, str] | None:
    # Spot 请求的备用源仍是同一个 Spot 端点，失败时重试没有意义。
    if not spot and item is not None and item.market == "crypto":
        # 币安标的只用币安官方数据：不启用 OKX/Gate 等跨交易所替代。
        # 合约被限频时优先走归档+本地库+REST 修复队列（见 contract_fallback）。
        try:
            bars = await _fetch_spot_klines(symbol, "1M" if interval == "1y" else interval, limit)
            if interval == "1y":
                bars = _aggregate_yearly(bars)
            if bars:
                log.info("币安合约 K 线不可用，使用现货备用 %s %s", symbol, interval)
                return bars, "binance-spot"
        except Exception as exc:  # noqa: BLE001
            log.warning("现货备用 K 线失败 %s %s: %r", symbol, interval, exc)
    return None


def _binance_ban_until(text: str) -> int:
    match = re.search(r"banned until (\d{10,})", text or "", re.IGNORECASE)
    return int(match.group(1)) if match else 0


def _trading_error(exc: Exception, *, account_id: str | None = None):
    """交易接口的错误映射：把「还没就绪」和「上游真的坏了」分开。

    账户初始化/同步期间不可用是**正常状态**。历史实现一律回 502，前端按
    「网关错误」渲染，运维也会误判成服务崩溃。这里改成：

    - `not ready`（初始化中、未启用、凭据未就绪）→ 409 + quality=not_ready，
      前端据此显示「正在初始化」而不是「数据异常」；
    - 其余（交易所报错、网络失败）→ 502 + quality=error。
    """
    text = str(exc)
    if isinstance(exc, TradingServiceError) and "not ready" in text:
        return JSONResponse(
            {"quality": "not_ready", "account_id": account_id,
             "error": text, "retryable": True},
            status_code=409)
    return JSONResponse({"quality": "error", "account_id": account_id,
                         "error": text}, status_code=502)


def _kline_response(bars: list, source: str, cache_state: str | None = None):
    headers = {
        "X-Tboard-Kline-Source": source,
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    }
    if cache_state:
        headers["X-Tboard-Kline-Cache"] = cache_state
    return JSONResponse(bars, headers=headers)


def _symbol_base(symbol: str) -> str:
    """BTCUSDT → BTC。只剥计价后缀，不做任何模糊匹配。"""
    text = symbol.upper()
    for suffix in ("USDT", "USDC", "BUSD", "USD"):
        if text.endswith(suffix) and len(text) > len(suffix):
            return text[: -len(suffix)]
    return text


async def _okx_swap_bars(symbol: str, interval: str, limit: int) -> list | None:
    """Binance 完全取不到时的最后兜底：给 OKX **自己的**序列。

    三条纪律：
    1. 不拼接：返回的是 OKX 连续序列，不往 Binance 序列上接尾巴
    2. 不缓存：不进 kline_cache，避免下次被当成 Binance 命中
    3. 必须标注：调用方用 source="okx-swap"，前端会显示「OKX」
    """
    from .market_data.okx_klines import bar_param

    svc = getattr(app.state, "okx_klines", None)
    mapping = _instrument_map()
    if svc is None or mapping is None or bar_param(interval) is None:
        return None
    base = _symbol_base(symbol)
    inst = svc.inst_id(base)
    if inst is None:
        return None
    try:
        await svc.refresh(app.state.http, base, interval, pages=2, min_gap_s=15)
    except Exception as exc:  # noqa: BLE001 - 兜底失败就继续走 503
        log.warning("OKX 兜底拉取失败 %s %s: %r", base, interval, exc)
    bars = app.state.kline_db.load_bars(inst, interval, market="okx_swap")
    if not bars:
        return None
    step = INTERVAL_MS.get(interval, 60_000)
    rows = []
    for ts, r in sorted(bars.items())[-max(10, min(limit, 1500)):]:
        rows.append([ts, r[1], r[2], r[3], r[4], r[5], ts + step - 1,
                     r[6] if len(r) > 6 else None, None, None, None, None])
    return rows


_INSTRUMENT_MAP = None


def _instrument_map():
    """跨所合约映射表（读本地快照）。失败时返回 None，OKX 源会自然不订阅。"""
    global _INSTRUMENT_MAP
    if _INSTRUMENT_MAP is None:
        try:
            from .market_data.instruments_map import InstrumentMap
            _INSTRUMENT_MAP = InstrumentMap.from_snapshot()
        except Exception as exc:  # noqa: BLE001 - 映射缺失不能拖垮启动
            log.warning("合约映射表加载失败（OKX 备用将不订阅）: %s", exc)
            _INSTRUMENT_MAP = False
    return _INSTRUMENT_MAP or None


def build_sources(cfg, store: SnapshotStore, gateway=None, v2_quotes=None,
                  v2_spot_quotes=None):
    items = list(cfg.items.values())
    # V2 报价存在时，原生 WS 源**仍然创建**，但作为备用（不启动）：
    # 之前这里是 `v2_quotes or ...`，等于把原生源彻底丢掉，而 main 又把
    # OKX 切换置空 —— cryptofeed 一挂就没有任何报价路径。见 quote_failover.py。
    native_futures = BinanceFuturesSource(items, store.update_status, gateway=gateway)
    futures = v2_quotes or native_futures
    app.state.quote_standby = native_futures if v2_quotes is not None else None
    spot = v2_spot_quotes or BinanceSpotSource(items, store.update_status, gateway=gateway)
    us_perps = BinanceUsPerpsSource(items, store.update_status, gateway=gateway)
    # OKX 温备用：原生公共 WS，只订核心标的（BTC/ETH/SOL/HYPE）。
    # 默认 active=False —— 连接常开、健康可见，但**不写主行情**，
    # 避免和 Binance 抢同一个展示位；由路由决定何时激活。
    okx = OkxSwapSource(items, store.update_status, _instrument_map())
    cn_stock = CnStockSource(items, store.update_status)
    global_stock = GlobalStockSource(items, store.update_status)
    # Hyperliquid：独立市场参考，只读。不写主行情、不写 Binance/OKX 库。
    hyperliquid = HyperliquidReference(status_cb=store.update_status)
    return [futures, spot, us_perps, okx, cn_stock, global_stock, hyperliquid]


def _format_router_alert(event: dict) -> tuple[str, str]:
    """把路由事件格式化成 (文案, 冷却键)。"""
    state = event.get("state")
    src, dst = event.get("from"), event.get("to")
    stamp = time.strftime("%H:%M:%S", time.localtime(event.get("ts", 0) / 1000))
    if state == "UNAVAILABLE":
        return (f"🚨 行情全部不可用\n原因：{event.get('reason')}\n时间：{stamp}",
                "router:unavailable")
    if dst == "none":
        return (f"🚨 行情源全部失效\n原因：{event.get('reason')}\n时间：{stamp}",
                "router:none")
    if dst == "binance_primary":
        return (f"✅ 行情已恢复\n{dst}（原 {src}）\n原因：{event.get('reason')}\n时间：{stamp}",
                f"router:to:{dst}")
    return (f"⚠️ 行情降级\n{src} → {dst}\n原因：{event.get('reason')}\n时间：{stamp}",
            f"router:to:{dst}")


async def _router_alert(event: dict) -> None:
    """路由事件 → Telegram。发送失败只记日志，绝不影响行情。"""
    telegram = getattr(app.state, "telegram", None)
    if telegram is None or not getattr(telegram, "enabled", False):
        return
    text, key = _format_router_alert(event)
    try:
        await telegram.send_text(text, dedup_key=key, cooldown_s=60.0)
    except Exception as exc:  # noqa: BLE001
        log.warning("行情告警发送失败: %r", exc)


async def _apply_market_mode(mode: str) -> None:
    """切换加密行情来源。

    auto（默认）：币安优先，断开自动切 OKX，币安恢复后自动切回；
    binance / okx：手动固定某个源，不看健康状态。
    """
    failover = getattr(app.state, "failover", None)
    if failover is None:
        return
    await failover.set_mode(mode)


def _snapshot_delta(prev: dict, snap: dict) -> dict | None:
    """只发送变化的 tick/source；无变化返回 None。

    快照 179KB/秒/客户端 中大部分标的不变。服务端每秒做一次轻量 diff，
    客户端把 delta 合并到上一帧，30 秒强制一次全量兜底。
    """
    prev_ticks = prev.get("ticks") or {}
    ticks = snap.get("ticks") or {}
    # 字段级 diff：只发变化的字段，静态字段（key/symbol/label/...）不再每秒重复。
    # 新标的或首次出现时发完整 tick，客户端按字段合并。
    changed: dict[str, dict] = {}
    for key, tick in ticks.items():
        old = prev_ticks.get(key)
        if old is None:
            changed[key] = tick
            continue
        diff: dict = {}
        for field, value in tick.items():
            if field == "extra":
                old_extra = old.get("extra") or {}
                new_extra = value or {}
                extra_diff = {k: v for k, v in new_extra.items()
                              if old_extra.get(k) != v}
                extra_removed = [k for k in old_extra if k not in new_extra]
                if extra_diff:
                    diff["extra"] = extra_diff
                if extra_removed:
                    diff["extra_removed"] = extra_removed
            elif old.get(field) != value:
                diff[field] = value
        if diff:
            changed[key] = diff
    removed = [k for k in prev_ticks if k not in ticks]
    prev_sources = prev.get("sources") or {}
    sources = snap.get("sources") or {}
    changed_sources = {k: v for k, v in sources.items() if prev_sources.get(k) != v}
    if not changed and not removed and not changed_sources:
        return None
    return {
        "type": "snapshot_delta",
        "server_ts": snap.get("server_ts"),
        "ticks": changed,
        "removed": removed,
        "sources": changed_sources,
        "crypto_mode": snap.get("crypto_mode"),
        "tick_count": len(ticks),
    }


async def _broadcaster(store: SnapshotStore) -> None:
    # 前端图表自身限制为 1s 更新，列表无需 3Hz 重渲染；1s 推送显著降低 CPU。
    last_version = -1
    last_ts = 0.0
    last_snapshot: dict | None = None
    last_full = 0.0
    while True:
        await asyncio.sleep(1.0)
        now = time.time() * 1000
        if not manager.active:
            last_snapshot = None
            continue
        if store.version == last_version and now - last_ts <= 3000:
            continue
        payload = store.snapshot()
        last_version = store.version
        last_ts = now
        if last_snapshot is None or time.time() - last_full >= 30:
            await manager.broadcast(payload)
            last_snapshot = payload
            last_full = time.time()
            continue
        delta = _snapshot_delta(last_snapshot, payload)
        if delta is not None:
            await manager.broadcast(delta)
        last_snapshot = payload


def _to_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


async def _coin_info_loop(app) -> None:
    """币安资产接口（币种信息页同源）：市值=价格×流通量，排名按市值排序，24h成交额=qv。"""
    url = "https://www.binance.com/bapi/asset/v2/public/asset-service/product/get-products"
    # 币安 bapi 会拦截默认的 python-httpx User-Agent，带上浏览器 UA 才能取到数据。
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}
    while True:
        try:
            r = None
            last_exc: Exception | None = None
            for attempt in range(3):
                try:
                    # 独立客户端：避免共享连接池里残留的坏连接，并绕过 bapi 的 UA 拦截。
                    async with httpx.AsyncClient(timeout=25, headers=headers) as client:
                        r = await client.get(url)
                        r.raise_for_status()
                    break
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    if attempt < 2:
                        await asyncio.sleep(2)
            if r is None:
                raise last_exc or RuntimeError("empty response")
            rows = (r.json() or {}).get("data") or []
            items: dict[str, dict] = {}
            for row in rows:
                if row.get("q") != "USDT" or row.get("st") != "TRADING":
                    continue
                base = str(row.get("b") or "").upper()
                price = _to_float(row.get("c"))
                cs = _to_float(row.get("cs"))
                qv = _to_float(row.get("qv"))
                if not base or price is None or cs is None:
                    continue
                mcap = price * cs
                if mcap <= 0:
                    continue
                items[base] = {
                    "name": row.get("an") or row.get("adn") or base,
                    "mcap": mcap,
                    "vol24": qv,
                }
            ranked = sorted(items.items(), key=lambda kv: kv[1]["mcap"], reverse=True)
            for idx, (_base, info) in enumerate(ranked, start=1):
                info["rank"] = idx
            app.state.coin_info = items
            app.state.coin_info_ts = int(time.time() * 1000)
            log.info("币种信息已更新: %d 个", len(items))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("币种信息拉取失败: %r", exc)
        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(app: FastAPI):
    watchlist.seed_defaults()
    cfg = load_config()
    store = SnapshotStore(cfg)
    app.state.store = store

    # 行情与 WebSocket 先就绪；资讯（1ms/EQN/归档/RSS）在后台初始化，
    # 不阻塞 /healthz 和第一个行情快照。
    app.state.http = httpx.AsyncClient(timeout=15)
    # 全局币安 REST 限频器：统一权重/并发/封禁状态，取代各模块独立退避。
    # 分域封禁登记：429/418/403/451 分类、按 scope 记录、原子落盘。
    # 后端重启不清除仍然有效的封禁（旧格式会自动迁移）。
    app.state.ban_registry = BanRegistry(path=cache_dir() / "binance_bans.json")
    # 请求闸门：把封禁登记变成 NORMAL/RATE_LIMITED/BANNED/RECOVERING 状态机，
    # 并在解禁后做单探针 + 渐进放量（避免积压任务齐发造成二次封禁）。
    app.state.request_gate = RequestGate(app.state.ban_registry)

    # 私有 REST（账户/下单）与公共 REST 同一 IP 链路，同受封禁约束。
    # 这里在网关建好之后再挂，避免依赖构造顺序。
    if getattr(app.state, "binance", None) is not None:
        app.state.binance.registry = app.state.ban_registry
        app.state.binance.gate = app.state.request_gate
    app.state.binance_gateway = BinanceRequestGateway(
        app.state.http,
        ban_state_path=cache_dir() / "binance_ban.json",
        registry=app.state.ban_registry,
        gate=app.state.request_gate,
    )
    app.state.binance_limiter = app.state.binance_gateway.limiter("futures")
    app.state.binance_ban_until = 0
    # K 线本地持久化 + 缺口修复队列；由 contract_klines 与指标链路共用。
    app.state.kline_db = KlineStore()
    app.state.kline_db.reset_stale_running()
    app.state.kline_repair = KlineRepairQueue(
        app.state.kline_db, app.state.binance_limiter,
        gate=getattr(app.state, "request_gate", None))
    # OKX K 线服务：落库到 market="okx_swap" 的独立命名空间（不碰 Binance 序列）
    app.state.okx_klines = OkxKlineService(
        app.state.kline_db, _instrument_map(), http=app.state.http)

    # OKX K 线实时流：只订核心标的（BTC/ETH/SOL/HYPE × 3m/15m），
    # 保证切到 OKX 时图表是活的，而不是靠轮询。
    _okx_map = _instrument_map()
    _pairs: list[tuple[str, str]] = []
    if _okx_map is not None:
        for _base in ("BTC", "ETH", "SOL", "HYPE"):
            _ref = _okx_map.get(_base, "okx_swap")
            if _ref is not None and _ref.tradable:
                _pairs.extend([(_ref.native_symbol, "3m"), (_ref.native_symbol, "15m")])
    app.state.okx_kline_stream = (OkxKlineStream(
        app.state.okx_klines, _pairs, status_cb=store.update_status)
        if _pairs else None)
    # 归档日文件 T+1 延迟发布时，用币安 REST 按时间范围补齐缺口（全程币安数据源）。
    app.state.contract_klines = FuturesKlines(
        app.state.http, rest_fill=True,
        limiter=app.state.binance_limiter,
        gateway=app.state.binance_gateway,
        kline_db=app.state.kline_db,
        repair=app.state.kline_repair,
        publish=manager.broadcast,
    )
    async def _repair_fetch(symbol: str, market: str, interval: str,
                            start_ts: int, end_ts: int) -> bool:
        return await app.state.contract_klines.fetch_repair_range(
            symbol, interval, start_ts, end_ts, market=market)

    async def _repair_verify(symbol: str, market: str, interval: str,
                             start_ts: int, end_ts: int) -> int:
        return await app.state.contract_klines.missing_in_range(
            symbol, interval, start_ts, end_ts, market=market)

    app.state.kline_repair.set_fetcher(_repair_fetch)
    app.state.kline_repair.set_verifier(_repair_verify)
    app.state.contract_retry_at = 0
    app.state.kline_cache = KlineCache()
    await app.state.kline_repair.start()
    async def _probe_binance_alive() -> bool:
        """轻量探测：weight=1 的 /fapi/v1/ping，用来判断封禁是否已提前解除。"""
        try:
            response = await app.state.http.get(
                "https://fapi.binance.com/fapi/v1/ping", timeout=8)
            alive = response.status_code == 200
        except Exception:  # noqa: BLE001
            return False
        if alive:
            # 必须清全部 scope：只清一个会留下"期货通了、现货还封着"的半死状态。
            gateway = getattr(app.state, "binance_gateway", None)
            if gateway is not None:
                freed = gateway.clear_ban_all()
                if freed:
                    log.info("已清除 %d 个 scope 的封禁状态", freed)
        return alive

    unban_task = asyncio.create_task(
        app.state.binance_limiter.unban_watch(probe=_probe_binance_alive),
        name="binance-unban-watch")

    #: 尾部同步：高周期（1h/4h/1d）只有有人打开图表才会更新，
    #: 没人看就一直停在旧时间。这里定期把「覆盖终点 → 现在」入队修复，
    #: 启动时先跑一次，等于补齐停机期间的数据。
    # 必须覆盖前端 QUICK_INTERVALS 里真正会被打开的全部周期：
    # 漏掉 3m 的后果是 — 用户切到 3m 才去拉，不切就永远停在几天前（实测
    # ETH 3m 尾部滞后 59 小时，因为没人请求过这一档）。
    TAIL_INTERVALS = ("1m", "3m", "5m", "15m", "30m", "1h",
                      "4h", "8h", "12h", "1d")

    async def kline_tail_watch() -> None:
        from .kline_integrity import INTERVAL_MS

        while True:
            try:
                db: KlineStore = app.state.kline_db
                items = list(app.state.store.config.items.values())
                # 现货序列也要补：自选里同时有 BTCUSDT 现货与合约两条，
                # 只补合约会让现货那条停更几天（实测 spot 15m 尾部 6.5 天）。
                targets: list[tuple[str, str]] = []
                for it in items:
                    if it.source in ("binance_futures", "binance_tradifi"):
                        targets.append((it.symbol, "futures"))
                    elif it.source == "binance_spot":
                        targets.append((it.symbol, "spot"))
                queued = 0
                for symbol, mkt in sorted(set(targets)):
                    for interval in TAIL_INTERVALS:
                        step = INTERVAL_MS.get(interval)
                        if not step:
                            continue
                        stats = await asyncio.to_thread(db.bar_stats, symbol, interval, mkt)
                        if not stats["bars"] or stats["coverage_end"] is None:
                            # 空序列不在这里批量种子：97 个标的 × 6 个周期会一次
                            # 产生上千个任务、几十万次下载。首次打开图表时 V1 会
                            # 自己拉；确需批量预热用 tools/backfill_from_vision.py。
                            continue
                        end = stats["coverage_end"]
                        now_ms = int(time.time() * 1000)
                        # 只在明显滞后时才入队，避免每轮都建任务。
                        if now_ms - end < step * 2:
                            continue
                        gap_start = end + step
                        gap_end = ((now_ms // step) - 1) * step
                        if gap_end < gap_start:
                            continue
                        if await asyncio.to_thread(
                                db.enqueue_repair, symbol, interval, gap_start, gap_end,
                                # 优先级 0：尾部补齐不能抢占真正缺口的修复（1+）
                                "tail", priority=0, detail="覆盖终点落后于当前时间",
                                market=mkt):
                            queued += 1
                if queued:
                    log.info("尾部同步：入队 %d 个缺口任务", queued)
                    app.state.kline_repair.wake()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("尾部同步失败: %s", exc)
            await asyncio.sleep(600)

    async def kline_publish_watch() -> None:
        """盯着"昨天的归档"是否发布；一出现就把等它的任务全部解锁。

        "什么时候能补上"的准确答案来自探测，不是猜。探测是 HEAD + TTL 缓存，
        十分钟一次的开销可以忽略；发布后 5 分钟内就能开始补当天数据。
        """
        from datetime import datetime as _dt, timedelta as _td, timezone as _tz
        from .kline_archive import forget_probe, probe_day

        while True:
            try:
                yesterday = (_dt.now(_tz.utc).date() - _td(days=1))
                forget_probe(yesterday)                     # 强制重新探测
                published = await probe_day(app.state.http, yesterday,
                                            market="futures", ttl=0)
                if published:
                    freed = await asyncio.to_thread(
                        app.state.kline_db.unpark_deferred)
                    if freed:
                        log.info("归档 %s 已发布，解锁 %d 个等待任务", yesterday, freed)
                        app.state.kline_repair.wake()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("归档发布探测失败: %s", exc)
            await asyncio.sleep(300)

    async def kline_source_watch() -> None:
        """定期重拉低可信来源（ccxt/ws）占的区间，靠归档/REST 覆盖。

        分批（每轮 20 个序列）是为了不打满 S3/REST：早期 CCXT 写入的历史
        有 1.8 万行、288 个序列，一次性全排会把修复队列堵死。
        """
        while True:
            try:
                queued = await _enqueue_low_trust_repairs(20)
                if queued:
                    log.info("低可信来源重拉：入队 %d 个序列", len(queued))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("低可信来源重拉失败: %s", exc)
            await asyncio.sleep(1200)

    async def kline_maintenance() -> None:
        """周期 checkpoint + 存储告警；不删除任何历史。"""
        while True:
            await asyncio.sleep(1800)
            db: KlineStore = app.state.kline_db
            try:
                await asyncio.to_thread(db.flush)
                await asyncio.to_thread(db.checkpoint)
                stats = await asyncio.to_thread(db.db_stats)
                if stats["disk_free_bytes"] and stats["disk_free_bytes"] < 1_073_741_824:
                    log.warning("K 线库所在磁盘剩余空间不足 1GB: %d bytes",
                                stats["disk_free_bytes"])
                if stats["wal_bytes"] > 256 * 1024 * 1024:
                    log.warning("K 线 WAL 超过 256MB: %d bytes", stats["wal_bytes"])
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("K 线存储维护失败: %s", exc)

    kline_task = asyncio.create_task(kline_maintenance(), name="kline-maintenance")
    tail_task = asyncio.create_task(kline_tail_watch(), name="kline-tail-watch")
    source_task = asyncio.create_task(kline_source_watch(), name="kline-source-watch")
    publish_task = asyncio.create_task(kline_publish_watch(), name="kline-publish-watch")
    app.state.coin_info = {}
    app.state.coin_info_ts = 0
    app.state.started_at = time.time()

    # Market Data V2 is opt-in.  V1 remains default until shadow/contract
    # reports and migration are complete; importing/setting it up is lazy.
    app.state.market_data_v2 = None
    if engine_mode() != "v1":
        try:
            app.state.market_data_v2 = MarketDataEngine(
                kline_db=getattr(app.state, "kline_db", None),
                # 与 V1 共用同一个 Binance 限频器：封禁状态必须共享，
                # 否则 V2 会在封禁窗口里继续发请求。
                adapter=V2CcxtAdapter(limiter=getattr(app.state, "binance_limiter", None)),
                # 方案 A：权威库的实时写入复用 V1 的 K 线 WS feed（同库同表，
                # 已具备断线回补与订阅上限），V2 不再只有「请求时补」。
                feeds=getattr(app.state, "contract_klines", None))
            app.state.market_data_v2_scheduler = None
            log.info("Market Data V2 已初始化: mode=%s", app.state.market_data_v2.mode)
        except Exception as exc:  # noqa: BLE001 - V1 remains usable
            log.warning("Market Data V2 初始化失败（保留 V1）: %s", exc)

    quotes_mode = env("MARKET_DATA_V2_QUOTES", _default_v2_quotes_mode()).lower()
    # cryptofeed 是 AGPL-3.0（含 §7(b) 附加署名条款），对"对外提供服务/分发"的场景
    # 有传染性。设 FINPULSE_CRYPTOFEED=0 可完全关掉它：行情退回自有 Binance WS
    # 与 V1 数据源（K 线本来就不经 cryptofeed）。
    # 注意：env() 会自动加 FINPULSE_ 前缀，写成 env("FINPULSE_CRYPTOFEED")
    # 会去读 FINPULSE_FINPULSE_CRYPTOFEED —— 永远读不到，开关静默失效。
    cryptofeed_enabled = env("CRYPTOFEED", "1").strip().lower() not in (
        "0", "false", "off", "no")
    quotes_mode, downgraded = resolve_quotes_mode(
        quotes_mode, cryptofeed_enabled=cryptofeed_enabled)
    if downgraded:
        log.warning("FINPULSE_CRYPTOFEED=0：已停用 cryptofeed 报价源，"
                    "退回自有 Binance WS（K 线链路不受影响）")
    realtime_mode = env(
        "MARKET_DATA_V2_REALTIME",
        "primary" if quotes_mode == "v2" else "off",
    ).strip().lower()
    app.state.market_data_v2_quote_source = None
    app.state.market_data_v2_spot_source = None
    if (app.state.market_data_v2 is not None and quotes_mode == "v2"):
        all_items = list(app.state.store.config.items.values())
        app.state.market_data_v2_quote_source = CryptofeedQuoteSource(
            all_items, store.update_status, app.state.market_data_v2.adapter,
            # 封禁期间别重启 cryptofeed：它启动要打 exchangeInfo（走自己的
            # aiohttp，绕过限频门），重启一次多一次 418。
            should_pause=lambda: bool(
                getattr(app.state, "ban_registry", None)
                and app.state.ban_registry.blocked("futures")),
            is_legal=lambda: bool(
                getattr(app.state, "ban_registry", None)
                and app.state.ban_registry.legal_blocked("futures")),
            on_recovered=lambda: (
                getattr(app.state, "ban_registry", None)
                and app.state.ban_registry.clear_legal("futures")),
            exchange="binanceusdm", name="binance_futures",
            source_kinds=("binance_futures",),
        )
        if any(it.source == "binance_spot" for it in all_items):
            app.state.market_data_v2_spot_source = CryptofeedQuoteSource(
                all_items, store.update_status, app.state.market_data_v2.adapter,
                exchange="binance", name="binance_spot",
                source_kinds=("binance_spot",),
                is_legal=lambda: bool(
                    getattr(app.state, "ban_registry", None)
                    and (app.state.ban_registry.legal_blocked("spot")
                         or app.state.ban_registry.legal_blocked("futures"))),
                on_recovered=lambda: (
                    getattr(app.state, "ban_registry", None)
                    and (app.state.ban_registry.clear_legal("spot")
                         or app.state.ban_registry.clear_legal("futures"))),
            )
        log.info("V2 Cryptofeed quote sources 已启用（futures/spot）")
    app.state.sources = build_sources(
        cfg, store, app.state.binance_gateway,
        v2_quotes=app.state.market_data_v2_quote_source,
        v2_spot_quotes=app.state.market_data_v2_spot_source,
    )
    app.state.okx_source = next((s for s in app.state.sources if s.name == "okx"), None)
    app.state.failover = None
    for src in app.state.sources:
        if getattr(src, "manual_only", False):
            continue
        try:
            await src.start(store.update_tick)
        except Exception as e:  # noqa: BLE001
            log.error("数据源 %s 启动失败（不影响其他源）: %s", src.name, e)

    # 币安 WS 常开，OKX 只在币安不可用时由控制器拉起；恢复后自动切回。
    if (app.state.market_data_v2_quote_source is not None
            or app.state.market_data_v2_spot_source is not None):
        # 跨交易所切换先不接（OKX 目前只有 REST 轮询，且缺品种映射，
        # 直接切会引入"同名不同合约"的错配风险）。
        # 但**同交易所内的降级必须要有**：cryptofeed 失效 → 原生 Binance WS。
        app.state.failover = None
        standby = getattr(app.state, "quote_standby", None)
        primary = app.state.market_data_v2_quote_source
        okx_src = getattr(app.state, "okx_source", None)
        tiers = []
        if primary is not None:
            tiers.append(Tier("binance_primary", primary))
        if standby is not None:
            tiers.append(Tier(
                "binance_native", standby,
                activate=lambda src=standby: src.start(store.update_tick),
                deactivate=lambda src=standby: src.stop(),
            ))
        if okx_src is not None and hasattr(okx_src, "set_active"):
            tiers.append(Tier(
                "okx", okx_src,
                activate=lambda src=okx_src: src.set_active(True),
                deactivate=lambda src=okx_src: src.set_active(False),
            ))
        if len(tiers) >= 2:
            app.state.quote_router = SourceRouter(tiers, store=store,
                                                  on_event=_router_alert)
            await app.state.quote_router.start()
        else:
            app.state.quote_router = None
        log.info("行情路由：%s", " → ".join(t.name for t in tiers) or "无")
    else:
        app.state.quote_failover = None
        app.state.failover = CryptoFailover(
            store,
            next((s for s in app.state.sources if s.name == "binance_futures"), None),
            app.state.okx_source,
        )
        await app.state.failover.start()

    log.info("已启动 %d 个数据源", len(app.state.sources) - 1)

    if getattr(app.state, "okx_kline_stream", None) is not None:
        await app.state.okx_kline_stream.start()

    # OKX 缺口巡检：每 10 分钟检查核心序列有没有空洞，用 REST 历史补上。
    # WS 断线期间漏掉的根，只有这一步能补回来。
    async def _okx_gap_loop() -> None:
        from .market_data.okx_klines import OkxGapRepair

        repair = OkxGapRepair(app.state.okx_klines, app.state.kline_db)
        pairs = list(_pairs)
        while True:
            await asyncio.sleep(600)
            for inst, interval in pairs:
                try:
                    await repair.repair(app.state.http, inst, interval, pages=3)
                except Exception as exc:  # noqa: BLE001 - 单个失败不影响其他
                    log.warning("OKX 缺口修复失败 %s %s: %r", inst, interval, exc)

    if _pairs:
        app.state.okx_gap_task = asyncio.create_task(_okx_gap_loop(), name="okx-gap-repair")

    # systemd 看门狗：告诉 systemd "启动完成"，之后定期报活。
    # 进程还活着但事件循环卡死时，只有看门狗能发现（Restart=on-failure 看不到）。
    app.state.watchdog = Watchdog(interval_s=20.0)
    await app.state.watchdog.start(ready=True)

    app.state.telegram = TelegramNotifier(app.state.http)
    await app.state.telegram.start()

    async def push_news(payload: dict) -> None:
        await manager.broadcast(payload)
        notifier = getattr(app.state, "telegram", None)
        if notifier is not None:
            notifier.handle(payload)

    app.state.live_news = None
    app.state.eqn_news = None
    app.state.news_store = None
    app.state.news_collector = None
    app.state.news_history = None
    app.state.news_history_store = None
    app.state.news_ready = False
    app.state.news_ready_epoch = 0.0
    app.state.news_reindex_pending = False

    app.state.alert_engine = AlertEngine(store, manager.broadcast)
    await app.state.alert_engine.start()
    log.info("提醒引擎已启动: %s", alert_store.path())

    app.state.paper = PaperTradingEngine(store)
    log.info("模拟交易引擎已启动: %s", app.state.paper.state_path)

    allowed = {part.strip().upper() for part in
               env("MARKET_DATA_V2_SYMBOLS", "BTCUSDT,ETHUSDT,SOLUSDT").split(",")
               if part.strip()}
    # 衍生品数据（OI / 资金费率 / 多空比 / 强平）。
    # 全部数据源都由 DERIVATIVES 一个开关控制：用户不用这些指标时直接关掉，
    # 既省币安 REST 权重（418 限频的主要来源），也避免无用请求。
    derivatives_on = env("DERIVATIVES", "1") not in ("0", "false", "no")
    app.state.derivative_store = DerivativeStore()
    app.state.indicator_engine = IndicatorEngine()
    app.state.event_engine = EventEngine()
    app.state.derivatives = None
    if derivatives_on:
        perp_symbols = sorted({
            it.symbol for it in store.config.items.values() if it.source == "binance_futures"
        })
        v2_active = (app.state.market_data_v2 is not None
                     and engine_mode() == "v2")
        app.state.derivatives = DerivativeCollector(
            app.state.derivative_store, app.state.http, perp_symbols,
            gateway=app.state.binance_gateway,
            # In v2 mode OI/funding have exactly one writer: the V2 scheduler.
            # V1 keeps only its liquidation WS collector.
            collect_oi=not v2_active,
            collect_funding=not v2_active,
            # In primary realtime mode Cryptofeed owns liquidations; V1 must not
            # run a second forceOrder WS writer.
            enable_liquidation=not (v2_active and realtime_mode == "primary"),
        )
        await app.state.derivatives.start()
        log.info("衍生品采集已启动：%d 个永续标的", len(perp_symbols))

    if (app.state.market_data_v2 is not None
            and engine_mode() == "v2"
            and derivatives_on
            and env("MARKET_DATA_V2_SYNC", "1") not in ("0", "false", "no")):
        def _v2_perp_instruments():
            items = list(app.state.store.config.items.values())
            return [inst for inst in instruments_for_items(items)
                    if inst.is_perp and inst.native_symbol in allowed]

        app.state.market_data_v2_scheduler = MarketDataV2Scheduler(
            app.state.market_data_v2, _v2_perp_instruments)
        await app.state.market_data_v2_scheduler.start()
        log.info("Market Data V2 后台同步标的: %s", sorted(allowed))

        # 预热：给后台同步的标的挂上 5m 实时 K 线流，让权威库在没有打开图表时
        # 也是更新的（否则 /api/kline-health 会把「没人请求的那几分钟」报成缺口）。
        # 订阅有 LRU 上限，这里只预热后台同步的那几只，不铺满全部自选。
        async def _prewarm_kline_feeds() -> None:
            feeds = getattr(app.state, "contract_klines", None)
            if feeds is None:
                return
            while True:
                for inst in _v2_perp_instruments()[:6]:
                    try:
                        # 幂等：feed 因空闲被回收后会在这里重新挂上，
                        # 保证「没打开图表时权威库也在更新」。
                        await feeds.ensure_feed(inst.native_symbol, "5m")
                    except Exception as exc:  # noqa: BLE001 - 预热失败不影响主流程
                        log.debug("预热 K 线 WS 失败 %s: %s", inst.native_symbol, exc)
                await asyncio.sleep(90)

        app.state.v2_kline_prewarm = asyncio.create_task(
            _prewarm_kline_feeds(), name="v2-kline-prewarm")

    app.state.market_data_v2_history_guard = None
    if (app.state.market_data_v2 is not None
            and env("MARKET_DATA_V2_HISTORY_GUARD", "1") not in ("0", "false", "no")):
        app.state.market_data_v2_history_guard = HistoryGuard(
            app.state.kline_db, app.state.kline_repair, sorted(allowed),
            parse_intervals(env("MARKET_DATA_V2_HISTORY_GUARD_INTERVALS", "")),
            scan_interval_s=1800,
        )
        await app.state.market_data_v2_history_guard.start()

    app.state.market_data_v2_vision_guard = None
    if (app.state.market_data_v2 is not None
            and env("MARKET_DATA_V2_VISION_GUARD", "1") not in ("0", "false", "no")):
        app.state.market_data_v2_vision_guard = VisionGuard(
            app.state.http, app.state.kline_db, app.state.market_data_v2.store,
            sorted(allowed), interval="5m", scan_interval_s=21600,
        )
        await app.state.market_data_v2_vision_guard.start()

    app.state.market_data_v2_realtime = None
    if (app.state.market_data_v2 is not None
            and realtime_mode in ("shadow", "primary")
            and cryptofeed_enabled):
        shadow_instruments = [
            inst for inst in instruments_for_items(
                list(app.state.store.config.items.values()))
            if inst.is_perp and inst.native_symbol in allowed
        ]
        primary = realtime_mode == "primary"
        tick_keys: dict[str, list[str]] = {}
        for item in app.state.store.config.items.values():
            if item.source == "binance_futures":
                tick_keys.setdefault(item.symbol, []).append(item.key)
        app.state.market_data_v2_realtime = RealtimeShadow(
            shadow_instruments,
            # 关了衍生品就不再订强平频道；primary 模式下原本只订 liquidations，
            # 关掉后这一路 WS 完全不需要。
            channels=["liquidations"] if (primary and derivatives_on) else ["trades"],
            store=app.state.market_data_v2.store,
            authoritative=primary,
            snapshot_provider=None if primary else app.state.store.snapshot,
            tick_keys=tick_keys,
        )
        await app.state.market_data_v2_realtime.start()
        log.info("Cryptofeed 实时流已启动：%s", "primary/liquidations" if primary else "shadow/trades")

    app.state.binance = build_client(cfg)
    log.info("币安 API 客户端已启动: mode=%s ready=%s", app.state.binance.mode_label, app.state.binance.ready)

    async def paper_limit_loop() -> None:
        while True:
            try:
                await asyncio.sleep(2.0)
                app.state.paper.update_limit_orders()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.debug("模拟交易限价单检查失败: %s", exc)

    task = asyncio.create_task(_broadcaster(store), name="broadcaster")
    coin_task = asyncio.create_task(_coin_info_loop(app), name="coin-info")
    paper_task = asyncio.create_task(paper_limit_loop(), name="paper-limit")

    async def init_news() -> None:
        """并行初始化实时资讯与本地资讯库；任一部分失败都不影响行情。"""
        live = OneMsNews(app.state.http, push_news)
        eqn = EqnNews(app.state.http, push_news)
        app.state.live_news = live
        app.state.eqn_news = eqn

        async def start_collector() -> None:
            try:
                # 构造 SQLite 也会建表/设 PRAGMA；放到可等待退出的线程里。
                news_store = await _open_news_store()
                collector = NewsCollector(news_store)
                # 先挂到 state，关闭时才能停止/等待工作线程。
                app.state.news_store = news_store
                app.state.news_collector = collector
                await collector.start()      # 归档导入 + prune + 后台轮询任务
                # 启动窗口内新增的自选可能在归档导入之后才写入别名表；
                # 这里同步补跑，保证同一次启动内历史文章即可查询。
                await _drain_pending_news_reindex(app.state, news_store)
                history_store = await asyncio.to_thread(
                    HistoryNewsStore, news_store.db_path)
                app.state.news_history_store = history_store
                app.state.news_history = HistoryNewsService(history_store, app.state.http)
                app.state.news_ready_epoch = time.time()
                app.state.news_ready = True
                if app.state.news_reindex_pending:
                    _schedule_news_reindex(news_store)
                log.info("资讯服务已启动: %s", news_store.db_path)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - 资讯失败不影响行情
                log.exception("资讯服务启动失败（行情不受影响）: %s", e)

        jobs = [("1ms", live.start()), ("eqn", eqn.start()), ("local", start_collector())]
        results = await asyncio.gather(*(coro for _, coro in jobs), return_exceptions=True)
        for (name, _), result in zip(jobs, results):
            if isinstance(result, Exception) and not isinstance(result, asyncio.CancelledError):
                log.warning("资讯子任务 %s 初始化异常: %s", name, result)

    app.state.trading_service = None
    if env("TRADING_V1_ENABLED", "0").lower() in ("1", "true", "yes", "on"):
        try:
            def _paper_price(symbol: str):
                base = str(symbol).split("/", 1)[0]
                quote = str(symbol).split("/", 1)[1].split(":", 1)[0]
                target = f"{base}{quote}".upper()
                item = next((it for it in store.config.items.values()
                             if it.symbol.upper() == target), None)
                if item is None:
                    raise RuntimeError(f"paper price symbol not found: {symbol}")
                tick = (store.snapshot().get("ticks") or {}).get(item.key) or {}
                price = tick.get("price")
                if price is None:
                    raise RuntimeError(f"paper price unavailable: {symbol}")
                return price, tick.get("ts_exchange") or tick.get("ts_recv")
            app.state.trading_service = TradingService.from_env(price_provider=_paper_price)
            await app.state.trading_service.start()
            log.info("Trading V1 service 已启动")
        except Exception as exc:  # noqa: BLE001 - trading failure must not stop market data
            log.exception("Trading V1 启动失败（行情不受影响）: %s", exc)
            failed = app.state.trading_service
            if failed is not None:
                try:
                    await failed.stop()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    failed.repo.close()
                except Exception:  # noqa: BLE001
                    pass
            app.state.trading_service = None

    news_task = asyncio.create_task(init_news(), name="news-init")
    try:
        yield
    finally:
        task.cancel()
        coin_task.cancel()
        paper_task.cancel()
        news_task.cancel()
        unban_task.cancel()
        kline_task.cancel()
        await asyncio.gather(task, coin_task, paper_task, news_task, unban_task,
                             kline_task, return_exceptions=True)
        if getattr(app.state, "kline_repair", None) is not None:
            await app.state.kline_repair.stop()
        if getattr(app.state, "binance_gateway", None) is not None:
            await app.state.binance_gateway.close()
        if getattr(app.state, "alert_engine", None) is not None:
            await app.state.alert_engine.stop()
        if getattr(app.state, "live_news", None) is not None:
            await app.state.live_news.stop()
        if getattr(app.state, "eqn_news", None) is not None:
            await app.state.eqn_news.stop()
        if getattr(app.state, "telegram", None) is not None:
            await app.state.telegram.stop()
        if getattr(app.state, "news_collector", None) is not None:
            await app.state.news_collector.stop()
        if getattr(app.state, "news_history", None) is not None:
            await app.state.news_history.stop()
        if getattr(app.state, "news_history_store", None) is not None:
            await asyncio.to_thread(app.state.news_history_store.close)
        if getattr(app.state, "news_store", None) is not None:
            # close() 自带锁；放到线程里，确保归档导入等 SQLite 工作线程
            # 退出后再关闭连接，也不阻塞事件循环。
            await asyncio.to_thread(app.state.news_store.close)
        app.state.news_ready = False
        if getattr(app.state, "market_data_v2_vision_guard", None) is not None:
            await app.state.market_data_v2_vision_guard.stop()
        prewarm = getattr(app.state, "v2_kline_prewarm", None)
        if prewarm is not None:
            prewarm.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await prewarm
        if getattr(app.state, "market_data_v2_history_guard", None) is not None:
            await app.state.market_data_v2_history_guard.stop()
        if getattr(app.state, "watchdog", None) is not None:
            await app.state.watchdog.stop()
        if getattr(app.state, "okx_gap_task", None) is not None:
            app.state.okx_gap_task.cancel()
            await asyncio.gather(app.state.okx_gap_task, return_exceptions=True)
        if getattr(app.state, "okx_kline_stream", None) is not None:
            await app.state.okx_kline_stream.stop()
        if getattr(app.state, "quote_router", None) is not None:
            await app.state.quote_router.stop()
        if getattr(app.state, "market_data_v2_realtime", None) is not None:
            await app.state.market_data_v2_realtime.stop()
        if getattr(app.state, "market_data_v2_scheduler", None) is not None:
            await app.state.market_data_v2_scheduler.stop()
        if getattr(app.state, "market_data_v2", None) is not None:
            await app.state.market_data_v2.close()
        await app.state.contract_klines.close()
        if getattr(app.state, "kline_db", None) is not None:
            await asyncio.to_thread(app.state.kline_db.close)
        # 先停切换控制器，避免它在我们关数据源时又拉起 OKX。
        if getattr(app.state, "failover", None) is not None:
            await app.state.failover.stop()
        if getattr(app.state, "derivatives", None) is not None:
            await app.state.derivatives.stop()
        if getattr(app.state, "derivative_store", None) is not None:
            await asyncio.to_thread(app.state.derivative_store.close)
        if getattr(app.state, "trading_service", None) is not None:
            try:
                await app.state.trading_service.stop()
            except Exception as exc:  # noqa: BLE001
                log.warning("Trading V1 停止失败: %s", exc)
        await app.state.http.aclose()
        if getattr(app.state, "binance", None) is not None:
            await app.state.binance.close()
        for src in reversed(app.state.sources):
            try:
                await src.stop()
            except Exception as e:  # noqa: BLE001
                log.debug("停止 %s 失败: %s", src.name, e)


# ---------------------------------------------------------------------------
# 本地安全边界：Host / Origin 校验
#
# 默认宽松（FINPULSE_STRICT_ORIGIN=0）：无 Origin 的本地工具（curl / systemd）、
# Electron 的 http://127.0.0.1:8765 与 file:// / null origin、全部 GET 与 WS
# 握手均照常放行；只拒绝带明确外部 Origin 的写请求（跨站 POST/PUT/DELETE）。
# 严格模式（FINPULSE_STRICT_ORIGIN=1）额外校验 Host 与所有请求的 Origin。
# ---------------------------------------------------------------------------
_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_GUARD_BYPASS_PATHS = frozenset({"/healthz"})


@lru_cache(maxsize=1)
def _local_hostname() -> str:
    """本机主机名（允许本机进程用它访问，避免严格模式误伤）。"""
    try:
        return socket.gethostname().strip().lower()
    except OSError:  # pragma: no cover - 极端环境
        return ""


def _allowed_hosts() -> frozenset[str]:
    """本机 Host / Origin 白名单；端口不参与比较。"""
    hosts = {"127.0.0.1", "localhost", "::1", "[::1]"}
    name = _local_hostname()
    if name:
        hosts.add(name)
    # 允许按需扩展（例如局域网内固定的另一台设备），默认空。
    for extra in env("ALLOWED_HOSTS", "").split(","):
        value = extra.strip().lower()
        if value:
            hosts.add(value)
    return frozenset(hosts)


def _host_allowed(host_header: str, allowed: frozenset[str] | None = None) -> bool:
    """校验 Host 头（可带端口；IPv6 形如 [::1]:8765）。"""
    value = (host_header or "").strip().lower()
    if not value:
        return False
    if value.startswith("["):
        host = value.split("]", 1)[0] + "]"
    elif value.count(":") == 1:
        host = value.rsplit(":", 1)[0]
    else:
        host = value
    return host in (allowed if allowed is not None else _allowed_hosts())


def _origin_allowed(origin: str, allowed: frozenset[str] | None = None) -> bool:
    """校验 Origin；缺失 / null / file:// 视为本地可信源（Electron/curl）。"""
    value = (origin or "").strip().lower()
    if not value or value == "null" or value.startswith("file://"):
        return True
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https"):
        return False
    return (parts.hostname or "").lower() in (allowed if allowed is not None else _allowed_hosts())


def _strict_origin_enabled() -> bool:
    """FINPULSE_STRICT_ORIGIN=1 才启用严格校验，缺省保持原有可用行为。"""
    return env("STRICT_ORIGIN", "0").strip().lower() not in ("", "0", "false", "no")


def _origin_guard_verdict(method: str, host: str, origin: str, strict: bool) -> str | None:
    """返回拒绝原因（bad_host / bad_origin），None 表示放行。纯逻辑，便于单测。"""
    allowed = _allowed_hosts()
    if strict:
        # 缺少 Host（HTTP/1.0 客户端）不拦截，避免探活脚本受影响。
        if host and not _host_allowed(host, allowed):
            return "bad_host"
        if not _origin_allowed(origin, allowed):
            return "bad_origin"
        return None
    # 宽松模式：GET / HEAD / OPTIONS / WS 一律放行；无 Origin 放行；
    # 只拒绝明确的跨站写请求，浏览器不会省略这类请求的 Origin。
    if method.upper() in _WRITE_METHODS and origin and not _origin_allowed(origin, allowed):
        return "bad_origin"
    return None


app = FastAPI(title="FINPULSE", lifespan=lifespan)


@app.exception_handler(TradingServiceError)
async def _trading_service_error_handler(request: Request, exc: TradingServiceError):
    """交易服务异常的统一出口。

    没有这层时，未被各路由 try/except 捕获的 TradingServiceError 会冒成
    FastAPI 的 500（响应体是框架默认结构），前端与运维都读不懂；有了它，
    「账户还没就绪」稳定映射成 409 + quality=not_ready，其余保持错误体一致。
    """
    return _trading_error(exc, account_id=request.path_params.get("account_id"))


@app.middleware("http")
async def local_origin_guard(request: Request, call_next):
    """轻量本地边界中间件；不引入 CORS 依赖，不改变前端同源请求路径。"""
    path = request.url.path
    # 探活与同源静态资源绝不拦截：systemd / curl / Electron 都依赖它们。
    if path in _GUARD_BYPASS_PATHS or path.startswith("/assets/"):
        return await call_next(request)
    verdict = _origin_guard_verdict(
        request.method,
        request.headers.get("host", ""),
        request.headers.get("origin", ""),
        _strict_origin_enabled(),
    )
    if verdict is not None:
        log.warning("本地边界拒绝 %s %s: %s", request.method, path, verdict)
        return JSONResponse({"error": f"blocked: {verdict}"}, status_code=403)
    return await call_next(request)


_WEB_ASSETS = WEB_DIST / "assets"
if _WEB_ASSETS.exists():
    app.mount("/assets", StaticFiles(directory=str(_WEB_ASSETS)), name="web-assets")


@app.get("/ui.html")
async def ui_gallery():
    """Second, non-production entry for the UI kit gallery."""
    path = WEB_DIST / "ui.html"
    if path.exists():
        return FileResponse(str(path), headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        })
    return JSONResponse({"error": "web/dist/ui.html 未构建"}, status_code=503)


@app.get("/")
async def index():
    if (WEB_DIST / "index.html").exists():
        return FileResponse(str(WEB_DIST / "index.html"), headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        })
    return JSONResponse({"error": "web/dist 未构建，请先运行 cd web && pnpm build"}, status_code=503)


def _aggregate_yearly(bars: list) -> list:
    """把月度 K 线合并为年度 K 线（1y 周期）。"""
    out: list = []
    cur_year: int | None = None
    for b in bars:
        try:
            ts = int(b[0])
        except (TypeError, ValueError, IndexError):
            continue
        year = datetime.fromtimestamp(ts / 1000, timezone.utc).year
        if cur_year != year:
            out.append(list(b))
            cur_year = year
            continue
        agg = out[-1]
        try:
            agg[2] = max(float(agg[2]), float(b[2]))  # high
        except (TypeError, ValueError, IndexError):
            pass
        try:
            agg[3] = min(float(agg[3]), float(b[3]))  # low
        except (TypeError, ValueError, IndexError):
            pass
        agg[4] = b[4]  # close
        if len(b) > 6 and b[6] is not None:
            agg[6] = b[6]  # close time
        for idx in (5, 7, 8, 9, 10):
            try:
                if b[idx] is None:
                    continue
                agg[idx] = float(agg[idx]) + float(b[idx])
            except (TypeError, ValueError, IndexError):
                pass
    return out


def _has_internal_gap(rows: list, interval: str) -> bool:
    """本地窗口内是否有真实的内部缺口；尾部未收盘的一根不算缺口。"""
    if len(rows) < 2:
        return False
    step = INTERVAL_MS.get(interval, 60_000)
    timestamps = sorted(int(row[0]) for row in rows)
    for prev, current in zip(timestamps, timestamps[1:]):
        if current - prev > step * 1.5:
            return True
    return False


async def _local_bars(symbol: str, interval: str, limit: int,
                      market: str = "futures") -> list:
    """从本地库读取最近的 K 线；覆盖不足或数据过旧时返回空列表。

    `market` 严格隔离 Spot 与 Futures：两条序列即使 symbol/interval 相同，
    也不能互相命中或覆盖。
    """
    db = getattr(app.state, "kline_db", None)
    if db is None:
        return []
    try:
        rows = await asyncio.to_thread(
            db.load_recent, symbol, interval, limit, market=market)
    except Exception as exc:  # noqa: BLE001 - 本地库异常不应影响取数
        log.debug("读取本地 K 线失败 %s %s %s: %s", market, symbol, interval, exc)
        return []
    if not rows:
        return []
    step = INTERVAL_MS.get(interval, 60_000)
    now_ms = int(time.time() * 1000)
    newest = max(rows)
    # 最新一根必须是当前周期或紧邻上一个周期；同步失败导致本地数据过期时
    # 不再拿旧数据兜底，回落到上游取数。
    # 允许一个周期 + 30 秒的尾部滞后：周期刚切换的瞬间最新一根尚未落库，
    # 不应因此回源重拉整个窗口；后台 sync_tail 会在 20 秒内补上。
    if newest + step + 30_000 < now_ms:
        return []
    # 新上市标的（或上游本来就只有这么多根）永远凑不满 limit；此时继续回源
    # 只会让每次切换周期都等几秒。只要本地已有一段可用且新鲜的历史就先返回，
    # 空档由后台补齐，前端可见范围（55~150 根）不受影响。
    floor = KLINE_MIN_LOCAL_BARS_BY_INTERVAL.get(interval, KLINE_MIN_LOCAL_BARS)
    if len(rows) < min(limit, floor):
        return []
    # 读取侧统一聚合：既兜底旧版本"日线写进周/月/年"的脏数据，也把
    # Binance 原生 1y（从上市月起算）规整到自然年桶。已聚合的数据再聚合是幂等的。
    if interval in DAY_AGG_INTERVALS:
        return aggregate_rows([rows[ts] for ts in sorted(rows)], interval)
    return [rows[ts] for ts in sorted(rows)]


def _schedule_history_backfill(symbol: str, interval: str, limit: int,
                                market: str = "futures") -> None:
    """本地历史不足请求窗口时，后台补齐，不阻塞本次响应。

    新上市标的的上游本来就只有几百根；按窗口节流，避免反复空拉。
    """
    engine: FuturesKlines | None = getattr(app.state, "contract_klines", None)
    if engine is None:
        return
    key = f"{market}|{symbol}|{interval}"
    pending = getattr(app.state, "kline_backfill_tasks", None)
    if pending is None:
        pending = app.state.kline_backfill_tasks = {}
    task = pending.get(key)
    if task is not None and not task.done():
        return
    last = getattr(app.state, "kline_backfill_at", None)
    if last is None:
        last = app.state.kline_backfill_at = {}
    now = time.monotonic()
    if now - last.get(key, 0.0) < KLINE_BACKFILL_INTERVAL_S:
        return
    last[key] = now

    async def backfill() -> None:
        try:
            await engine.sync_tail(symbol, interval, count=limit, market=market)
        except Exception as exc:  # noqa: BLE001 - 补齐失败不影响已有历史
            log.debug("K 线历史补齐失败 %s %s %s: %s", market, symbol, interval, exc)

    pending[key] = asyncio.create_task(
        backfill(), name=f"kline-backfill-{symbol}-{interval}")


async def _schedule_local_sync(symbol: str, interval: str, rows: list,
                               market: str = "futures") -> None:
    """本地优先命中后：后台增量同步尾部 + 对本地数据做缺口检测入队。

    不阻塞响应；按 (market, symbol, interval) 节流，避免前端高频轮询
    把币安请求权重打满。
    """
    engine: FuturesKlines | None = getattr(app.state, "contract_klines", None)
    if engine is None:
        return
    # 完整性分析会遍历全部行并逐缺口写 repair_tasks；放线程，避免卡住请求。
    await asyncio.to_thread(engine.detect_gaps_in, symbol, interval, rows,
                            priority=1, market=market)
    key = f"{market}|{symbol}|{interval}"
    pending = getattr(app.state, "kline_sync_tasks", None)
    if pending is None:
        pending = app.state.kline_sync_tasks = {}
    if key in pending and not pending[key].done():
        return
    # 节流：同一标的同一周期在窗口内只同步一次尾部。
    last = getattr(app.state, "kline_sync_at", None)
    if last is None:
        last = app.state.kline_sync_at = {}
    now = time.monotonic()
    if now - last.get(key, 0.0) < KLINE_SYNC_INTERVAL_S:
        return
    last[key] = now

    async def sync() -> None:
        try:
            await engine.sync_tail(symbol, interval, count=30, market=market)
        except Exception as exc:  # noqa: BLE001 - 同步失败不影响已有本地数据
            log.debug("本地 K 线增量同步失败 %s %s %s: %s", market, symbol, interval, exc)

    task = asyncio.create_task(sync(), name=f"kline-sync-{symbol}-{interval}")
    pending[key] = task


def _v2_engine():
    return getattr(app.state, "market_data_v2", None)


def _freqtrade_adapter() -> FreqtradeHistoryAdapter:
    datadir = env("FREQTRADE_DATADIR", "") or str(cache_dir() / "freqtrade-data")
    return FreqtradeHistoryAdapter(Path(datadir))


def _v2_instrument(symbol: str, *, spot: bool = False):
    store = getattr(app.state, "store", None)
    if store is None:
        return None
    preferred = "binance_spot" if spot else "binance_futures"
    items = list(store.config.items.values())
    item = next((it for it in items if it.symbol == symbol and it.source == preferred), None)
    if item is None:
        # 严格匹配，不做"放宽到其他市场"。曾经这里会退到 spot/okx：
        # 自选里少了首选条目时，请求 spot=false 会拿到现货序列（或 OKX 的
        # native_symbol），价格差 0.04% 级别却完全不同的序列 —— 静默错数据。
        # 找不到就返回 None，让调用方走 V1 的精确路径（spot 参数显式控制）。
        log.debug("V2 无精确标的 %s（preferred=%s），回退 V1", symbol, preferred)
        return None
    return instrument_for_source(item.symbol, item.source)


def _bar_to_kline(bar, interval: str) -> list:
    step = INTERVAL_MS.get(interval, 60_000)
    return [bar.ts, bar.open, bar.high, bar.low, bar.close, bar.volume,
            bar.ts + step - 1, bar.quote_volume, bar.trades,
            bar.taker_buy_base, bar.taker_buy_quote, None]


@app.get("/api/markets/heatmap")
async def api_markets_heatmap(market: str = "us", limit: int = 600):
    """全市场热力图快照（美股/加密全量；A股/港股视数据源可用性）。

    返回的是**第三方站点的公开快照**，不是 FP 逐笔校验过的行情：
    美股为延迟数据，字段里带 delayed 标记，前端必须如实展示。
    """
    from app import markets_universe  # 局部导入，避免循环依赖

    payload = await markets_universe.snapshot(app.state.http, market)
    if not payload.get("available"):
        return JSONResponse({
            "available": False,
            "reason": payload.get("reason", "unavailable"),
            "market": market,
            "rows": [],
        })
    rows = sorted(payload["rows"], key=lambda r: -r["weight"])
    cap = max(50, min(int(limit), 2000))
    return JSONResponse({
        "available": True,
        "market": market,
        "source": payload.get("source"),
        "delayed": payload.get("delayed", True),
        "stale": payload.get("stale", False),
        "asOf": payload.get("asOf"),
        "total": payload.get("total", len(rows)),
        "rows": rows[:cap],
    })


@app.get("/api/stock-profile")
async def api_stock_profile(symbol: str, market: str):
    """A股/港股公司资料（东方财富 F10），供详情窗使用。"""
    store: SnapshotStore = app.state.store
    item = next((it for it in store.config.items.values()
                 if it.symbol == symbol and it.market == market), None)
    if item is None or item.source not in ("cn_stock", "global_stock") or market not in ("cn", "hk"):
        return JSONResponse({"available": False, "reason": "not_supported"})
    profile = await fetch_stock_profile(app.state.http, item)
    if not profile:
        return JSONResponse({"available": False, "reason": "no_profile"})
    return JSONResponse(profile)


@app.get("/api/extended")
async def api_extended(symbol: str):
    """美股盘前/盘后扩展行情（Yahoo 1m 兜底），只读真实成交。"""
    store: SnapshotStore = app.state.store
    item = next((it for it in store.config.items.values() if it.symbol == symbol), None)
    if item is None or item.source != "global_stock" or item.market != "us":
        return JSONResponse({"available": False, "reason": "not_us_stock"})
    quote = await fetch_yahoo_extended(app.state.http, item)
    if not quote:
        return JSONResponse({"available": False, "reason": "no_extended"})
    return JSONResponse({"available": True, **quote})


_LAST_MAX_AGE_DAYS = 7
_LAST_FALLBACK_LIMIT = 8


async def _last_extended_quotes(key_ticker: dict[str, str],
                               stock_keys: set[str]) -> dict[str, dict]:
    """组装「最近一次扩展时段」行情，供休市/本时段无数据时展示历史值。

    先一次性读入磁盘缓存（避免每个 key 各读一遍文件）；未命中且该 key 是美股
    正股时，才用 Yahoo 兜底，单次请求最多 8 个 ticker、并发 2；合约不做兜底，
    避免上百个合约把 Yahoo 打爆。任何失败只返回已拿到的部分。
    """
    max_age_ms = _LAST_MAX_AGE_DAYS * 86_400_000
    now = time.time()
    now_ms = int(now * 1000)
    try:
        cached = (await asyncio.to_thread(extended_last.load)).get("items", {})
    except Exception as exc:  # noqa: BLE001 - 缓存读取失败只影响兜底
        log.warning("读取最近扩展时段缓存失败: %r", exc)
        cached = {}
    last: dict[str, dict] = {}
    missing: list[tuple[str, str]] = []
    for key, ticker in key_ticker.items():
        row = cached.get(ticker)
        if row is not None and now_ms - int(row.get("quote_ts") or 0) <= max_age_ms:
            public = extended_last.as_public(row, now=now)
            if public:
                last[key] = public
                continue
        if key in stock_keys:
            missing.append((key, ticker))
    if not missing:
        return last
    # 同一 ticker 被多个 key 引用时只请求一次；合约永远不进入这里。
    targets: list[str] = []
    for _key, ticker in missing:
        if ticker not in targets and len(targets) < _LAST_FALLBACK_LIMIT:
            targets.append(ticker)
    semaphore = asyncio.Semaphore(2)
    fetched: dict[str, dict] = {}

    async def fetch_one(ticker: str) -> None:
        async with semaphore:
            try:
                quote = await fetch_yahoo_extended(
                    app.state.http, SimpleNamespace(market="us", symbol=ticker),
                )
            except Exception as exc:  # noqa: BLE001 - 单只失败只丢这一只
                log.debug("Yahoo 兜底扩展行情失败 %s: %r", ticker, exc)
                return
            if quote:
                fetched[ticker] = quote

    await asyncio.gather(*(fetch_one(ticker) for ticker in targets))
    if fetched:
        try:
            await asyncio.to_thread(extended_last.put_many, fetched)
        except Exception as exc:  # noqa: BLE001 - 落盘失败不影响本次响应
            log.warning("最近扩展时段落盘失败: %r", exc)
    for key, ticker in missing:
        quote = fetched.get(ticker)
        public = extended_last.as_public(quote, now=now) if quote else None
        if public:
            last[key] = public
    return last


@app.post("/api/extended-batch")
async def api_extended_batch(payload: dict):
    """批量美股盘前/盘后行情：合约先映射到对应正股 ticker，再一次性取。

    只服务前端收藏页的展示（合约溢价 + 正股扩展时段），任何异常都降级为
    空结果，不能因外部行情源抖动影响列表本身。
    """
    keys = payload.get("keys") if isinstance(payload, dict) else None
    # 顶层时段让前端区分「扩展时段确实结束」与「本次没取到数据」，缺失时兜底 unknown。
    try:
        us_session = str(session_for("us", int(time.time() * 1000)).get("session") or "unknown")
    except Exception:  # noqa: BLE001 - 时段判定失败不能影响行情本身
        us_session = "unknown"
    if not isinstance(keys, list):
        return JSONResponse({"items": {}, "session": us_session, "source": "sina-extended",
                             "quality": "insufficient", "last": {}})
    try:
        store: SnapshotStore = app.state.store
        # key -> ticker；同一 ticker 被多个合约引用时共享一次请求结果。
        key_ticker: dict[str, str] = {}
        for raw in keys[:400]:
            key = str(raw)
            item = store.config.items.get(key)
            if item is None:
                continue
            ticker = ""
            if item.source == "global_stock" and item.market == "us":
                ticker = str(item.symbol or "").upper()
            elif item.source == "binance_tradifi":
                mapping = yahoo_for(item.symbol)
                if mapping is None:
                    continue
                ticker = str(mapping[0] or "").upper()
            if not ticker or not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", ticker):
                continue
            # 只保留纯美股 ticker：带市场后缀的非美标的一律跳过。
            if "." in ticker and ticker.rsplit(".", 1)[-1] != "US":
                continue
            key_ticker[key] = ticker
        if not key_ticker:
            return JSONResponse({"items": {}, "session": us_session, "source": "sina-extended",
                                 "quality": "insufficient", "last": {},
                                 "server_ts": int(time.time() * 1000)})
        # 复用行情循环里的批量抓取：替身条目只需要 market/symbol 两个字段。
        stubs = [SimpleNamespace(market="us", symbol=ticker)
                 for ticker in sorted(set(key_ticker.values()))]
        # fetch_extended_quotes 把所有 ticker 拼进一个 GET；自选可能上百个，
        # URL 过长会被新浪拒绝，因此按 50 个一批、并发上限 3 分块抓取。
        chunk_size = 50
        batches = [stubs[i:i + chunk_size] for i in range(0, len(stubs), chunk_size)]
        semaphore = asyncio.Semaphore(3)
        errors: list[str] = []

        async def fetch_batch(batch: list) -> dict[str, dict]:
            async with semaphore:
                try:
                    # 分批调用不复用全局缓存：该缓存是「整批结果」语义，写入会
                    # 让行情主循环拿到只有这一批 ticker 的残缺集合。
                    return await fetch_extended_quotes(app.state.http, batch, use_cache=False)
                except Exception as exc:  # noqa: BLE001 - 单批失败只丢这一批
                    errors.append(str(exc))
                    log.warning("扩展行情批次失败(%d 个 ticker): %r", len(batch), exc)
                    return {}

        quotes: dict[str, dict] = {}
        for part in await asyncio.gather(*(fetch_batch(batch) for batch in batches)):
            if part:
                quotes.update(part)
        # 落盘「最近一次扩展时段」：休市时前端靠它显示带日期的历史行情。
        if quotes:
            try:
                await asyncio.to_thread(extended_last.put_many, quotes)
            except Exception as exc:  # noqa: BLE001 - 缓存落盘不能影响响应
                log.debug("扩展时段缓存落盘失败: %r", exc)
        items: dict[str, dict] = {}
        stock_keys: set[str] = set()
        for key, ticker in key_ticker.items():
            item = store.config.items.get(key)
            if item is not None and item.source == "global_stock" and item.market == "us":
                stock_keys.add(key)
            quote = quotes.get(ticker)
            if not quote:
                continue
            items[key] = {
                "session": quote.get("session"),
                "change_pct": quote.get("change_pct"),
                "price": quote.get("price"),
                "regular_price": quote.get("regular_price"),
            }
        # 仅休市（或时段判定失败）时退回最近一次扩展时段行情。
        # 盘中（regular）不返回历史值：那时 24h 涨跌幅已反映当日走势，
        # 再显示「盘后 xx%」只会误导用户。
        last: dict[str, dict] = {}
        if us_session in ("closed", "unknown"):
            try:
                last = await _last_extended_quotes(
                    {key: ticker for key, ticker in key_ticker.items() if key in stock_keys},
                    stock_keys,
                )
            except Exception as exc:  # noqa: BLE001 - 兜底失败就返回空
                log.warning("最近扩展时段组装失败: %r", exc)
                last = {}
        body: dict = {"items": items, "session": us_session, "source": "sina-extended",
                      "quality": "ok" if items else "insufficient",
                      "last": last,
                      "server_ts": int(time.time() * 1000)}
        if errors and not items:
            body["detail"] = errors[0]
        return JSONResponse(body)
    except Exception as exc:  # noqa: BLE001 - 扩展行情失败不能影响主列表
        log.warning("批量扩展行情失败: %r", exc)
        return JSONResponse({"items": {}, "session": us_session, "source": "sina-extended",
                             "quality": "insufficient", "last": {}, "detail": str(exc)})


@app.get("/api/index-futures")
async def api_index_futures():
    """道指/纳指/标普500 期货涨跌幅（新浪 hf_ 外盘期货）。

    只服务收藏页顶部展示；外部源异常时降级为空 items，不返回 500。
    """
    try:
        quotes = await fetch_index_futures(app.state.http)
        items = [quotes[code] for code, _label, _name in INDEX_FUTURES if code in quotes]
        return JSONResponse({
            "items": items,
            "source": "sina-hf",
            "quality": "ok" if len(items) == len(INDEX_FUTURES) else "insufficient",
            "server_ts": int(time.time() * 1000),
        })
    except Exception as exc:  # noqa: BLE001 - 期货行情失败不能影响前端主流程
        log.warning("股指期货接口失败: %r", exc)
        return JSONResponse({"items": [], "source": "sina-hf",
                             "quality": "insufficient",
                             "server_ts": int(time.time() * 1000)})


@app.get("/api/klines")
async def api_klines(symbol: str, interval: str = "1m", limit: int = 1500, spot: bool = False):
    """Binance USDⓈ-M K 线，带缓存、限频友好提示和备用源。

    - 币安合约接口被 418/429/451 限频时，加密品种回退现货 K 线；
    - 美股/港股等 TradFi 永续回退富途对应正股/ETF；
    - 短时缓存 + 限频期使用不超过 15 分钟的旧缓存。
    """
    store: SnapshotStore = app.state.store
    allowed = {it.symbol for it in store.config.items.values()}
    if symbol not in allowed:
        return JSONResponse({"error": "symbol not allowed"}, status_code=400)
    if interval not in KL_INTERVALS:
        return JSONResponse({"error": "invalid interval"}, status_code=400)
    limit = max(10, min(int(limit), 20000))
    item = next((it for it in store.config.items.values() if it.symbol == symbol), None)

    # Market Data V2 cut-over path.  Only Binance crypto identities are served
    # here; TradFi perps and non-crypto symbols keep the V1 path.
    now = time.time()
    cache = app.state.kline_cache
    v2 = _v2_engine()
    if v2 is not None and engine_mode() == "v2" and limit <= 20000:
        try:
            v2_instrument = _v2_instrument(symbol, spot=spot)
            if v2_instrument is not None:
                v2_bars = await v2.bars(v2_instrument, interval, limit=limit)
                if v2_bars:
                    rows = [_bar_to_kline(bar, interval) for bar in v2_bars]
                    cache.put((symbol, interval, limit, spot), (now, rows, "binance-v2"))
                    return _kline_response(rows, "binance-v2", "ccxt")
        except Exception as exc:  # noqa: BLE001 - preserve V1 availability
            log.warning("Market Data V2 K 线失败，回退 V1 %s %s: %s", symbol, interval, exc)

    # 陈旧条目即使命中也会被判 stale，顺手回收，避免长跑累积。
    cache.drop_stale(now, KLINE_STALE_TTL)
    key = (symbol, interval, limit, spot)
    hit = cache.get(key)
    ttl = 5 if limit <= 24 else KLINE_CACHE_TTL
    # 币安标的的 K 线只允许币安 REST / WS / Vision 归档 / 本地库。
    # 即使报价源自动切到 OKX，也不能拿 OKX K 线替代币安标的。
    if hit and now - hit[0] < ttl and not str(hit[2]).startswith("okx"):
        return _kline_response(hit[1], hit[2], "hit")

    if item is not None and item.source == "cn_stock":
        bars = await fetch_cn_klines(app.state.http, item.symbol, interval, limit)
        if bars:
            cache.put(key, (now, bars, "cn-tencent"))
            return _kline_response(bars, "cn-tencent", "tencent")
        return JSONResponse({"error": "A股 K 线暂不可用"}, status_code=503)
    if item is not None and item.source == "global_stock":
        bars, src = await fetch_global_klines_with_source(
            app.state.http, item, interval, limit)
        if bars:
            # Yahoo 日线在盘后常缺当天 bar；用真实快照字段补当日常规时段。
            if item.market == "us":
                snapshot = store.snapshot()
                tick = (snapshot.get("ticks") or {}).get(item.key)
                bars = current_daily_row(bars, tick, interval)
            cache.put(key, (now, bars, src))
            return _kline_response(bars, src, "tencent" if src == "global-tencent" else "yahoo")
        return JSONResponse({"error": "美股/港股 K 线暂不可用"}, status_code=503)

    # 币安合约 REST 在部分网络会被 451；TradFi 和加密永续都改用
    # data.binance.vision 合约归档 + fstream kline 流，保证显示合约价。
    contract_eligible = not spot and item is not None and item.source in ("binance_tradifi", "binance_futures")

    # 历史优先从本地库读取：覆盖足够且不陈旧时直接返回本地数据，
    # 避免每次前端请求都重拉完整历史（省币安请求权重，也降低限频概率）。
    # 尾部由后台增量同步补齐，本地数据过期时自然回落到上游路径。
    if contract_eligible:
        local_rows = await _local_bars(symbol, interval, limit, market="futures")
        if local_rows and not _has_internal_gap(local_rows, interval):
            # 本地历史立即返回，同时启动专属币安 K 线 WS；后续增量走 WS 广播，
            # 不再等待 20 秒 REST 尾部同步。
            try:
                await app.state.contract_klines.ensure_feed(symbol, interval)
            except Exception as exc:  # noqa: BLE001
                log.debug("启动 K 线 WS 失败 %s %s: %s", symbol, interval, exc)
            await _schedule_local_sync(symbol, interval, local_rows, market="futures")
            if len(local_rows) < limit:
                _schedule_history_backfill(symbol, interval, limit, market="futures")
            return _kline_response(local_rows, "binance-local", "local")

    # Spot 也走本地优先：同一套 SQLite，但 market='spot' 与 Futures 严格隔离。
    # Spot 使用 REST 尾部同步 + 缺口队列，不共享合约归档/WS。
    if spot:
        local_rows = await _local_bars(symbol, interval, limit, market="spot")
        if local_rows:
            await _schedule_local_sync(symbol, interval, local_rows, market="spot")
            return _kline_response(local_rows, "binance-spot-local", "local")

    async def contract_fallback():
        # 币安标的（含加密永续与 TradFi 永续）只用币安归档 + 本地库 + REST。
        # 不启用 OKX swap 自动替代，避免跨交易所口径混用。
        rows, live = await app.state.contract_klines.bars(symbol, interval, limit)
        if rows:
            # 本地/归档窗口有内部缺口时也入队修复，下一次本地读取即可无洞。
            await _schedule_local_sync(symbol, interval, rows, market="futures")
            return _kline_response(rows, "binance-contract-stream", "stream" if live else "archive")
        if hit and now - hit[0] < KLINE_STALE_TTL:
            # 回退阶梯：新鲜 Binance → 陈旧 Binance(≤15min) → OKX 实时 → 503。
            # 先给陈旧缓存是为了避免几秒抖动就跳到另一家交易所（价差会跳）。
            return _kline_response(hit[1], hit[2], "stale")
        okx_rows = await _okx_swap_bars(symbol, interval, limit)
        if okx_rows:
            log.warning("Binance 无 K 线，兜底到 OKX：%s %s", symbol, interval)
            return _kline_response(okx_rows, "okx-swap", "fallback")
        return JSONResponse({"error": "正在等待该合约的公开 K 线数据"}, status_code=503)

    if contract_eligible and app.state.contract_retry_at > now:
        return await contract_fallback()
    ban_until = int(getattr(app.state, "binance_ban_until", 0) or 0)
    if not spot and ban_until > now * 1000:
        if contract_eligible:
            return await contract_fallback()
        fallback = await _fallback_klines(item, symbol, interval, limit)
        if fallback:
            bars, source = fallback
            cache.put(key, (now, bars, source))
            return _kline_response(bars, source, "fallback")
        if hit and now - hit[0] < KLINE_STALE_TTL:
            return _kline_response(hit[1], hit[2], "stale")
        until = datetime.fromtimestamp(ban_until / 1000).astimezone().strftime("%H:%M")
        return JSONResponse({
            "error": f"币安 K 线接口被限频，预计 {until} 恢复；请稍后重试",
            "ban_until": ban_until,
        }, status_code=503)

    client = app.state.http
    fetch_interval = "1M" if interval == "1y" else interval
    bars: list = []
    end: int | None = None
    remaining = limit
    upstream_error: Exception | None = None
    try:
        while remaining > 0:
            chunk = min(1000 if spot else 1500, remaining)
            params = {"symbol": symbol, "interval": fetch_interval, "limit": chunk}
            if end is not None:
                params["endTime"] = end
            data = None
            limiter: BinanceRateLimit | None = getattr(app.state, "binance_limiter", None)
            for attempt in range(3):
                try:
                    url = f"{BINANCE_VISION}/api/v3/klines" if spot else f"{BINANCE_FAPI}/fapi/v1/klines"
                    gateway = getattr(app.state, "binance_gateway", None)
                    if gateway is not None:
                        r = await gateway.get(
                            url, params=params, scope="spot" if spot else "futures",
                            weight=kline_request_weight(chunk))
                    else:
                        if limiter is not None:
                            await limiter.acquire()
                        r = await client.get(url, params=params)
                        if limiter is not None:
                            limited = limiter.observe_response(
                                r.status_code, getattr(r, "headers", None), getattr(r, "text", ""))
                            if limited and not spot:
                                app.state.binance_ban_until = limiter.state.ban_until_ms
                        r.raise_for_status()
                    data = r.json()
                    break
                except BinanceRateLimitError as exc:
                    upstream_error = exc
                    if limiter is not None:
                        app.state.binance_ban_until = limiter.state.ban_until_ms
                    break
                except httpx.HTTPStatusError as exc:
                    code = exc.response.status_code
                    if code in (418, 429, 451):
                        ban = _binance_ban_until(exc.response.text)
                        if limiter is not None:
                            ban = limiter.state.ban_until_ms or ban
                        if ban and not spot:
                            app.state.binance_ban_until = ban
                        raise
                    if code == 400:
                        # 标的在该市场不存在/参数无效，重试不会成功。
                        upstream_error = exc
                        break
                    if attempt == 2:
                        raise
                    await asyncio.sleep(0.5)
                except Exception:  # noqa: BLE001
                    if attempt == 2:
                        raise
                    await asyncio.sleep(0.5)
            if not data:
                break
            bars = data + bars
            remaining -= len(data)
            if len(data) < chunk:
                break
            end = int(data[0][0]) - 1
            if end <= 0:
                break
    except Exception as exc:  # noqa: BLE001
        upstream_error = exc

    if not upstream_error and bars:
        if interval == "1y":
            bars = _aggregate_yearly(bars)
        source = "spot" if spot else "binance"
        cache.put(key, (now, bars, source))
        # 落库：Spot 与 Futures 各自写对应 market，后续同标的请求走本地优先。
        db = getattr(app.state, "kline_db", None)
        if db is not None:
            try:
                await asyncio.to_thread(
                    db.stage_bars, symbol, interval, bars,
                    source="rest", closed=None,
                    market="spot" if spot else "futures")
                await asyncio.to_thread(db.flush)
            except Exception as exc:  # noqa: BLE001 - 落库失败不影响返回
                log.debug("K 线落库失败 %s %s %s: %s",
                          "spot" if spot else "futures", symbol, interval, exc)
        if contract_eligible:
            try:
                await app.state.contract_klines.ensure_feed(symbol, interval)
            except Exception as exc:  # noqa: BLE001
                log.debug("启动 K 线 WS 失败 %s %s: %s", symbol, interval, exc)
        return _kline_response(bars, source)

    if contract_eligible and (
        isinstance(upstream_error, BinanceRateLimitError)
        or (isinstance(upstream_error, httpx.HTTPStatusError)
            and upstream_error.response.status_code in (418, 429, 451))
    ):
        app.state.contract_retry_at = time.time() + 120
        return await contract_fallback()

    # 上游失败或被限频：优先备用源
    fallback = await _fallback_klines(item, symbol, interval, limit, spot=spot)
    if fallback:
        fallback_bars, source = fallback
        cache.put(key, (now, fallback_bars, source))
        return _kline_response(fallback_bars, source, "fallback")

    if hit and now - hit[0] < KLINE_STALE_TTL:
        return _kline_response(hit[1], hit[2], "stale")

    if contract_eligible:
        okx_rows = await _okx_swap_bars(symbol, interval, limit)
        if okx_rows:
            log.warning("Binance K 线不可用，兜底到 OKX：%s %s", symbol, interval)
            return _kline_response(okx_rows, "okx-swap", "fallback")

    ban_until = int(getattr(app.state, "binance_ban_until", 0) or 0)
    if not spot and ban_until > now * 1000:
        until = datetime.fromtimestamp(ban_until / 1000).astimezone().strftime("%H:%M")
        msg = f"币安 K 线接口被限频，预计 {until} 恢复；请稍后重试"
    else:
        name = type(upstream_error).__name__ if upstream_error else "empty response"
        if isinstance(upstream_error, httpx.HTTPStatusError):
            name = f"HTTP {upstream_error.response.status_code}"
        msg = f"K 线数据源暂时不可用（{name}），请稍后重试"
    log.warning("K 线失败 %s %s: %s", symbol, interval, upstream_error)
    return JSONResponse({"error": msg, "ban_until": ban_until}, status_code=503)


# ---------------------------------------------------------------- 指标与衍生品

INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
    "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000, "6h": 21_600_000,
    "8h": 28_800_000, "12h": 43_200_000, "1d": 86_400_000, "3d": 259_200_000,
    "1w": 604_800_000, "1M": 2_592_000_000, "1y": 31_536_000_000,
}


def _coerce_param(value: str):
    text = value.strip()
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return text


def parse_indicator_names(raw: str) -> list[IndicatorSpec]:
    """解析 `ema:9,21|rsi:14|vwap:day_utc` 形式的指标表达式。"""
    specs: list[IndicatorSpec] = []
    for chunk in (raw or "").split("|"):
        chunk = chunk.strip()
        if not chunk:
            continue
        name, _, arg = chunk.partition(":")
        name = name.strip()
        if not arg:
            specs.append(IndicatorSpec(name, {}))
            continue
        for part in arg.split(","):
            part = part.strip()
            if not part:
                continue
            if "=" in part:
                key, _, value = part.partition("=")
                specs.append(IndicatorSpec(name, {key.strip(): _coerce_param(value)}))
            elif part.lstrip("-").isdigit():
                specs.append(IndicatorSpec(name, {"period": int(part)}))
            else:
                specs.append(IndicatorSpec(name, {"mode": part}))
    return specs


def _indicator_candles(bars: list) -> tuple[list, int]:
    """只把 OHLCV 完整的行交给指标引擎，返回 (candles, 丢弃数)。

    股票/备用源可能缺少成交量；缺失行不补 0，也不算进指标序列，
    由调用方把 quality 降为 partial 并在响应里报告 dropped_bars。
    """
    candles: list = []
    dropped = 0
    for row in bars:
        if len(row) < 6 or any(row[i] in (None, "") for i in range(1, 6)):
            dropped += 1
            continue
        try:
            candles.append(IndicatorCandle.from_binance_row(row))
        except (TypeError, ValueError, IndexError):
            dropped += 1
    return candles, dropped


def _is_spot_symbol(symbol: str) -> bool:
    """按配置判断标的属于现货，供指标端点推导取数市场，避免硬编码合约。"""
    try:
        item = next((it for it in app.state.store.config.items.values()
                     if it.symbol == symbol), None)
    except Exception:  # noqa: BLE001
        return False
    return bool(item is not None and item.source == "binance_spot")


def _series_identity(symbol: str, interval: str, source: str, spot: bool) -> SeriesIdentity:
    store: SnapshotStore = app.state.store
    item = next((it for it in store.config.items.values() if it.symbol == symbol), None)
    market_type = "crypto_perp"
    exchange = "binance"
    if item is not None:
        if item.source == "binance_tradifi":
            market_type = "tradfi_perp"
        elif item.source == "cn_stock":
            market_type, exchange = "cn_stock", "tencent"
        elif item.source == "global_stock":
            market_type = "hk_stock" if str(item.symbol).startswith("HK") else "us_stock"
            exchange = "yahoo"
        elif item.source == "binance_spot" or spot:
            market_type = "crypto_spot"
    return SeriesIdentity(
        exchange=exchange,
        market_type=market_type,
        instrument_id=symbol,
        timeframe=interval,
        data_source=source or "binance-contract",
    )


async def _load_bars(symbol: str, interval: str, limit: int, spot: bool):
    """复用 /api/klines 的完整取数链路（缓存、OKX、归档、备用源）。"""
    resp = await api_klines(symbol=symbol, interval=interval, limit=limit, spot=spot)
    if resp.status_code != 200:
        return None, resp.headers.get("X-Tboard-Kline-Source", ""), resp
    return json.loads(resp.body), resp.headers.get("X-Tboard-Kline-Source", ""), None


@app.get("/api/indicators/meta")
async def api_indicator_meta():
    return JSONResponse({"version": 1, "indicators": registry_payload()})


@app.get("/api/indicators/series")
async def api_indicator_series(
    symbol: str, interval: str = "15m", names: str = "", limit: int = 1500, spot: bool = False
):
    specs = parse_indicator_names(names)
    if not specs:
        return JSONResponse({"error": "names 不能为空"}, status_code=400)
    if interval not in KL_INTERVALS:
        return JSONResponse({"error": "invalid interval"}, status_code=400)
    limit = max(20, min(int(limit), 20000))
    bars, source, error = await _load_bars(symbol, interval, limit, spot)
    if error is not None:
        return error
    candles, dropped = _indicator_candles(bars)
    report = analyze(symbol, interval, bars, check_trailing=True)
    quality = "ok" if report.complete and report.completeness >= 0.999 else "partial"
    if dropped:
        quality = "partial"
    identity = _series_identity(symbol, interval, source, spot)
    engine: IndicatorEngine = app.state.indicator_engine
    try:
        results = await asyncio.to_thread(
            engine.series, identity, specs, candles, INTERVAL_MS.get(interval)
        )
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({
        "symbol": symbol,
        "interval": interval,
        "source": source,
        "count": len(candles),
        "dropped_bars": dropped,
        "quality": quality,
        "completeness": report.completeness,
        "missing_count": report.missing_count,
        "coverage_start": report.coverage_start,
        "coverage_end": report.coverage_end,
        "series": {label: result.to_dict() for label, result in results.items()},
    })


def _derivative_data(symbol: str) -> dict:
    """为事件引擎组装当前衍生品数据（不阻塞事件循环时由调用方包 to_thread）。"""
    store: DerivativeStore = app.state.derivative_store
    now = int(time.time() * 1000)
    v2 = _v2_engine()
    instrument = _v2_instrument(symbol) if v2 is not None and engine_mode() == "v2" else None
    if instrument is not None:
        payload = v2.oi(instrument, "5m", 1)
        oi_rows = [{"ts": p["ts"], "oi": p["amount"], "oi_value": p["value"]}
                   for p in payload.get("points", [])][-12:]
        funding_rows = v2.store.funding_series(instrument.exchange, instrument.market_type,
                                               instrument.native_symbol, 1)
    else:
        oi_rows = store.oi_series(symbol, now - 3_600_000, 12)
        funding_rows = store.funding_series(symbol, 1)
    if instrument is not None:
        liq_stats = v2.store.liquidation_stats(
            instrument.exchange, instrument.market_type,
            instrument.native_symbol, now - 3_600_000, 300_000)
    else:
        liq_stats = store.liquidation_stats(symbol, now - 3_600_000, 300_000)
    return {
        "oi_points": oi_rows,
        "funding": funding_rows[-1]["rate"] if funding_rows else None,
        "liquidation": liq_stats,
    }


@app.get("/api/indicators/snapshot")
async def api_indicator_snapshot(
    symbols: str,
    interval: str = "15m",
    names: str = "ema:9,21|rsi:14|atr:14|rvol:20",
    limit: int = 300,
):
    wanted = [s.strip() for s in symbols.split(",") if s.strip()][:50]
    if not wanted:
        return JSONResponse({"error": "symbols 不能为空"}, status_code=400)
    try:
        specs = parse_indicator_names(names)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    engine: IndicatorEngine = app.state.indicator_engine
    event_engine: EventEngine = app.state.event_engine
    out = []
    for symbol in wanted:
        spot = _is_spot_symbol(symbol)
        bars, source, error = await _load_bars(symbol, interval, limit, spot)
        if error is not None:
            out.append({"symbol": symbol, "quality": "error", "detail": "取数失败"})
            continue
        candles, dropped = _indicator_candles(bars)
        report = analyze(symbol, interval, bars, check_trailing=True)
        kline_quality = "ok" if report.complete and report.completeness >= 0.999 else "partial"
        if dropped:
            kline_quality = "partial"
        identity = _series_identity(symbol, interval, source, spot)
        try:
            series = await asyncio.to_thread(
                engine.series, identity, specs, candles, INTERVAL_MS.get(interval)
            )
        except ValueError as exc:
            out.append({"symbol": symbol, "quality": "error", "detail": str(exc)})
            continue
        derivatives = await asyncio.to_thread(_derivative_data, symbol)
        events = event_engine.detect(symbol, interval, candles, series, derivatives, INTERVAL_MS.get(interval, 0))
        snap = {
            "identity": {
                "exchange": identity.exchange,
                "market_type": identity.market_type,
                "instrument_id": identity.instrument_id,
                "timeframe": identity.timeframe,
                "data_source": identity.data_source,
            },
            "symbol": symbol,
            "ts": candles[-1].ts if candles else None,
            "source": source,
            "kline_quality": kline_quality,
            "dropped_bars": dropped,
            "coverage_start": report.coverage_start,
            "completeness": report.completeness,
            "missing_count": report.missing_count,
            "values": {
                label: {
                    "value": result.values[-1] if result.values else None,
                    "quality": result.quality,
                    "version": result.version,
                }
                for label, result in series.items()
            },
            "state": snapshot_state(series, candles, derivatives),
            "events": [e.to_dict() for e in events],
            "derivatives": {
                "oi_count": len(derivatives["oi_points"]),
                "funding": derivatives["funding"],
                "liquidation_total": derivatives["liquidation"].get("total_notional"),
            },
        }
        out.append(snap)
    quality = "ok" if out and all(item.get("kline_quality") == "ok" for item in out) else "partial"
    coverage = [item.get("coverage_start") for item in out if item.get("coverage_start")]
    sources = {item.get("source") for item in out if item.get("source")}
    return JSONResponse({
        "interval": interval,
        "quality": quality,
        "source": sources.pop() if len(sources) == 1 else "mixed",
        "coverage_start": min(coverage) if coverage else None,
        "items": out,
    })


@app.get("/api/indicators/judge")
async def api_indicator_judge(symbol: str, limit: int = 400):
    """一键判读：按 1D/4H/1H/15m/3m/1m 汇总指标多空状态。"""
    store: SnapshotStore = app.state.store
    item = next((it for it in store.config.items.values() if it.symbol == symbol), None)
    spot = bool(item is not None and item.source == "binance_spot")
    limit = max(210, min(int(limit), 2000))
    engine: IndicatorEngine = app.state.indicator_engine
    frames: list = []
    errors: list[dict] = []

    for plan in JUDGE_PLANS:
        bars, source, error = await _load_bars(symbol, plan.interval, limit, spot)
        if error is not None:
            errors.append({"interval": plan.interval, "detail": "取数失败"})
            continue
        candles, dropped = _indicator_candles(bars)
        if dropped:
            errors.append({"interval": plan.interval,
                           "detail": f"忽略 {dropped} 根缺 OHLCV 的 K 线"})
        if not candles:
            errors.append({"interval": plan.interval, "detail": "没有 K 线数据"})
            continue
        specs = parse_indicator_names(plan.names)
        identity = _series_identity(symbol, plan.interval, source, spot)
        series = await asyncio.to_thread(
            engine.series, identity, specs, candles, INTERVAL_MS.get(plan.interval)
        )
        frames.append((plan, candles, series))

    if not frames:
        return JSONResponse({"error": "没有可用于判读的 K 线数据", "errors": errors}, status_code=503)

    derivatives = None
    if item is not None and item.source == "binance_futures":
        derivatives = await asyncio.to_thread(_derivative_data, symbol)
    price_change_pct = None
    hourly = next((candles for plan, candles, _series in frames if plan.interval == "1h"), None)
    if hourly and len(hourly) >= 2 and hourly[-2].close:
        price_change_pct = (hourly[-1].close / hourly[-2].close - 1) * 100

    payload = judge_snapshot(symbol, frames, derivatives, price_change_pct)
    # 数据质量门控：K 线有缺口的周期标记为 partial，并在汇总层说明，
    # 避免"缺口被静默当成真实走势"后给出看似可信的方向结论。
    worst_quality = "ok"
    degraded: list[str] = []
    for block, (plan, plan_bars, _series) in zip(payload["timeframes"], frames):
        rep = analyze(symbol, plan.interval,
                      [[c.ts, c.open, c.high, c.low, c.close, c.volume] for c in plan_bars],
                      check_trailing=True)
        if rep.has_gap or rep.completeness < 0.999:
            worst_quality = "partial"
            degraded.append(f"{plan.label}(缺 {rep.missing_count} 根)")
            block["quality"] = "partial"
            block["missing_count"] = rep.missing_count
            block["completeness"] = rep.completeness
    payload["quality"] = worst_quality
    payload["degraded_intervals"] = degraded
    payload["errors"] = errors
    return JSONResponse(payload)


@app.get("/api/indicators/events")
async def api_indicator_events(
    symbol: str,
    interval: str = "15m",
    names: str = "ema:9,21|rsi:14|vwap:day_utc|bos|choch|fvg|rvol:20|atr:14",
    limit: int = 300,
):
    try:
        specs = parse_indicator_names(names)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    spot = _is_spot_symbol(symbol)
    bars, source, error = await _load_bars(symbol, interval, limit, spot)
    if error is not None:
        return error
    candles, dropped = _indicator_candles(bars)
    report = analyze(symbol, interval, bars, check_trailing=True)
    quality = "ok" if report.complete and report.completeness >= 0.999 else "partial"
    if dropped:
        quality = "partial"
    identity = _series_identity(symbol, interval, source, spot)
    engine: IndicatorEngine = app.state.indicator_engine
    event_engine: EventEngine = app.state.event_engine
    try:
        series = await asyncio.to_thread(
            engine.series, identity, specs, candles, INTERVAL_MS.get(interval)
        )
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    derivatives = await asyncio.to_thread(_derivative_data, symbol)
    events = event_engine.detect(symbol, interval, candles, series, derivatives, INTERVAL_MS.get(interval, 0))
    return JSONResponse({
        "symbol": symbol,
        "interval": interval,
        "source": source,
        "coverage_start": report.coverage_start,
        "dropped_bars": dropped,
        "count": len(events),
        "quality": quality,
        "completeness": report.completeness,
        "missing_count": report.missing_count,
        "events": [e.to_dict() for e in events],
    })


@app.post("/api/kline-repair")
async def api_kline_repair(payload: dict):
    """手动把某个标的/周期的缺口入队（健康面板的「立即修复」）。

    不直接下载：统一交给修复队列，才能复用限频、归档兜底、退避与去重。
    """
    from .kline_integrity import INTERVAL_MS

    symbol = str(payload.get("symbol") or "").strip()
    interval = str(payload.get("interval") or "").strip()
    market = str(payload.get("market") or "futures")
    if not symbol or interval not in INTERVAL_MS:
        return JSONResponse({"error": "symbol/interval invalid"}, status_code=400)
    db: KlineStore = app.state.kline_db
    days = max(1, min(int(payload.get("days") or 7), 90))
    now = int(time.time() * 1000)
    stats = await asyncio.to_thread(db.bar_stats, symbol, interval, market)
    step = INTERVAL_MS[interval]
    if not stats["bars"]:
        start = ((now - days * 86_400_000) // step) * step
        end = ((now // step) - 1) * step
        queued = await asyncio.to_thread(db.enqueue_repair, symbol, interval,
                                         start, end, "manual", priority=5,
                                         detail="健康面板请求：空序列", market=market,
                                         force=True)
        app.state.kline_repair.wake()
        return {"queued": 1 if queued else 0, "detail": "空序列，已入队拉取"}
    start = max(stats["coverage_start"], now - days * 86_400_000)
    start = ((start + step - 1) // step) * step
    gaps = await asyncio.to_thread(db.missing_ranges, symbol, interval, start, now, market)
    queued = 0
    for a, b in gaps:
        if await asyncio.to_thread(db.enqueue_repair, symbol, interval, a, b,
                                   "manual", priority=5,
                                   detail="健康面板请求", market=market, force=True):
            queued += 1
    if queued:
        app.state.kline_repair.wake()
    return {"queued": queued, "gaps": len(gaps), "detail": f"已入队 {queued} 个区间"}


LOW_TRUST_SOURCES = ("ccxt", "ws", "local")


async def _enqueue_low_trust_repairs(limit: int = 40) -> list[dict]:
    """把低可信来源（ccxt/ws/local）占用的区间重拉，交给归档/REST 覆盖。

    这些行大多来自早期的 CCXT 现拉现写：字段不全、与原生 K 线不等价
    （实测同一桶成交量差 30%）。它们不会被自动修复流程发现，因为
    "有数据" 看起来就正常，所以必须单独扫。
    """
    db: KlineStore = app.state.kline_db
    placeholders = ",".join("?" for _ in LOW_TRUST_SOURCES)

    def scan():
        return db._conn.execute(  # noqa: SLF001 - 只读聚合
            f"SELECT symbol, market, interval, MIN(ts), MAX(ts), COUNT(*) "
            f"FROM bars WHERE source IN ({placeholders}) "
            f"GROUP BY symbol, market, interval "
            f"ORDER BY COUNT(*) DESC LIMIT ?",
            (*LOW_TRUST_SOURCES, max(1, int(limit)))).fetchall()

    rows = await asyncio.to_thread(scan)
    queued: list[dict] = []
    for symbol, market, interval, lo, hi, count in rows:
        ok = await asyncio.to_thread(
            db.enqueue_repair, symbol, interval, int(lo), int(hi),
            "source-audit", priority=4, market=market,
            detail=f"覆盖 {int(count)} 根低可信来源行")
        if ok:
            queued.append({"symbol": symbol, "interval": interval,
                           "market": market, "bars": int(count)})
    if queued:
        app.state.kline_repair.wake()
    return queued


@app.get("/api/kline-source-audit")
async def api_kline_source_audit():
    """低可信来源分布：哪些序列被 ccxt/ws 写过、占多少行。"""
    db: KlineStore = app.state.kline_db
    placeholders = ",".join("?" for _ in LOW_TRUST_SOURCES)

    def scan():
        return db._conn.execute(  # noqa: SLF001 - 只读聚合
            f"SELECT symbol, market, interval, source, COUNT(*) n, MIN(ts), MAX(ts) "
            f"FROM bars WHERE source IN ({placeholders}) "
            f"GROUP BY symbol, market, interval, source ORDER BY n DESC",
            LOW_TRUST_SOURCES).fetchall()

    rows = await asyncio.to_thread(scan)
    total = sum(int(r[4]) for r in rows)
    return JSONResponse({
        "total_bars": total,
        "series": len({(r[0], r[1], r[2]) for r in rows}),
        "items": [{"symbol": r[0], "market": r[1], "interval": r[2],
                   "source": r[3], "bars": int(r[4]),
                   "start": r[5], "end": r[6]} for r in rows[:200]],
    })


@app.post("/api/kline-source-audit")
async def api_kline_source_audit_run(payload: dict | None = None):
    limit = int((payload or {}).get("limit") or 40)
    queued = await _enqueue_low_trust_repairs(limit)
    return {"queued": len(queued), "items": queued,
            "detail": f"已入队 {len(queued)} 个序列区间"}


@app.get("/api/market-calendar")
async def api_market_calendar(market: str = "us", date: str = ""):
    """某市场的交易日历：是否交易日、开盘/收盘（UTC）、是否提前收盘。

    用途：解释"为什么这段没有 K 线"，以及给图表画时段分隔。
    """
    from . import market_calendar

    if not market_calendar.available():
        return JSONResponse({"available": False,
                             "detail": "exchange_calendars 未安装"}, status_code=503)
    cal_name = market_calendar.CALENDAR_BY_MARKET.get(market)
    if cal_name is None:
        return JSONResponse({"error": f"unsupported market {market}"}, status_code=400)
    cal = market_calendar._calendar(cal_name)  # noqa: SLF001 - 只读日历
    if cal is None:
        return JSONResponse({"available": False}, status_code=503)
    day = date or datetime.now(timezone.utc).date().isoformat()
    try:
        is_session = bool(cal.is_session(day))
    except Exception:  # noqa: BLE001
        return JSONResponse({"error": f"invalid date {day}"}, status_code=400)
    open_ms = close_ms = None
    early = False
    if is_session:
        open_ms = int(cal.session_open(day).timestamp() * 1000)
        close_ms = int(cal.session_close(day).timestamp() * 1000)
        regular = int(cal.session_close(day).replace(hour=21, minute=0).timestamp() * 1000)
        early = close_ms < regular
    return JSONResponse({
        "available": True, "market": market, "calendar": cal_name, "date": day,
        "is_session": is_session, "open": open_ms, "close": close_ms,
        "early_close": early,
        "sessions_this_month": len(cal.sessions_in_range(
            f"{day[:7]}-01", f"{day[:7]}-28")) if is_session else None,
    })


@app.get("/api/kline-consistency")
async def api_kline_consistency(symbol: str, interval: str = "15m",
                                days: int = 3, base: str = "1m"):
    """用 1m 聚合出 interval，与交易所原生逐桶对比。

    回答的是"图上的高周期柱子值不值得信"：基础周期缺根时，
    聚合结果必须标成不可验证，而不是算出一个漂亮的一致率。
    """
    from .kline_consistency import compare
    from .kline_integrity import INTERVAL_MS

    if interval not in INTERVAL_MS or base not in INTERVAL_MS:
        return JSONResponse({"error": "invalid interval"}, status_code=400)
    if INTERVAL_MS[interval] <= INTERVAL_MS[base]:
        return JSONResponse({"error": "interval 必须大于 base"}, status_code=400)
    db: KlineStore = app.state.kline_db
    now = int(time.time() * 1000)
    lo = now - max(1, min(int(days), 30)) * 86_400_000

    def load(iv: str) -> list[list]:
        cur = db._conn.execute(  # noqa: SLF001 - 只读
            "SELECT ts,o,h,l,c,v,quote_volume,taker_buy_base,taker_buy_quote,trades "
            "FROM bars WHERE symbol=? AND market='futures' AND interval=? AND ts BETWEEN ? AND ? "
            "ORDER BY ts", (symbol, iv, lo, now))
        return [[r[0], r[1], r[2], r[3], r[4], r[5], None, r[6], r[9], r[7], r[8], None]
                for r in cur]

    native = await asyncio.to_thread(load, interval)
    source = await asyncio.to_thread(load, base)
    result = compare(native, source, interval, base_interval=base, now_ms=now)
    result.update({"symbol": symbol, "base": base, "window_days": days,
                   "native_bars": len(native), "base_bars": len(source)})
    return JSONResponse(result)


@app.post("/api/kline-source-repair")
async def api_kline_source_repair(payload: dict):
    """把"低可信来源"占用的区间重新入队，让归档/REST 用更高优先级覆盖。

    只重拉时间范围，不做删除：upsert 的 rank 守卫保证高优先级来源才能覆盖。
    """
    from .kline_integrity import INTERVAL_MS

    symbol = str(payload.get("symbol") or "").strip()
    interval = str(payload.get("interval") or "").strip()
    market = str(payload.get("market") or "futures")
    if not symbol or interval not in INTERVAL_MS:
        return JSONResponse({"error": "symbol/interval invalid"}, status_code=400)
    db: KlineStore = app.state.kline_db
    rows = await asyncio.to_thread(lambda: db._conn.execute(  # noqa: SLF001 - 只读
        "SELECT MIN(ts), MAX(ts), COUNT(*) FROM bars WHERE symbol=? AND market=? "
        "AND interval=? AND source IN ('ccxt','ws','local')",
        (symbol, market, interval)).fetchone())
    low, high, count = rows if rows else (None, None, 0)
    if not count or low is None:
        return {"queued": 0, "detail": "该序列没有低可信来源的行"}
    queued = await asyncio.to_thread(
        db.enqueue_repair, symbol, interval, low, high, "source-audit", priority=4,
        detail=f"用归档/REST 覆盖 {count} 根低可信来源行", market=market)
    if queued:
        app.state.kline_repair.wake()
    return {"queued": 1 if queued else 0, "bars": int(count),
            "range": [int(low), int(high)], "detail": "已入队重拉区间"}


@app.get("/api/kline-health/summary")
async def api_kline_health_summary(intervals: str = "1m,15m,1h,1d",
                                   days: int = 7, limit: int = 300,
                                   include_orphans: int = 0):
    """全量序列概览：一次 SQL 聚合出覆盖/缺口/尾部延迟，供健康中心表格用。

    口径：expected = (max-min)/step+1，missing = expected - count。
    只对「连续交易」的市场严格成立（加密货币 24/7）；TradFi 标了 session_based。
    """
    from .kline_integrity import INTERVAL_MS

    ivs = [i.strip() for i in intervals.split(",") if i.strip() in INTERVAL_MS]
    if not ivs:
        return JSONResponse({"error": "no valid interval"}, status_code=400)
    db: KlineStore = app.state.kline_db
    now = int(time.time() * 1000)
    days = max(1, min(int(days), 90))
    since = now - days * 86_400_000

    placeholders = ",".join("?" for _ in ivs)
    sql = (f"SELECT symbol, market, interval, COUNT(*) n, MIN(ts) lo, MAX(ts) hi, "
           f"SUM(closed=0) open_n FROM bars WHERE interval IN ({placeholders}) "
           f"AND ts>=? GROUP BY symbol, market, interval")
    rows = await asyncio.to_thread(
        lambda: db._conn.execute(sql, (*ivs, since)).fetchall())  # noqa: SLF001 - 只读聚合

    # 同一 symbol 可能同时有 spot 与 futures 两条序列（BTCUSDT 就是），
    # 按 (symbol, market) 取来源，否则 futures 行会被 spot 的 source 覆盖。
    meta: dict[tuple[str, str], set[str]] = {}
    for it in app.state.store.config.items.values():
        meta.setdefault((it.symbol, ""), set()).add(getattr(it, "source", ""))
    sources_by_symbol: dict[str, set[str]] = {}
    for it in app.state.store.config.items.values():
        sources_by_symbol.setdefault(it.symbol, set()).add(getattr(it, "source", ""))

    def source_for(symbol: str, market: str) -> str:
        pool = sources_by_symbol.get(symbol, set())
        if market == "spot":
            return "binance_spot" if "binance_spot" in pool else (sorted(pool)[0] if pool else "")
        for name in ("binance_futures", "binance_tradifi"):
            if name in pool:
                return name
        return sorted(pool)[0] if pool else ""

    # 只统计当前自选里的标的：库里还留着一堆已经删掉的品种，
    # 它们当然"滞后几千分钟"，混进来只会让人以为系统坏了（实测 34 条这种孤儿）。
    # 只统计"自选里真正在用的那条序列"：
    # BTCUSDT 同时有 futures 与 spot 两条，UI 用的是 futures；
    # 把停更 6 天的 spot 序列也列进健康表，只会让人以为系统坏了。
    watching: dict[str, set[str]] = {}
    for it in app.state.store.config.items.values():
        kind = "spot" if getattr(it, "source", "") == "binance_spot" else "futures"
        watching.setdefault(it.symbol, set()).add(kind)
    include_orphans = bool(include_orphans)

    out = []
    for symbol, market, interval, n, lo, hi, open_n in rows:
        if not include_orphans and market not in watching.get(symbol, set()):
            continue
        stale_threshold = max(INTERVAL_MS[interval] * 3, 10 * 60_000)
        step = INTERVAL_MS[interval]
        expected = max(1, (hi - lo) // step + 1)
        missing = max(0, expected - int(n))
        out.append({
            "symbol": symbol, "interval": interval,
            "bars": int(n), "closed_bars": int(n) - int(open_n or 0),
            "coverage": round(int(n) / expected, 4),
            "missing_bars": missing,
            "coverage_start": lo, "coverage_end": hi,
            "tail_delay_ms": now - hi,
            # 滞后阈值要跟"后台尾部同步节奏"对齐（10 分钟一轮）：
        # 1m 用 3 个周期（3 分钟）判定，会在两轮同步之间永远报警
        # （实测 36 条 1m 序列尾部 3 分钟就报 stale，全是假警报）。
        "stale": (now - hi) > stale_threshold,
            "gapped": missing > 0,
            "market": market,
            "source": source_for(symbol, market),
            "session_based": source_for(symbol, market) in ("binance_tradifi",
                                                            "global_stock", "cn_stock"),
        })
    # 给缺口标原因：是"归档还没发布"，还是"已入队等修复"。
    # 用户看到"缺 1441 根"时需要知道这是不是坏了——绝大多数时候不是。
    from datetime import date as _date, datetime as _dt, timedelta as _td, timezone as _tz
    from .kline_archive import cached_published

    today_utc = _dt.now(_tz.utc).date()
    recent_utc_days = [today_utc, today_utc - _td(days=1)]
    for row in out:
        if not (row["gapped"] or row["stale"]):
            row["blocked"] = ""
            continue
        # 概览只给结论，不猜具体哪一天：缺口中段可能远离 coverage_end，
        # 用 coverage_end 推日期会指到错误的日子（实测把 12-09 报成 12-10）。
        # 精确日期由单序列体检 /api/kline-health/series 的 gaps[].reason 给。
        if row["tail_delay_ms"] > 2 * 86_400_000:
            # 落后超过两天：不是"今天没源"，而是这个周期根本没人请求
            # （例如用户从没打开过该标的的这一档），说清原因别甩锅给归档。
            row["blocked"] = "长期未更新（该周期近期未被请求）"
        elif any(cached_published(d) is False for d in recent_utc_days):
            row["blocked"] = "等待归档发布（当日数据尚未生成）"
        elif all(cached_published(d) for d in recent_utc_days):
            row["blocked"] = "归档已有，等待修复任务"
        else:
            row["blocked"] = "已入队待修复"
    out.sort(key=lambda r: (r["coverage"], -r["tail_delay_ms"]))
    summary = {
        "series": len(out),
        "ok": sum(1 for r in out if not r["gapped"] and not r["stale"]),
        "gapped": sum(1 for r in out if r["gapped"]),
        "stale": sum(1 for r in out if r["stale"]),
        "missing_bars": sum(r["missing_bars"] for r in out),
    }
    return JSONResponse({"quality": "ok", "generated_at": now,
                         "window_days": days, "summary": summary,
                         "rows": out[:max(1, min(int(limit), 2000))]})


@app.get("/api/kline-health/series")
async def api_kline_health_series(symbol: str, interval: str = "1m",
                                  market: str = "futures", days: int = 7):
    """单条 K 线序列的完整体检：覆盖、缺口、尾部延迟、来源、修复任务。

    预期根数 = 覆盖区间内按周期应有的根数（加密货币 24/7；TradFi 永续按
    实际覆盖跨度计算，仅供参考，会明确标注 session_based）。
    不以"看起来正常"为准：缺口段逐个返回，超过 1.5 个周期才算缺。
    """
    from .kline_integrity import INTERVAL_MS

    store: KlineStore = app.state.kline_db
    step = INTERVAL_MS.get(interval)
    if step is None:
        return JSONResponse({"error": f"unsupported interval {interval}"}, status_code=400)
    days = max(1, min(int(days), 90))
    now = int(time.time() * 1000)
    stats = await asyncio.to_thread(store.bar_stats, symbol, interval, market)
    if not stats["bars"]:
        return JSONResponse({"quality": "empty", "symbol": symbol, "interval": interval,
                             "market": market, "bars": 0,
                             "detail": "该序列没有任何数据"})
    start, end = stats["coverage_start"], stats["coverage_end"]
    # 起点必须对齐到周期网格：missing_ranges 按 step 逐格比对，
    # 未对齐的起点（如 07:05:23）会让每一格都对不上，整段被误判为缺失。
    window_start = max(start, now - days * 86_400_000)
    window_start = ((window_start + step - 1) // step) * step

    item = next((it for it in app.state.store.config.items.values()
                 if it.symbol == symbol), None)
    source = getattr(item, "source", "") if item else ""
    session_based = source in ("binance_tradifi", "global_stock", "cn_stock")

    # 只在「已有数据的区间」里找缺口：覆盖终点之后属于"尾部滞后"，
    # 混进缺口会算出 0% 这种没用又吓人的数字。
    scan_end = min(now, end)
    gaps: list[tuple[int, int]] = []
    if scan_end > window_start:
        raw = await asyncio.to_thread(store.missing_ranges, symbol, interval,
                                      window_start, scan_end, market)
        gaps = [(a, b) for a, b in raw if b - a >= step]
    missing_bars = sum((b - a) // step + 1 for a, b in gaps)

    from . import market_calendar

    market_kind = "us" if session_based else ""
    if session_based:
        expected = market_calendar.expected_slots(step, window_start, scan_end,
                                                  market=market_kind or "us")
        slots = max(1, int(expected or 1))
        # 休市时段本来就没有 K 线，不能算缺口：按"实际缺在交易时段内"的根数算。
        real_missing = 0
        for a, b in gaps:
            if market_calendar.classify_gap(a, b, step, market_kind or "us") == "real":
                real_missing += (b - a) // step + 1
        missing_bars = real_missing
    else:
        slots = max(1, (scan_end - window_start) // step + 1)
    coverage = max(0.0, min(1.0, (slots - missing_bars) / slots))
    from datetime import datetime as _dt2, timezone as _tz2
    from .kline_archive import cached_published

    def gap_reason(a: int, b: int) -> str:
        # 缺口可能跨多个 UTC 日：按天逐个看，报第一个还没发布的。
        from .kline_archive import day_slices
        span_days = list(day_slices(a, max(a, b - step)))
        for day in span_days:
            if cached_published(day) is False:
                return f"等待归档发布（{day.isoformat()} UTC）"
        if span_days and all(cached_published(d) for d in span_days):
            return "归档已有，等待修复任务"
        return "已入队待修复"

    gap_items = [{"start": a, "end": b, "bars": (b - a) // step + 1,
                  "label": (market_calendar.classify_gap(a, b, step, market_kind or "us")
                            if session_based else "unknown"),
                  "reason": gap_reason(a, b)}
                 for a, b in gaps[:5]]
    tail_delay_ms = now - end

    tasks = await asyncio.to_thread(store.pending_repairs, symbol, 10)
    rows = (app.state.kline_db._conn.execute(  # noqa: SLF001 - 只读统计
        "SELECT source, COUNT(*) FROM bars WHERE symbol=? AND market=? AND interval=? "
        "GROUP BY source", (symbol, market, interval)).fetchall())

    return JSONResponse({
        "quality": ("ok" if not gaps and tail_delay_ms < max(step * 3, 600_000)
                    else "gap" if gaps and tail_delay_ms < max(step * 3, 600_000)
                    else "stale" if not gaps
                    else "gap+stale"),
        "symbol": symbol, "interval": interval, "market": market,
        "source": source, "session_based": session_based,
        "bars": stats["bars"], "open_bars": stats["open_bars"],
        "coverage_start": start, "coverage_end": end,
        "window_days": days,
        "expected_bars": slots, "missing_bars": missing_bars,
        "coverage": round(coverage, 4),
        "tail_delay_ms": tail_delay_ms,
        "stale": tail_delay_ms > max(step * 3, 600_000),
        "gaps": gap_items,
        "calendar": market_calendar.available(),
        "gap_count": len(gaps),
        "sources": {r[0]: r[1] for r in rows},
        "repair_pending": len(tasks),
        "repair_tasks": tasks[:5],
        "note": ("TradFi 标的有交易时段，coverage 按实际覆盖跨度估算，仅供参考"
                 if session_based else "24/7 市场，coverage 可直接对照"),
    })


@app.get("/api/derivatives/status")
async def api_derivatives_status():
    collector = getattr(app.state, "derivatives", None)
    store: DerivativeStore = app.state.derivative_store
    payload = {"enabled": collector is not None, "store": await asyncio.to_thread(store.stats)}
    if collector is not None:
        payload["collector"] = collector.stats()
    if app.state.market_data_v2 is not None:
        scheduler = getattr(app.state, "market_data_v2_scheduler", None)
        payload["engine"] = {"mode": app.state.market_data_v2.mode,
                             "scheduler": scheduler.snapshot() if scheduler else None}
    return JSONResponse(payload)


@app.get("/api/derivatives/oi")
async def api_derivatives_oi(symbol: str, hours: int = 24):
    v2 = _v2_engine()
    if v2 is not None and engine_mode() == "v2":
        instrument = _v2_instrument(symbol)
        if instrument is not None and instrument.is_perp:
            payload = v2.oi(instrument, "5m", hours)
            points = [{"ts": p["ts"], "oi": p["amount"], "oi_value": p["value"]}
                      for p in payload.get("points", [])]
            return JSONResponse({
                "symbol": symbol, "interval": "5m",
                "source": payload.get("source"),
                "quality": payload.get("quality"),
                "coverage_start": payload.get("coverage_start"),
                "native_sampling": True, "amount_unit": "contracts",
                "points": points,
            })
    store: DerivativeStore = app.state.derivative_store
    since = int(time.time() * 1000) - max(1, min(hours, 24 * 400)) * 3_600_000
    rows = await asyncio.to_thread(store.oi_series, symbol, since, 4000)
    return JSONResponse({
        "symbol": symbol,
        "interval": "5m",
        "source": "binance-fapi openInterestHist",
        "quality": "ok" if rows else "insufficient",
        "coverage_start": rows[0]["ts"] if rows else None,
        "points": rows,
    })


@app.get("/api/derivatives/funding")
async def api_derivatives_funding(symbol: str, limit: int = 100):
    v2 = _v2_engine()
    if v2 is not None and engine_mode() == "v2":
        instrument = _v2_instrument(symbol)
        if instrument is not None and instrument.is_perp:
            rows = v2.store.funding_series(instrument.exchange, instrument.market_type,
                                           instrument.native_symbol,
                                           max(1, min(int(limit), 1000)))
            return JSONResponse({
                "symbol": symbol, "source": "v2 native funding",
                "quality": "ok" if rows else "insufficient",
                "points": rows,
            })
    store: DerivativeStore = app.state.derivative_store
    rows = await asyncio.to_thread(store.funding_series, symbol, max(1, min(limit, 1000)))
    return JSONResponse({
        "symbol": symbol,
        "source": "binance-fapi fundingRate",
        "quality": "ok" if rows else "insufficient",
        "points": rows,
    })


@app.get("/api/derivatives/liquidation")
async def api_derivatives_liquidation(symbol: str, hours: int = 1, bucket: str = "1m"):
    v2 = _v2_engine()
    if v2 is not None and engine_mode() == "v2":
        instrument = _v2_instrument(symbol)
        if instrument is not None and instrument.is_perp:
            bucket_ms = INTERVAL_MS.get(bucket, 60_000)
            since = int(time.time() * 1000) - max(1, min(hours, 24 * 30)) * 3_600_000
            stats = v2.store.liquidation_stats(
                instrument.exchange, instrument.market_type,
                instrument.native_symbol, since, bucket_ms)
            if stats.get("event_count") or getattr(
                    app.state, "market_data_v2_realtime", None) is None:
                return JSONResponse({**stats, "source": "cryptofeed-liquidation",
                                     "quality": "ok" if stats.get("event_count") else "insufficient"})
    store: DerivativeStore = app.state.derivative_store
    bucket_ms = INTERVAL_MS.get(bucket, 60_000)
    since = int(time.time() * 1000) - max(1, min(hours, 24 * 30)) * 3_600_000
    stats = await asyncio.to_thread(store.liquidation_stats, symbol, since, bucket_ms)
    return JSONResponse(stats)


@app.get("/api/search")
async def api_search(q: str, limit: int = 12):
    """搜索币安官方 exchangeInfo。"""
    query = (q or "").strip()
    limit = max(1, min(int(limit), 20))
    if not query:
        return JSONResponse({"q": query, "items": [], "errors": [], "notes": []})

    store: SnapshotStore = app.state.store
    tasks = [
        search_binance(app.state.http, query, limit,
                       gateway=getattr(app.state, "binance_gateway", None)),
        search_tencent(app.state.http, query, limit),
    ]
    labels = ["binance", "tencent"]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    items: list[dict] = []
    errors: list[str] = []
    for label, result in zip(labels, results):
        if isinstance(result, Exception):
            log.warning("搜索 %s 失败: %s", label, result)
            errors.append(f"{label}: {type(result).__name__}")
            continue
        for item in result:
            provider = item["provider"]
            symbol = item["symbol"]
            found = next(
                (it for it in store.config.items.values()
                 if it.source == provider and it.symbol == symbol),
                None,
            )
            item["in_dashboard"] = found is not None
            item["in_watchlist"] = bool(found and store.is_watchlisted(found.key))
            # 现货结果即使尚未注册也带候选 key，前端可直接加入自选。
            item["key"] = found.key if found else item.get("key")
            items.append(item)
    # 降级说明与"致命错误"分开：
    # errors = 某个源直接抛异常；notes = 该源暂不可用但其他源正常。
    # 之前 search_binance 把 BinanceUnavailable 吞成 []，用户只看到"没有找到结果"，
    # 完全不知道是币安目录被地区限制挡住了。
    notes: list[str] = []
    try:
        bstate = binance_universe_state()
        if bstate.get("blocked"):
            notes.append(f"币安目录暂不可用（{bstate.get('blocked_reason') or '地区限制'}），仅腾讯通道可用")
        elif bstate.get("cooling"):
            notes.append("币安目录限频冷却中，仅腾讯通道可用")
    except Exception:  # noqa: BLE001 - 状态查询失败不影响搜索本身
        pass
    return JSONResponse({"q": query, "items": items, "errors": errors, "notes": notes})


@app.get("/api/tts/voices")
async def api_tts_voices():
    return JSONResponse(tts_service.voices_payload())


@app.post("/api/tts")
async def api_tts(payload: dict):
    """资讯语音：Edge TTS 优先，Kokoro 本地兜底。

    前端拿到音频 Blob 后播放；失败时可用浏览器 SpeechSynthesis 作为最后兜底。
    """
    text = str(payload.get("text") or "")
    voice = str(payload.get("voice") or "") or None
    rate = str(payload.get("rate") or "") or None
    if not tts_service.clean_text(text):
        return JSONResponse({"error": "text 不能为空"}, status_code=400)
    try:
        data, media, engine = await tts_service.synthesize(text, voice=voice, rate=rate)
    except tts_service.TTSUnavailable as exc:
        return JSONResponse({"error": str(exc)[:500]}, status_code=503)
    return Response(
        content=data,
        media_type=media,
        headers={
            "X-Tboard-TTS-Engine": engine,
            "Cache-Control": "private, max-age=86400",
        },
    )


_LOGO_CACHE: dict[str, tuple[bytes, str]] = {}
_LOGO_CACHE_MAX = 512


def _logo_cache_put(cache: dict[str, tuple[bytes, str]], key: str,
                    value: tuple[bytes, str], limit: int = _LOGO_CACHE_MAX) -> None:
    """写入图标缓存并按插入顺序淘汰最旧条目，三份缓存共用同一上限策略。"""
    cache[key] = value
    while len(cache) > limit:
        cache.pop(next(iter(cache)))


@app.get("/api/coin-info")
async def api_coin_info():
    """币种信息：市值 / 市值排名 / 24h成交额（来自币安资产接口，后端每 5 分钟刷新）。"""
    return JSONResponse({
        "updated": getattr(app.state, "coin_info_ts", 0),
        "items": getattr(app.state, "coin_info", {}),
    })


@app.post("/api/premium-batch")
async def api_premium_batch(payload: dict):
    """批量返回 TradFi 正股溢价；首次可能返回 warming，后台预热后再取。"""
    store: SnapshotStore = app.state.store
    keys = payload.get("keys") or []
    if not isinstance(keys, list):
        return JSONResponse({"items": {}})
    items = []
    ticks = {}
    for key in keys[:400]:
        key = str(key)
        item = store.config.items.get(key)
        if item is None or item.market != "us_perp" or item.source != "binance_tradifi":
            continue
        items.append(item)
        ticks[key] = store.get_tick(key)
    try:
        return JSONResponse({"items": await premium_batch(items, ticks)})
    except Exception as exc:  # noqa: BLE001
        log.warning("批量溢价计算失败: %r", exc)
        return JSONResponse({"items": {}})


@app.get("/api/market-sessions")
async def api_market_sessions():
    """各市场交易时段与下一个时段边界（纯规则推算：无网络、无 IO、无 await）。

    每行都带 `quality` / `source` / `coverage_start`，方便前端标注「规则推算、
    未含节假日日历」，而不是把推算结果说成交易所官方状态。
    """
    now_ms = int(time.time() * 1000)
    return JSONResponse({
        "server_ts": now_ms,
        "coverage_start": MARKET_SESSION_RULES_COVERAGE_START_MS,
        "items": all_sessions(now_ms),
    })


@app.get("/api/market-mode")
async def api_market_mode():
    failover = getattr(app.state, "failover", None)
    if failover is None:
        return JSONResponse({"mode": "auto", "active": "binance", "reason": "", "since": 0})
    return JSONResponse(failover.state())


@app.post("/api/market-mode")
async def api_set_market_mode(payload: dict):
    mode = str(payload.get("mode") or "").strip().lower()
    if mode not in ("auto", "binance", "okx"):
        return JSONResponse({"error": "mode must be auto, binance or okx"}, status_code=400)
    await _apply_market_mode(mode)
    failover = getattr(app.state, "failover", None)
    return JSONResponse(failover.state() if failover is not None else {"mode": mode})


@app.get("/api/premium")
async def api_premium(key: str):
    """TradFi 永续相对 Yahoo 正股/汇率的溢价（参考指标，正股行情可能延迟）。"""
    store: SnapshotStore = app.state.store
    item = store.config.items.get(key)
    if item is None:
        return JSONResponse({"available": False, "reason": "unknown_key"}, status_code=404)
    if item.market != "us_perp" or item.source != "binance_tradifi":
        return JSONResponse({"available": False, "reason": "not_tradfi"})
    try:
        tick = store.get_tick(key)
        return JSONResponse(await premium_for(item, tick))
    except Exception as exc:  # noqa: BLE001 - 备用指标失败不影响行情
        log.warning("溢价计算失败 %s: %r", key, exc)
        return JSONResponse({"available": False, "reason": type(exc).__name__})


@app.get("/api/logo/{base}")
async def api_logo(base: str):
    """标的图标：加密标的走币安 CDN，经后端取图并缓存（前端同源加载，规避直连失败）。"""
    base = re.sub(r"[^A-Za-z0-9]", "", base)[:16].upper()
    if not base:
        return JSONResponse({"error": "bad base"}, status_code=400)
    cached = _LOGO_CACHE.get(base)
    if cached is not None:
        return Response(content=cached[0], media_type=cached[1],
                        headers={"Cache-Control": "max-age=86400"})
    try:
        r = await app.state.http.get(
            f"https://bin.bnbstatic.com/static/assets/logos/{base}.png", timeout=8
        )
    except Exception:  # noqa: BLE001
        return JSONResponse({"error": "fetch failed"}, status_code=502)
    ctype = (r.headers.get("content-type") or "").split(";")[0].strip()
    if r.status_code != 200 or not ctype.startswith("image/") or len(r.content) < 64:
        return JSONResponse({"error": "not found"}, status_code=404)
    # 图标是原始字节，没有上限会随标的总数一直涨；超过容量按插入顺序淘汰。
    _logo_cache_put(_LOGO_CACHE, base, (r.content, ctype))
    return Response(content=r.content, media_type=ctype,
                    headers={"Cache-Control": "max-age=86400"})


_LOGO_STOCK_CACHE: dict[str, tuple[bytes, str]] = {}


@app.get("/api/logo-stock/{ticker}")
async def api_logo_stock(ticker: str):
    """股票/ETF 图标：Financial Modeling Prep 公开 logo（后端缓存）。

    币安对 TradFi 标的不提供图标 CDN（403），这里用第三方公司 logo；
    失败时前端回退 TradingView / 首字母色块。
    """
    ticker = re.sub(r"[^A-Za-z0-9.]", "", ticker)[:16].upper()
    if not ticker:
        return JSONResponse({"error": "bad ticker"}, status_code=400)
    cached = _LOGO_STOCK_CACHE.get(ticker)
    if cached is not None:
        return Response(content=cached[0], media_type=cached[1],
                        headers={"Cache-Control": "max-age=86400"})
    try:
        r = await app.state.http.get(
            f"https://financialmodelingprep.com/image-stock/{ticker}.png",
            headers={"User-Agent": "Mozilla/5.0"}, timeout=10,
        )
    except Exception:  # noqa: BLE001
        return JSONResponse({"error": "fetch failed"}, status_code=502)
    ctype = (r.headers.get("content-type") or "").split(";")[0].strip()
    if r.status_code != 200 or not ctype.startswith("image/") or len(r.content) < 256:
        return JSONResponse({"error": "not found"}, status_code=404)
    _logo_cache_put(_LOGO_STOCK_CACHE, ticker, (r.content, ctype))
    return Response(content=r.content, media_type=ctype,
                    headers={"Cache-Control": "max-age=86400"})


_LOGO_TV_CACHE: dict[str, tuple[bytes, str]] = {}


@app.get("/api/logo-tv/{slug}")
async def api_logo_tv(slug: str):
    """股票/金属等图标：TradingView logo CDN（币安图表合作方），后端缓存。"""
    slug = re.sub(r"[^A-Za-z0-9-]", "", slug)[:64].lower()
    if not slug:
        return JSONResponse({"error": "bad slug"}, status_code=400)
    cached = _LOGO_TV_CACHE.get(slug)
    if cached is not None:
        return Response(content=cached[0], media_type=cached[1],
                        headers={"Cache-Control": "max-age=86400"})
    try:
        r = await app.state.http.get(
            f"https://s3-symbol-logo.tradingview.com/{slug}.svg",
            headers={"User-Agent": "Mozilla/5.0"}, timeout=10,
        )
    except Exception:  # noqa: BLE001
        return JSONResponse({"error": "fetch failed"}, status_code=502)
    ctype = (r.headers.get("content-type") or "").split(";")[0].strip()
    if r.status_code != 200 or len(r.content) < 32 or "svg" not in ctype:
        return JSONResponse({"error": "not found"}, status_code=404)
    _logo_cache_put(_LOGO_TV_CACHE, slug, (r.content, ctype))
    return Response(content=r.content, media_type=ctype,
                    headers={"Cache-Control": "max-age=86400"})


@app.get("/api/watchlist")
async def api_watchlist():
    store: SnapshotStore = app.state.store
    group = next((g for g in store.config.groups if g.id == "user:watchlist"), None)
    keys = list(group.keys) if group else []
    return JSONResponse({"entries": watchlist.load(), "keys": keys},
                        headers={"Cache-Control": "no-store"})


@app.get("/api/calendar/config")
async def api_calendar_config():
    """Google 日历 iCal 配置（共享数据目录，只保存只读订阅地址）。"""
    return JSONResponse(calendar_feed.load_config(), headers={"Cache-Control": "no-store"})


@app.put("/api/calendar/config")
async def api_calendar_config_put(payload: dict):
    try:
        config = await asyncio.to_thread(calendar_feed.save_config, payload)
    except (TypeError, ValueError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except OSError as exc:
        return JSONResponse({"error": f"写入日历配置失败：{exc}"}, status_code=500)
    return JSONResponse({"ok": True, **config})


@app.get("/api/calendar/events")
async def api_calendar_events(days: int = 45):
    url = await asyncio.to_thread(calendar_feed.load_url)
    if not url:
        return JSONResponse({"available": False, "reason": "not_configured", "events": []})
    try:
        result = await calendar_feed.fetch_events(app.state.http, url, days)
    except ValueError as exc:
        return JSONResponse({"available": False, "reason": calendar_feed.error_reason(exc), "events": []}, status_code=502)
    except (httpx.HTTPError, OSError):
        return JSONResponse({"available": False, "reason": "日历源读取失败，请检查订阅地址或网络", "events": []}, status_code=502)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.get("/api/ui/groups")
async def api_ui_groups_get():
    """自选分组（收藏/我的分组）跨端共享；文件在 data_dir() 下。"""
    config = await asyncio.to_thread(user_settings.load)
    return JSONResponse({"config": config}, headers={"Cache-Control": "no-store"})


@app.put("/api/ui/groups")
async def api_ui_groups_put(payload: dict):
    try:
        config = await asyncio.to_thread(user_settings.save, payload.get("config"))
    except (TypeError, ValueError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except OSError as exc:
        return JSONResponse({"error": f"写入分组失败：{exc}"}, status_code=500)
    return JSONResponse({"ok": True, "config": config})


@app.put("/api/watchlist/order")
async def api_watchlist_order(payload: dict):
    """保存手动拖拽顺序。"""
    order = payload.get("order")
    if not isinstance(order, list):
        return JSONResponse({"error": "order must be a list"}, status_code=400)
    cleaned = watchlist.set_order([str(x) for x in order])
    store: SnapshotStore = app.state.store
    store.set_watch_order(cleaned)
    await _broadcast_watchlist(store)
    return JSONResponse({"ok": True, "order": cleaned})


@app.post("/api/watchlist")
async def api_watchlist_add(payload: dict):
    """添加自选并动态挂到对应数据源（无需重启）。"""
    store: SnapshotStore = app.state.store
    source = str(payload.get("source") or "").lower()
    label = str(payload.get("label") or payload.get("name") or "").strip()[:80]

    if source == "binance":
        ticker = str(payload.get("ticker") or "").upper().strip()
        if not re.fullmatch(r"[A-Z0-9]{1,12}", ticker):
            return JSONResponse({"error": "invalid binance ticker"}, status_code=400)
        try:
            universe = await binance_universe(
                app.state.http, gateway=getattr(app.state, "binance_gateway", None))
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"error": f"binance: {type(exc).__name__}"}, status_code=502)
        row = next((r for r in universe if r["ticker"] == ticker), None)
        if row is None:
            return JSONResponse({"error": "not in binance equity perps"}, status_code=404)
        symbol = row["symbol"]
        is_crypto = bool(row.get("is_crypto"))
        tag = (str(payload.get("tag") or "").replace("永续", "")
               or ("加密" if is_crypto else UNDERLYING_TAG.get(row.get("underlying_type") or "", "美股")))
        key = f"{ticker}USDT.WATCH"
        item = DisplayItem(
            key=key, label=label or ticker,
            market="crypto" if is_crypto else "us_perp",
            source="binance_futures" if is_crypto else "binance_tradifi",
            symbol=symbol, tag=tag,
        )
        kind, value = "binance", ticker
        entry = {"ticker": ticker, "name": item.label,
                 "source": "crypto" if is_crypto else "tradifi", "tag": tag}
    elif source in ("global_stock", "cn_stock"):
        market = str(payload.get("market") or "").lower()
        symbol = str(payload.get("symbol") or "").strip()
        exchange = str(payload.get("exchange") or "").lower()
        if source == "cn_stock":
            if not re.fullmatch(r"\d{6}", symbol):
                return JSONResponse({"error": "invalid A-share code"}, status_code=400)
            market = "cn"
            suffix = exchange.upper() if exchange in ("sh", "sz") else (
                "SH" if symbol.startswith(("6", "5")) else "SZ")
            key, tag = f"{symbol}.{suffix}", "A股"
        elif market == "hk":
            digits = re.sub(r"\D", "", symbol)
            if not 4 <= len(digits) <= 5:
                return JSONResponse({"error": "invalid HK code"}, status_code=400)
            symbol = digits.zfill(5)
            key, tag = f"{digits.zfill(4)}.HK", "港股"
        else:
            market = "us"
            symbol = symbol.upper()
            if not re.fullmatch(r"[A-Z0-9.-]{1,10}", symbol):
                return JSONResponse({"error": "invalid US ticker"}, status_code=400)
            key, tag = f"{symbol}.US", "美股"
        item = DisplayItem(
            key=key, label=label or symbol, market=market,
            source=source, symbol=symbol, tag=tag,
        )
        kind, value = "stock", key
        entry = {"key": key, "source": source, "symbol": symbol,
                 "market": market, "label": item.label}
    else:
        return JSONResponse({"error": "source must be binance/global_stock/cn_stock"},
                            status_code=400)

    existing = next(
        (it for it in store.config.items.values()
         if it.source == item.source and it.symbol == item.symbol),
        None,
    )
    if existing is not None:
        if store.is_watchlisted(existing.key):
            return JSONResponse({
                "ok": True, "already": True, "key": existing.key,
                "in_watchlist": True,
            })
        watchlist.add_ref(existing.key)
        store.register_watch_ref(existing.key)
        await _broadcast_watchlist(store)
        return JSONResponse({
            "ok": True, "already": False, "key": existing.key,
            "in_watchlist": True,
            "item": {"key": existing.key, "label": existing.label,
                     "symbol": existing.symbol, "source": existing.source},
        })

    if kind == "stock":
        watchlist.add_stock(entry)
    else:
        watchlist.add(kind, entry)
    store.register_item(item)
    try:
        src_name = ("binance_futures" if item.source == "binance_futures"
                    else "binance_us_perps" if item.source == "binance_tradifi"
                    else item.source)
        src = next((s for s in app.state.sources
                    if getattr(s, "name", "") == src_name), None)
        if src is None:
            raise RuntimeError("source 未启动")
        if item.source in ("global_stock", "cn_stock"):
            # 现货源只追加轮询列表，下一轮报价自动带上，无需等待网络。
            added = await src.add_item(item)
            if not added:
                raise RuntimeError("source 未接受该标的")
        else:
            # 币安合约 add_item 会重订阅 WS + REST 拉一次快照，不能在请求里等；
            # 先返回让 UI 立刻关闭，行情几秒内由后台挂上。
            async def _attach_source() -> None:
                try:
                    await src.add_item(item)
                except Exception as exc:  # noqa: BLE001
                    log.warning("后台挂载自选行情失败 %s: %s", key, exc)

            asyncio.create_task(_attach_source())
    except Exception as exc:  # noqa: BLE001
        store.remove_item(key)
        if kind == "stock":
            watchlist.remove_stock(key)
        else:
            watchlist.remove(kind, value)
        try:
            if 'src' in locals() and src is not None:
                await src.remove_item(key)
        except Exception:  # noqa: BLE001
            pass
        log.warning("添加自选失败 %s: %s", key, exc)
        return JSONResponse({"error": f"source: {type(exc).__name__}"}, status_code=502)

    if kind == "stock":
        register_alias(item.symbol, item.label, str(payload.get("name") or ""))
        news_store = getattr(app.state, "news_store", None)
        _note_news_watchlist_change(app.state, news_store)
    elif item.market != "crypto":
        ticker = item.symbol[:-4] if item.symbol.endswith("USDT") else item.symbol
        register_alias(ticker, item.label, str(payload.get("name") or ""))
        news_store = getattr(app.state, "news_store", None)
        _note_news_watchlist_change(app.state, news_store)

    await _broadcast_watchlist(store)
    return JSONResponse({"ok": True, "key": key, "in_watchlist": True,
                         "item": {"key": key, "label": item.label,
                                  "symbol": item.symbol, "source": item.source}})


@app.post("/api/watchlist/ref")
async def api_watchlist_add_ref(payload: dict):
    """把「全部」里的内置标的加入收藏（ref，不新建订阅）。"""
    key = str(payload.get("key") or "").strip()
    store: SnapshotStore = app.state.store
    if key not in store.config.items:
        return JSONResponse({"error": "unknown key"}, status_code=404)
    watchlist.add_ref(key)
    store.register_watch_ref(key)
    await _broadcast_watchlist(store)
    return JSONResponse({"ok": True, "key": key, "in_watchlist": True})


@app.delete("/api/watchlist")
async def api_watchlist_remove(key: str):
    """移除自选：*.WATCH 会停订阅；内置 key 只从自选分组移除。"""
    store: SnapshotStore = app.state.store
    if not store.is_watchlisted(key) and not key.endswith(".WATCH"):
        return JSONResponse({"error": "不在自选中"}, status_code=404)

    if not key.endswith(".WATCH"):
        if watchlist.has_stock(key):
            item = store.config.items.get(key)
            watchlist.remove_stock(key)
            store.remove_item(key)
            if item is not None:
                src = next((s for s in app.state.sources
                            if getattr(s, "name", "") == item.source), None)
                if src is not None:
                    try:
                        await src.remove_item(key)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("停止动态现货行情失败 %s: %s", key, exc)
            await _broadcast_watchlist(store)
            return JSONResponse({"ok": True, "key": key, "stock": True})
        watchlist.remove_ref(key)
        store.unregister_watch_ref(key)
        await _broadcast_watchlist(store)
        return JSONResponse({"ok": True, "key": key, "ref": True})

    item = store.config.items.get(key)
    if item is None:
        return JSONResponse({"error": "not found"}, status_code=404)

    kind = "binance"
    value = item.symbol[:-4] if item.symbol.endswith("USDT") else item.symbol
    src_name = "binance_futures" if item.source == "binance_futures" else "binance_us_perps"

    watchlist.remove(kind, value)
    store.remove_item(key)
    src = next((s for s in app.state.sources if getattr(s, "name", "") == src_name), None)
    if src is not None:
        try:
            await src.remove_item(key)
        except Exception as exc:  # noqa: BLE001
            log.warning("停止自选行情失败 %s: %s", key, exc)

    await _broadcast_watchlist(store)
    return JSONResponse({"ok": True, "key": key})


@app.post("/api/telegram/test")
async def api_telegram_test():
    service = getattr(app.state, "telegram", None)
    if service is None or not service.enabled:
        return JSONResponse({"error": "telegram not configured"}, status_code=503)
    service.handle({
        "type": "news_1ms",
        "data": {
            "provider": "1ms",
            "id": f"test-{int(time.time())}",
            "ts": int(time.time() * 1000),
            "title": "FINPULSE Telegram 推送测试",
            "summary": "如果你看到这条消息，说明 1ms + EquationNews 的实时资讯转发已接通。",
            "sentiment": "neutral",
            "importance": 2,
            "symbols": ["BTCUSDT"],
            "source": {"name": "FINPULSE"},
            "url": "http://127.0.0.1:8765/",
        },
    })
    return JSONResponse({"ok": True})


@app.get("/api/live-news")
async def api_live_news(limit: int = 80):
    one = getattr(app.state, "live_news", None)
    eqn = getattr(app.state, "eqn_news", None)
    data = []
    if one is not None:
        data += one.snapshot(200)["data"]
    if eqn is not None:
        data += eqn.snapshot(200)["data"]
    data.sort(key=lambda x: int(x.get("ts") or 0), reverse=True)
    return JSONResponse({
        "sources": {
            "1ms": {
                "connected": bool(one and one.connected),
                "error": one.last_error if one else "not started",
            },
            "eqn": {
                "connected": bool(eqn and eqn.connected),
                "error": eqn.last_error if eqn else "not started",
            },
        },
        "data": data[:max(1, min(int(limit), 200))],
    })


@app.get("/api/alerts")
async def api_alerts(limit: int = 100):
    """全部提醒与最近触发事件。"""
    return JSONResponse(alert_store.events_payload(max(1, min(int(limit), 200))))


@app.post("/api/alerts")
async def api_alert_create(payload: dict):
    try:
        alert = alert_store.create(payload)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True, "alert": alert})


@app.patch("/api/alerts/{alert_id}")
async def api_alert_update(alert_id: str, payload: dict):
    alert = alert_store.update(alert_id, payload)
    if alert is None:
        return JSONResponse({"error": "alert not found or invalid"}, status_code=404)
    return JSONResponse({"ok": True, "alert": alert})


@app.delete("/api/alerts/{alert_id}")
async def api_alert_delete(alert_id: str):
    if not alert_store.remove(alert_id):
        return JSONResponse({"error": "alert not found"}, status_code=404)
    return JSONResponse({"ok": True})


@app.post("/api/alerts/bulk")
async def api_alert_bulk(payload: dict):
    action = str(payload.get("action") or "")
    ids = payload.get("ids")
    if ids is not None and not isinstance(ids, list):
        return JSONResponse({"error": "ids must be a list"}, status_code=400)
    if action not in ("enable", "disable", "delete"):
        return JSONResponse({"error": "invalid action"}, status_code=400)
    try:
        count = alert_store.bulk(action, [str(x) for x in ids] if ids else None)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True, "count": count, **alert_store.events_payload(100)})


@app.get("/api/paper/account")
async def api_paper_account():
    """模拟账户概览：余额、权益、盈亏。"""
    engine = getattr(app.state, "paper", None)
    if engine is None:
        return JSONResponse({"error": "paper trading not ready"}, status_code=503)
    return JSONResponse(engine.account_summary())


@app.get("/api/paper/positions")
async def api_paper_positions():
    """当前持仓列表。"""
    engine = getattr(app.state, "paper", None)
    if engine is None:
        return JSONResponse({"error": "paper trading not ready"}, status_code=503)
    return JSONResponse({"positions": engine.positions()})


@app.get("/api/paper/orders")
async def api_paper_orders(limit: int = 100):
    """订单历史与待成交限价单。"""
    engine = getattr(app.state, "paper", None)
    if engine is None:
        return JSONResponse({"error": "paper trading not ready"}, status_code=503)
    return JSONResponse({"orders": engine.orders(max(1, min(int(limit), 500)))})


@app.post("/api/paper/order")
async def api_paper_order(payload: dict):
    """下单：side=buy|sell, symbol, qty, type=market|limit, price（限价必填）。"""
    engine = getattr(app.state, "paper", None)
    if engine is None:
        return JSONResponse({"error": "paper trading not ready"}, status_code=503)
    side = str(payload.get("side") or "").lower().strip()
    symbol = str(payload.get("symbol") or "").strip()
    qty = payload.get("qty")
    order_type = str(payload.get("type") or "market").lower().strip()
    price = payload.get("price")
    order = engine.place_order(side, symbol, qty, order_type, price)
    return JSONResponse({"ok": order.status != "rejected", "order": order.to_dict()})


@app.post("/api/paper/cancel/{order_id}")
async def api_paper_cancel(order_id: str):
    """撤销待成交限价单。"""
    engine = getattr(app.state, "paper", None)
    if engine is None:
        return JSONResponse({"error": "paper trading not ready"}, status_code=503)
    order = engine.cancel_order(order_id)
    if order is None:
        return JSONResponse({"error": "order not found or already filled"}, status_code=404)
    return JSONResponse({"ok": True, "order": order.to_dict()})


@app.post("/api/paper/close/{symbol}")
async def api_paper_close(symbol: str, payload: dict | None = None):
    """市价平仓：按 symbol 平掉当前持仓；可传 qty 指定部分平仓数量。"""
    engine = getattr(app.state, "paper", None)
    if engine is None:
        return JSONResponse({"error": "paper trading not ready"}, status_code=503)
    qty = payload.get("qty") if payload else None
    order = engine.close_position(symbol, qty)
    if order is None:
        return JSONResponse({"error": "no position to close"}, status_code=404)
    return JSONResponse({"ok": order.status != "rejected", "order": order.to_dict()})


@app.post("/api/paper/leverage")
async def api_paper_leverage(payload: dict):
    """设置账户杠杆，仅影响后续新开仓位。"""
    engine = getattr(app.state, "paper", None)
    if engine is None:
        return JSONResponse({"error": "paper trading not ready"}, status_code=503)
    leverage = payload.get("leverage")
    engine.set_leverage(leverage)
    return JSONResponse({"ok": True, "account": engine.account_summary()})


@app.post("/api/paper/reset")
async def api_paper_reset(payload: dict | None = None):
    """重置模拟账户（清空仓位和订单）。可传 balance 指定初始资金，leverage 指定杠杆。"""
    engine = getattr(app.state, "paper", None)
    if engine is None:
        return JSONResponse({"error": "paper trading not ready"}, status_code=503)
    balance = payload.get("balance") if payload else None
    leverage = payload.get("leverage") if payload else None
    engine.reset(balance, leverage)
    return JSONResponse({"ok": True, "account": engine.account_summary()})


# ---------------------------------------------------------------------------
# 真实币安 USD-M 合约账户只读查询（正式网禁止下单）
# ---------------------------------------------------------------------------

def _okx_client() -> OkxTradingClient:
    cfg = okx_settings()
    return OkxTradingClient(app.state.http, cfg)


def _binance_client() -> BinanceClient:
    client = getattr(app.state, "binance", None)
    if client is None:
        raise RuntimeError("binance client not initialized")
    return client


def _fmt_real_account(raw: dict) -> dict:
    """把币安 /fapi/v2/account 返回格式化成前端可用摘要。"""
    assets = {a.get("asset"): a for a in raw.get("assets", [])}
    usdt = assets.get("USDT") or {}
    return {
        "mode": _binance_client().mode_label,
        "balance": float(usdt.get("availableBalance", 0) or 0),
        "equity": float(usdt.get("marginBalance", 0) or 0),
        "unrealized_pnl": float(usdt.get("unrealizedProfit", 0) or 0),
        "realized_pnl": float(usdt.get("cumRealisedPnl", 0) or 0),
        "total_maint_margin": float(usdt.get("maintMargin", 0) or 0),
        "total_margin_balance": float(usdt.get("marginBalance", 0) or 0),
        "can_trade": raw.get("canTrade", False),
    }


def _fmt_real_positions(rows: list[dict]) -> list[dict]:
    result = []
    for p in rows:
        amt = float(p.get("positionAmt", 0) or 0)
        if abs(amt) < 1e-12:
            continue
        side = "buy" if amt > 0 else "sell"
        result.append({
            "symbol": p.get("symbol", ""),
            "qty": amt,
            "side": side,
            "avg_price": float(p.get("entryPrice", 0) or 0),
            "mark_price": float(p.get("markPrice", 0) or 0),
            "liquidation_price": float(p.get("liquidationPrice", 0) or 0) or None,
            "leverage": float(p.get("leverage", 1) or 1),
            "unrealized_pnl": float(p.get("unRealizedProfit", 0) or 0),
            "notional": abs(amt) * float(p.get("markPrice", 0) or 0),
        })
    return result


def _fmt_real_order(o: dict) -> dict:
    return {
        "id": str(o.get("orderId", "")),
        "symbol": o.get("symbol", ""),
        "side": o.get("side", "").lower(),
        "order_type": o.get("type", "").lower(),
        "qty": float(o.get("origQty", 0) or 0),
        "filled_qty": float(o.get("executedQty", 0) or 0),
        "price": float(o.get("price", 0) or 0) or None,
        "avg_price": float(o.get("avgPrice", 0) or 0) or None,
        "status": o.get("status", "").lower(),
        "created_at": int(o.get("time", 0) or 0),
        "reduce_only": bool(o.get("reduceOnly", False)),
    }


@app.get("/api/real/status")
async def api_real_status():
    """真实币安 API 连接状态与当前模式。"""
    client = _binance_client()
    return JSONResponse({
        "ready": client.ready,
        "mode": client.mode_label,
        "testnet": client.testnet,
        "real_trading": client.real_trading,
        "base_url": client.base_url,
    })


@app.get("/api/real/account")
async def api_real_account():
    """真实账户信息（只读）。"""
    client = _binance_client()
    if not client.ready:
        return JSONResponse({"error": "Binance API key/secret 未配置"}, status_code=503)
    try:
        raw = await client.account()
        return JSONResponse({"account": _fmt_real_account(raw)})
    except BinanceAPIError as e:
        log.warning("币安账户查询失败: %s", e)
        return JSONResponse({"error": str(e), "code": e.code}, status_code=502)


@app.get("/api/real/positions")
async def api_real_positions():
    """真实持仓。"""
    client = _binance_client()
    if not client.ready:
        return JSONResponse({"error": "Binance API key/secret 未配置"}, status_code=503)
    try:
        rows = await client.positions()
        return JSONResponse({"positions": _fmt_real_positions(rows)})
    except BinanceAPIError as e:
        log.warning("币安持仓查询失败: %s", e)
        return JSONResponse({"error": str(e), "code": e.code}, status_code=502)


def _trading_origin_allowed(headers) -> bool:
    origin = headers.get("origin", "")
    try:
        return (_host_allowed(headers.get("host", ""))
                and (not origin or (urlsplit(origin).scheme in ("http", "https")
                                    and _origin_allowed(origin))))
    except ValueError:
        return False


def _trading_guard(request: Request) -> None:
    if not _trading_origin_allowed(request.headers):
        raise HTTPException(status_code=403, detail="untrusted trading API origin")
    client = request.client
    if client is not None and client.host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(status_code=403, detail="trading API is local-only")
    token = env("TRADING_API_TOKEN", "")
    if token and request.headers.get("x-trading-token", "") != token:
        raise HTTPException(status_code=401, detail="invalid trading token")


def _trading_service():
    service = getattr(app.state, "trading_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="trading v1 disabled")
    return service


@app.websocket("/ws/trading")
async def websocket_trading(websocket: WebSocket):
    service = getattr(app.state, "trading_service", None)
    client = websocket.client
    if (service is None or not _trading_origin_allowed(websocket.headers)
            or client is None or client.host not in ("127.0.0.1", "::1", "localhost")):
        await websocket.close(code=1008)
        return
    token = env("TRADING_API_TOKEN", "")
    if token and websocket.query_params.get("token", "") != token:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    queue: asyncio.Queue = asyncio.Queue(maxsize=500)

    def on_event(event) -> None:
        try:
            queue.put_nowait({"type": event.type, "payload": event.payload, "ts": event.ts})
        except asyncio.QueueFull:
            pass

    service.bus.subscribe(on_event)
    try:
        await websocket.send_json({
            "type": "snapshot",
            "ts": int(time.time() * 1000),
            "status": service.status(),
        })
        while True:
            try:
                message = await asyncio.wait_for(queue.get(), timeout=20)
            except asyncio.TimeoutError:
                message = {"type": "heartbeat", "ts": int(time.time() * 1000)}
            await websocket.send_json(message)
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001
        log.debug("trading ws closed: %s", exc)
    finally:
        service.bus.unsubscribe(on_event)


@app.get("/api/trading/v1/audit")
async def api_trading_v1_audit(request: Request, limit: int = 200,
                               action: str = ""):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse({"audit": service.audit_log(max(1, min(limit, 1000)),
                                                    action)})


@app.get("/api/trading/v1/risk-events")
async def api_trading_v1_risk_events(request: Request, account_id: str = "",
                                     limit: int = 200):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse({"events": service.risk_events(account_id or None,
                                                       max(1, min(limit, 1000)))})


@app.get("/api/trading/v1/status")
async def api_trading_v1_status(request: Request):
    _trading_guard(request)
    service = getattr(app.state, "trading_service", None)
    if service is None:
        return JSONResponse({"quality": "unsupported", "enabled": False})
    return JSONResponse(service.status())


@app.get("/api/trading/v1/consistency/{account_id}")
async def api_trading_v1_consistency(account_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse(await service.consistency(account_id))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.get("/api/trading/v1/live-readiness")
async def api_trading_v1_live_readiness(request: Request):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse(await service.live_readiness())


@app.post("/api/trading/v1/credentials/{account_id}/test")
async def api_trading_v1_test_credentials(account_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse(await service.test_credentials(account_id))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.get("/api/trading/v1/risk/portfolio/{account_id}")
async def api_trading_v1_portfolio_risk(account_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse(await service.portfolio_risk(account_id))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.get("/api/trading/v1/risk/emergency-stop")
async def api_trading_v1_emergency_stop_get(request: Request):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse({"emergency_stop": service.limits.emergency_stop})


@app.post("/api/trading/v1/risk/emergency-stop")
async def api_trading_v1_emergency_stop(payload: dict, request: Request):
    _trading_guard(request)
    service = _trading_service()
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        return JSONResponse({"error": "enabled must be boolean"}, status_code=400)
    return JSONResponse(service.set_emergency_stop(enabled))


@app.get("/api/trading/v1/market/{account_id}/depth")
async def api_trading_v1_depth(account_id: str, symbol: str, request: Request,
                               limit: int = 15):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse(await service.market_depth(account_id, symbol,
                                                   max(1, min(limit, 50))))


@app.get("/api/trading/v1/portfolio")
async def api_trading_v1_portfolio(request: Request):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse(await service.portfolio())


@app.get("/api/trading/v1/accounts")
async def api_trading_v1_accounts(request: Request):
    _trading_guard(request)
    service = _trading_service()
    order = {"binance-demo": 0, "paper": 1, "okx-demo": 2,
             "binance-testnet": 3, "binance-readonly": 3}
    states = sorted(service.account_states.values(),
                    key=lambda s: (order.get(s.account_id, 9), s.account_id))
    return JSONResponse({"accounts": [s.to_dict() for s in states]})


@app.get("/api/trading/v1/account/{account_id}")
async def api_trading_v1_account(account_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse(await service.account(account_id))
    except Exception as exc:  # noqa: BLE001
        return _trading_error(exc, account_id=account_id)


@app.get("/api/trading/v1/positions/{account_id}")
async def api_trading_v1_positions(account_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse({"positions": await service.positions(account_id)})
    except Exception as exc:  # noqa: BLE001
        return _trading_error(exc, account_id=account_id)


@app.get("/api/trading/v1/credentials/status")
async def api_trading_v1_credentials_status(request: Request):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse(service.credentials_status())


@app.post("/api/trading/v1/credentials/{account_id}")
async def api_trading_v1_set_credentials(account_id: str, payload: dict,
                                         request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        await service.set_credentials(account_id, payload)
        state = service.account_state(account_id)
        return JSONResponse({"quality": "ok", "account_id": account_id,
                             "status": state.status if state else None,
                             "note": "account recovery scheduled"})
    except TradingServiceError as exc:
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=503)
    except Exception as exc:  # noqa: BLE001 - credential backend errors
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=503)


@app.delete("/api/trading/v1/credentials/{account_id}")
async def api_trading_v1_delete_credentials(account_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        await service.delete_credentials(account_id)
        return JSONResponse({"quality": "ok", "account_id": account_id})
    except TradingServiceError as exc:
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=503)
    except Exception as exc:  # noqa: BLE001 - credential backend errors
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=503)


@app.post("/api/trading/v1/accounts/{account_id}/reconnect")
async def api_trading_v1_reconnect_account(account_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        state = await service.reconnect_account(account_id, wait=False)
        return JSONResponse({"quality": "ok", "account_id": account_id,
                             "account": state.to_dict() if state else None})
    except TradingServiceError as exc:
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=404)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.post("/api/trading/v1/accounts/{account_id}/disable")
async def api_trading_v1_disable_account(account_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    state = await service.disable_account(account_id)
    return JSONResponse({"quality": "ok",
                         "account": state.to_dict() if state else None})


@app.post("/api/trading/v1/accounts/{account_id}/enable")
async def api_trading_v1_enable_account(account_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    state = await service.enable_account(account_id)
    return JSONResponse({"quality": "ok",
                         "account": state.to_dict() if state else None})


@app.delete("/api/trading/v1/accounts/{account_id}")
async def api_trading_v1_delete_account(account_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    await service.delete_account(account_id)
    return JSONResponse({"quality": "ok", "account_id": account_id,
                         "deleted": True})


@app.get("/api/trading/v1/fill-notes")
async def api_trading_v1_fill_notes(request: Request, limit: int = 500):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse({"notes": service.repo.list_fill_notes(max(1, min(limit, 500)))})


@app.get("/api/trading/v1/fill-notes/{exchange_fill_id}")
async def api_trading_v1_fill_note(exchange_fill_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse({"note": service.fill_note(exchange_fill_id)})


@app.post("/api/trading/v1/fill-notes/{exchange_fill_id}")
async def api_trading_v1_save_fill_note(exchange_fill_id: str, payload: dict,
                                        request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse({"quality": "ok",
                             "note": service.save_fill_note(exchange_fill_id, payload)})
    except TradingServiceError as exc:
        return JSONResponse({"quality": "rejected", "error": str(exc)}, status_code=400)


@app.get("/api/trading/v1/notes")
async def api_trading_v1_notes(request: Request, limit: int = 100):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse({"notes": service.notes(max(1, min(limit, 500)))})


@app.get("/api/trading/v1/notes/{local_id}")
async def api_trading_v1_note(local_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse({"note": service.note(local_id)})


@app.post("/api/trading/v1/notes/{local_id}")
async def api_trading_v1_save_note(local_id: str, payload: dict, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse({"quality": "ok", "note": service.save_note(local_id, payload)})
    except TradingServiceError as exc:
        return JSONResponse({"quality": "rejected", "error": str(exc)}, status_code=400)


@app.get("/api/trading/v1/conditional")
async def api_trading_v1_conditionals(request: Request, account_id: str = ""):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse({"orders": service.conditionals(account_id or None)})


@app.post("/api/trading/v1/conditional/cancel-all/{account_id}")
async def api_trading_v1_cancel_all_conditionals(account_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse(await service.cancel_all_conditionals(account_id))


@app.post("/api/trading/v1/conditional")
async def api_trading_v1_create_conditional(payload: dict, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        row = await service.create_conditional(payload)
        return JSONResponse({"quality": "unknown" if row["status"] == "UNKNOWN" else "ok",
                             "conditional": row})
    except TradingServiceError as exc:
        return JSONResponse({"quality": "rejected", "error": str(exc)}, status_code=400)


@app.delete("/api/trading/v1/conditional/{cid}")
async def api_trading_v1_cancel_conditional(cid: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse({"quality": "ok",
                             "conditional": await service.cancel_conditional(cid)})
    except TradingServiceError as exc:
        return JSONResponse({"quality": "rejected", "error": str(exc)}, status_code=400)


@app.get("/api/trading/v1/tags/performance")
async def api_trading_v1_tag_performance(request: Request, account_id: str = ""):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse(service.tag_performance(account_id or None))


@app.get("/api/trading/v1/stats/{account_id}")
async def api_trading_v1_stats(account_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        try:
            await service.fills(account_id, limit=200)
        except Exception:  # noqa: BLE001 - local stats remain available
            pass
        return JSONResponse(service.stats(account_id))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.get("/api/trading/v1/capabilities")
async def api_trading_v1_capabilities(request: Request):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse({"capabilities": service.capabilities()})


@app.post("/api/trading/v1/orders/{account_id}/{local_id}/modify")
async def api_trading_v1_modify(account_id: str, local_id: str, payload: dict,
                                request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse(await service.modify_order(account_id, local_id, payload))
    except TradingServiceError as exc:
        return JSONResponse({"quality": "rejected", "error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.post("/api/trading/v1/cancel-all/{account_id}")
async def api_trading_v1_cancel_all(account_id: str, request: Request,
                                    symbol: str = ""):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse(await service.cancel_all(account_id, symbol or None))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.get("/api/trading/v1/orders/{account_id}")
async def api_trading_v1_orders(account_id: str, request: Request, limit: int = 100,
                                symbol: str = "", since: int = 0, until: int = 0):
    _trading_guard(request)
    service = _trading_service()
    return JSONResponse({"orders": await service.orders(
        account_id, limit=max(1, min(limit, 500)),
        symbol=symbol or None, since=since or None, until=until or None)})


@app.get("/api/trading/v1/fills/{account_id}")
async def api_trading_v1_fills(account_id: str, request: Request, limit: int = 100,
                               symbol: str = "", since: int = 0, until: int = 0):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse({"quality": "ok",
                             "fills": await service.fills(
                                 account_id, max(1, min(limit, 500)),
                                 symbol=symbol or None, since=since or None,
                                 until=until or None)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.get("/api/trading/v1/export/{account_id}")
async def api_trading_v1_export(account_id: str, request: Request,
                                kind: str = "orders", format: str = "csv",
                                symbol: str = "", since: int = 0, until: int = 0):
    _trading_guard(request)
    service = _trading_service()
    try:
        content, media, filename = service.export(
            account_id, kind=kind, fmt=format, symbol=symbol or None,
            since=since or None, until=until or None)
    except TradingServiceError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return Response(content=content, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/api/trading/v1/chart")
async def api_trading_v1_chart(symbol: str, request: Request,
                                account_id: str | None = None):
    _trading_guard(request)
    service = _trading_service()
    # account_id 可选：前端传当前账户，避免把别的账户挂单画到同一张图上。
    return JSONResponse(service.chart_snapshot(symbol, account_id=account_id))


@app.post("/api/trading/v1/reconcile")
async def api_trading_v1_reconcile_all(request: Request, account_id: str = ""):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse({"quality": "ok",
                             "result": await service.reconcile_accounts(account_id or None)})
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.post("/api/trading/v1/risk-preview")
async def api_trading_v1_risk_preview(payload: dict, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse(await service.preview(payload))
    except TradingServiceError as exc:
        return JSONResponse({"quality": "rejected", "error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.post("/api/trading/v1/close")
async def api_trading_v1_close(payload: dict, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse(await service.close_position(payload))
    except TradingServiceError as exc:
        return JSONResponse({"quality": "rejected", "error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.post("/api/trading/v1/order")
async def api_trading_v1_order(payload: dict, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        result = await service.submit(payload)
    except TradingServiceError as exc:
        return JSONResponse({"quality": "rejected", "error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        log.exception("trading v1 submit failed")
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)
    status_code = 202 if result["quality"] == "unknown" else 200
    return JSONResponse(result, status_code=status_code)


@app.post("/api/trading/v1/orders/{account_id}/{local_id}/cancel")
async def api_trading_v1_cancel(account_id: str, local_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse(await service.cancel(account_id, local_id))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.post("/api/trading/v1/orders/{account_id}/{local_id}/reconcile")
async def api_trading_v1_reconcile(account_id: str, local_id: str, request: Request):
    _trading_guard(request)
    service = _trading_service()
    try:
        return JSONResponse(await service.reconcile(account_id, local_id))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": str(exc)}, status_code=502)


@app.get("/api/okx/status")
async def api_okx_status():
    cfg = okx_settings()
    return JSONResponse({
        "enabled": cfg.enabled,
        "configured": cfg.configured,
        "environment": cfg.environment,
        "demo": cfg.demo,
        "max_notional_usdt": cfg.max_notional_usdt,
        "default_spot": cfg.spot_inst,
        "default_swap": cfg.swap_inst,
        "limit_only": True,
    })


@app.get("/api/okx/instruments")
async def api_okx_instruments(inst_type: str = "SWAP"):
    cfg = okx_settings()
    if not cfg.enabled:
        return JSONResponse({"error": "OKX trading 未启用"}, status_code=503)
    if inst_type.upper() not in ("SPOT", "SWAP"):
        return JSONResponse({"error": "inst_type 必须是 SPOT 或 SWAP"}, status_code=400)
    try:
        rows = await _okx_client().instruments(inst_type.upper())
        return JSONResponse({"instruments": rows})
    except OkxTradingError as exc:
        return JSONResponse({"error": str(exc), "code": exc.code}, status_code=exc.status)


@app.get("/api/okx/account")
async def api_okx_account():
    cfg = okx_settings()
    if not cfg.enabled:
        return JSONResponse({"error": "OKX trading 未启用"}, status_code=503)
    if not cfg.configured:
        return JSONResponse({"error": "OKX API Key/Secret/Passphrase 未配置"}, status_code=503)
    try:
        client = _okx_client()
        balance = await client.balance()
        positions = await client.positions()
        summary = account_summary(balance, positions)
        return JSONResponse({"quality": "ok", "demo": cfg.demo,
                             "environment": cfg.environment, **summary})
    except OkxTradingError as exc:
        return JSONResponse({"error": str(exc), "code": exc.code}, status_code=exc.status)


@app.get("/api/okx/orders")
async def api_okx_orders():
    cfg = okx_settings()
    if not cfg.enabled:
        return JSONResponse({"error": "OKX trading 未启用"}, status_code=503)
    if not cfg.configured:
        return JSONResponse({"error": "OKX API Key/Secret/Passphrase 未配置"}, status_code=503)
    try:
        rows = await _okx_client().pending_orders()
        algo = []
        try:
            algo_rows = await _okx_client().algo_orders()
            algo = [{
                "algoId": r.get("algoId"), "instId": r.get("instId"),
                "side": r.get("side"), "sz": r.get("sz"),
                "slTriggerPx": r.get("slTriggerPx"),
                "slOrdPx": r.get("slOrdPx"), "state": r.get("state"),
                "posSide": r.get("posSide"),
            } for r in algo_rows]
        except OkxTradingError:
            algo = []
        history = []
        try:
            history_rows = await _okx_client().order_history(limit=50)
            history = [{
                "ordId": r.get("ordId"), "instId": r.get("instId"),
                "side": r.get("side"), "px": r.get("px"), "sz": r.get("sz"),
                "accFillSz": r.get("accFillSz"), "avgPx": r.get("avgPx"),
                "state": r.get("state"), "ordType": r.get("ordType"),
                "cTime": r.get("cTime"), "uTime": r.get("uTime"),
                "fee": r.get("fee"), "feeCcy": r.get("feeCcy"),
            } for r in history_rows]
        except OkxTradingError:
            history = []
        return JSONResponse({"orders": [{
            "ordId": r.get("ordId"), "instId": r.get("instId"),
            "side": r.get("side"), "px": r.get("px"), "sz": r.get("sz"),
            "accFillSz": r.get("accFillSz"), "state": r.get("state"),
            "ordType": r.get("ordType"), "cTime": r.get("cTime"),
        } for r in rows], "algo_orders": algo, "history": history})
    except OkxTradingError as exc:
        return JSONResponse({"error": str(exc), "code": exc.code}, status_code=exc.status)


@app.post("/api/okx/close")
async def api_okx_close(payload: dict):
    cfg = okx_settings()
    if not cfg.enabled:
        return JSONResponse({"error": "OKX trading 未启用"}, status_code=503)
    if not cfg.configured:
        return JSONResponse({"error": "OKX API Key/Secret/Passphrase 未配置"}, status_code=503)
    inst_id = str(payload.get("instId") or "").upper()
    if not inst_id:
        return JSONResponse({"error": "instId 必填"}, status_code=400)
    try:
        rows = await _okx_client().close_position(
            inst_id, pos_side=payload.get("posSide") or None)
        return JSONResponse({"ok": True, "result": rows})
    except OkxTradingError as exc:
        return JSONResponse({"error": str(exc), "code": exc.code}, status_code=exc.status)


@app.post("/api/okx/cancel-algo")
async def api_okx_cancel_algo(payload: dict):
    cfg = okx_settings()
    if not cfg.enabled:
        return JSONResponse({"error": "OKX trading 未启用"}, status_code=503)
    if not cfg.configured:
        return JSONResponse({"error": "OKX API Key/Secret/Passphrase 未配置"}, status_code=503)
    inst_id = str(payload.get("instId") or "").upper()
    algo_id = str(payload.get("algoId") or "")
    if not inst_id or not algo_id:
        return JSONResponse({"error": "instId 和 algoId 必填"}, status_code=400)
    try:
        rows = await _okx_client().cancel_algo(inst_id, algo_id)
        return JSONResponse({"ok": True, "result": rows})
    except OkxTradingError as exc:
        return JSONResponse({"error": str(exc), "code": exc.code}, status_code=exc.status)


@app.get("/api/okx/quick-plan")
async def api_okx_quick_plan(inst_id: str = "", side: str = "buy",
                             leverage: int = 30, size_pct: float = 100.0,
                             sl_pct: float = -10.0):
    cfg = okx_settings()
    if not cfg.enabled:
        return JSONResponse({"error": "OKX trading 未启用"}, status_code=503)
    if not cfg.configured:
        return JSONResponse({"error": "OKX API Key/Secret/Passphrase 未配置"}, status_code=503)
    target = (inst_id or cfg.swap_inst).upper()
    try:
        plan = await build_quick_plan(_okx_client(), inst_id=target, side=side,
                                      leverage=leverage, size_pct=size_pct,
                                      sl_pct=sl_pct)
        return JSONResponse(plan)
    except OkxTradingError as exc:
        return JSONResponse({"error": str(exc), "code": exc.code}, status_code=exc.status)


@app.post("/api/okx/quick-order")
async def api_okx_quick_order(payload: dict):
    cfg = okx_settings()
    if not cfg.enabled:
        return JSONResponse({"error": "OKX trading 未启用"}, status_code=503)
    if not cfg.configured:
        return JSONResponse({"error": "OKX API Key/Secret/Passphrase 未配置"}, status_code=503)
    if payload.get("confirm") is not True:
        return JSONResponse({"error": "必须显式 confirm=true 才能提交"}, status_code=400)
    target = str(payload.get("instId") or cfg.swap_inst).upper()
    try:
        plan = await build_quick_plan(
            _okx_client(), inst_id=target, side=str(payload.get("side") or "buy"),
            leverage=int(payload.get("leverage") or 30),
            size_pct=float(payload.get("size_pct") or 100),
            sl_pct=float(payload.get("sl_pct") or -10),
        )
        result = await execute_quick_plan(_okx_client(), plan)
        return JSONResponse({"ok": True, "demo": cfg.demo, "plan": plan, "order": result})
    except OkxTradingError as exc:
        return JSONResponse({"error": str(exc), "code": exc.code}, status_code=exc.status)


@app.post("/api/okx/order")
async def api_okx_order(payload: dict):
    cfg = okx_settings()
    if not cfg.enabled:
        return JSONResponse({"error": "OKX trading 未启用"}, status_code=503)
    if not cfg.configured:
        return JSONResponse({"error": "OKX API Key/Secret/Passphrase 未配置"}, status_code=503)
    inst_id = str(payload.get("instId") or cfg.swap_inst).upper()
    side = str(payload.get("side") or "").lower()
    try:
        size = float(payload.get("sz"))
        price = float(payload.get("px"))
    except (TypeError, ValueError):
        return JSONResponse({"error": "sz/px 必须是数字"}, status_code=400)
    try:
        result = await _okx_client().place_limit_order(
            inst_id=inst_id, side=side, size=size, price=price,
            td_mode="cash" if inst_id.count("-") == 1 else "cross",
        )
        return JSONResponse({"ok": True, "demo": cfg.demo, "order": result})
    except OkxTradingError as exc:
        return JSONResponse({"error": str(exc), "code": exc.code}, status_code=exc.status)


@app.post("/api/okx/cancel")
async def api_okx_cancel(payload: dict):
    cfg = okx_settings()
    if not cfg.enabled:
        return JSONResponse({"error": "OKX trading 未启用"}, status_code=503)
    if not cfg.configured:
        return JSONResponse({"error": "OKX API Key/Secret/Passphrase 未配置"}, status_code=503)
    inst_id = str(payload.get("instId") or "").upper()
    ord_id = str(payload.get("ordId") or "")
    if not inst_id or not ord_id:
        return JSONResponse({"error": "instId 和 ordId 必填"}, status_code=400)
    try:
        result = await _okx_client().cancel_order(inst_id=inst_id, ord_id=ord_id)
        return JSONResponse({"ok": True, "order": result})
    except OkxTradingError as exc:
        return JSONResponse({"error": str(exc), "code": exc.code}, status_code=exc.status)


@app.get("/api/real/orders")
async def api_real_orders(symbol: str | None = None):
    """真实未成交订单。"""
    client = _binance_client()
    if not client.ready:
        return JSONResponse({"error": "Binance API key/secret 未配置"}, status_code=503)
    try:
        rows = await client.open_orders(symbol)
        return JSONResponse({"orders": [_fmt_real_order(o) for o in rows]})
    except BinanceAPIError as e:
        log.warning("币安订单查询失败: %s", e)
        return JSONResponse({"error": str(e), "code": e.code}, status_code=502)


@app.post("/api/real/order")
async def api_real_order(payload: dict):
    """真实下单：side=buy|sell, symbol, qty, type=market|limit, price（限价必填）。"""
    client = _binance_client()
    if not client.ready:
        return JSONResponse({"error": "Binance API key/secret 未配置"}, status_code=503)
    side = str(payload.get("side") or "").upper().strip()
    symbol = str(payload.get("symbol") or "").strip()
    qty = payload.get("qty")
    order_type = str(payload.get("type") or "market").upper().strip()
    price = payload.get("price")
    if side not in ("BUY", "SELL"):
        return JSONResponse({"error": "side 必须是 buy 或 sell"}, status_code=400)
    if not symbol:
        return JSONResponse({"error": "symbol 必填"}, status_code=400)
    try:
        qty_value = float(qty)
    except (TypeError, ValueError):
        return JSONResponse({"error": "qty 必须是数字"}, status_code=400)
    if qty_value <= 0:
        return JSONResponse({"error": "qty 必须大于 0"}, status_code=400)
    if order_type not in ("MARKET", "LIMIT"):
        return JSONResponse({"error": "type 必须是 market 或 limit"}, status_code=400)
    price_value = None
    if order_type == "LIMIT":
        try:
            price_value = float(price)
        except (TypeError, ValueError):
            return JSONResponse({"error": "限价单必须提供数字 price"}, status_code=400)
    try:
        order = await client.place_order(
            symbol=symbol,
            side=side,
            qty=qty_value,
            order_type=order_type,
            price=price_value,
        )
        return JSONResponse({"ok": True, "order": _fmt_real_order(order)})
    except BinanceRealTradingDisabledError as e:
        return JSONResponse({"error": str(e), "need_enable": True}, status_code=403)
    except BinanceAPIError as e:
        log.warning("币安下单失败: %s", e)
        return JSONResponse({"error": str(e), "code": e.code}, status_code=502)
    except Exception as e:  # noqa: BLE001
        log.warning("币安下单异常: %s", e)
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/api/real/cancel")
async def api_real_cancel(payload: dict):
    """撤单：symbol, order_id。"""
    client = _binance_client()
    if not client.ready:
        return JSONResponse({"error": "Binance API key/secret 未配置"}, status_code=503)
    symbol = str(payload.get("symbol") or "").strip()
    order_id = payload.get("order_id")
    if not symbol or order_id is None:
        return JSONResponse({"error": "symbol 和 order_id 必填"}, status_code=400)
    try:
        order = await client.cancel_order(symbol, order_id)
        return JSONResponse({"ok": True, "order": _fmt_real_order(order)})
    except BinanceRealTradingDisabledError as e:
        return JSONResponse({"error": str(e), "need_enable": True}, status_code=403)
    except BinanceAPIError as e:
        log.warning("币安撤单失败: %s", e)
        return JSONResponse({"error": str(e), "code": e.code}, status_code=502)


@app.post("/api/real/close/{symbol}")
async def api_real_close(symbol: str):
    """市价平仓指定标的。"""
    client = _binance_client()
    if not client.ready:
        return JSONResponse({"error": "Binance API key/secret 未配置"}, status_code=503)
    try:
        order = await client.close_position(symbol)
        return JSONResponse({"ok": True, "order": _fmt_real_order(order)})
    except BinanceRealTradingDisabledError as e:
        return JSONResponse({"error": str(e), "need_enable": True}, status_code=403)
    except BinanceAPIError as e:
        log.warning("币安平仓失败: %s", e)
        return JSONResponse({"error": str(e), "code": e.code}, status_code=502)


def _history_symbol(symbol: str) -> str | None:
    # 复用历史资讯服务的统一代码归一（A/HK 数字代码不在美股别名表中）。
    from .news.history import history_symbol
    return history_symbol(symbol)


@app.get("/api/news/history")
async def api_news_history(symbol: str, days: int = 30, limit: int = 100,
                           offset: int = 0, lang: str = "all",
                           q: str | None = None, direct: bool = False,
                           hide_similar: bool = False, name: str | None = None,
                           market: str | None = None):
    """个股历史资讯：本地优先返回，后台按 Google News 动态窗口回补。"""
    service = getattr(app.state, "news_history", None)
    store = getattr(app.state, "news_history_store", None)
    if service is None or store is None:
        return JSONResponse({"error": "history news unavailable", "items": []}, status_code=503)
    ticker = _history_symbol(symbol)
    if not ticker:
        return JSONResponse({"error": f"symbol not supported: {symbol}", "items": []}, status_code=400)
    try:
        result = await asyncio.to_thread(
            store.query, ticker, days, limit, offset,
            lang if lang in ("en", "zh") else "all", q or "", bool(direct), bool(hide_similar),
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("历史资讯查询失败 %s: %s", ticker, type(exc).__name__)
        return JSONResponse({"error": "query failed", "items": []}, status_code=500)
    started = service.ensure(ticker, display_name=(name or "").strip()[:80],
                             market=(market or "").strip()[:10])
    result["refreshing"] = bool(started and service.is_refreshing(ticker))
    result["status"] = "refreshing" if result["refreshing"] else (
        "error" if result.get("last_error") else "ready")
    return JSONResponse(result)


@app.post("/api/news/history/refresh")
async def api_news_history_refresh(payload: dict):
    service = getattr(app.state, "news_history", None)
    if service is None:
        return JSONResponse({"error": "history news unavailable"}, status_code=503)
    ticker = _history_symbol(str(payload.get("symbol") or ""))
    if not ticker:
        return JSONResponse({"error": "symbol not supported"}, status_code=400)
    service.ensure(ticker, force=True, display_name=str(payload.get("name") or "")[:80],
                   market=str(payload.get("market") or "")[:10])
    return JSONResponse({"ok": True, "symbol": ticker, "refreshing": service.is_refreshing(ticker)})


@app.get("/api/news/history/status")
async def api_news_history_status(symbol: str):
    service = getattr(app.state, "news_history", None)
    store = getattr(app.state, "news_history_store", None)
    if service is None or store is None:
        return JSONResponse({"error": "history news unavailable"}, status_code=503)
    ticker = _history_symbol(symbol)
    if not ticker:
        return JSONResponse({"error": "symbol not supported"}, status_code=400)
    meta = await asyncio.to_thread(store.meta, ticker)
    meta["refreshing"] = service.is_refreshing(ticker)
    return JSONResponse(meta)


@app.get("/api/news")
async def api_news(symbol: str, days: int = 200, limit: int = 200,
                   offset: int = 0, q: str | None = None):
    """某只美股近 N 天资讯（来自本地 SQLite，只读）。"""
    store = getattr(app.state, "news_store", None)
    if store is None or not getattr(app.state, "news_ready", False):
        return JSONResponse({"error": "news service unavailable", "items": []}, status_code=503)
    ticker = normalize_symbol(symbol)
    if not ticker:
        return JSONResponse(
            {"error": f"symbol not supported: {symbol}", "items": []}, status_code=400
        )
    try:
        result = await asyncio.to_thread(store.query, ticker, days, limit, offset, q)
    except Exception as e:  # noqa: BLE001
        log.warning("资讯查询失败 %s: %s", symbol, e)
        return JSONResponse({"error": "query failed", "items": []}, status_code=500)
    return JSONResponse(result)


@app.get("/api/news/latest")
async def api_news_latest(limit: int = 50):
    """全局最新资讯（本地 RSS/SQLite），作为 1ms/EQN 推送不可用时的兜底。"""
    store = getattr(app.state, "news_store", None)
    if store is None or not getattr(app.state, "news_ready", False):
        return JSONResponse({"items": []})
    try:
        rows = await asyncio.to_thread(store.recent, limit)
    except Exception as exc:  # noqa: BLE001
        log.warning("最新资讯查询失败: %s", exc)
        return JSONResponse({"items": []})
    items = []
    for row in rows:
        published = int(row.get("published_at") or 0)
        items.append({
            "id": f"rss:{row.get('id')}",
            "provider": "rss",
            "title": row.get("title") or "",
            "summary": row.get("summary") or "",
            "url": row.get("url") or "",
            "ts": published * 1000,
            "time": datetime.fromtimestamp(published, tz=timezone.utc).isoformat() if published else "",
            "sentiment": "neutral",
            "importance": None,
            "symbols": [],
            "source": {"name": row.get("source") or "RSS"},
        })
    return JSONResponse({"items": items})


@app.get("/api/news/status")
async def api_news_status():
    collector = getattr(app.state, "news_collector", None)
    store = getattr(app.state, "news_store", None)
    if collector is None or store is None or not getattr(app.state, "news_ready", False):
        return JSONResponse({"error": "news service unavailable"}, status_code=503)
    return JSONResponse(collector.status())


def _health_status(sources: list[dict]) -> str:
    """健康状态只统计当前应工作的源；stopped 是 OKX 备用源正常待命。"""
    active = [s for s in sources if str(s.get("detail") or "") != "stopped"]
    return "ok" if active and all(bool(s.get("connected")) for s in active) else "degraded"


def _health_payload() -> dict:
    store: SnapshotStore = app.state.store
    snap = store.snapshot()
    all_srcs = list(snap["sources"].values())
    srcs = [s for s in all_srcs if str(s.get("detail") or "") != "stopped"]
    healthy = _health_status(all_srcs) == "ok"
    failover = getattr(app.state, "failover", None)
    cache = getattr(app.state, "kline_cache", None)
    started = getattr(app.state, "started_at", 0.0)
    scheduler = getattr(app.state, "market_data_v2_scheduler", None)
    realtime = getattr(app.state, "market_data_v2_realtime", None)
    history_guard = getattr(app.state, "market_data_v2_history_guard", None)
    quote_router = getattr(app.state, "quote_router", None)
    market_data = {
        "engine": engine_mode(),
        "quotes": env("MARKET_DATA_V2_QUOTES", _default_v2_quotes_mode()).lower(),
        "realtime": env(
            "MARKET_DATA_V2_REALTIME",
            "primary" if env("MARKET_DATA_V2_QUOTES", _default_v2_quotes_mode()).lower() == "v2" else "off",
        ).strip().lower(),
        "scheduler": scheduler.snapshot() if scheduler is not None else None,
        "realtime_status": realtime.snapshot() if realtime is not None else None,
        "history_guard": history_guard.snapshot() if history_guard is not None else None,
        # 请求闸门：状态机 + 探测进度 + 放量比例 + 最近切换
        "gate": (getattr(app.state, "request_gate", None).snapshot(
            failover=bool(getattr(app.state, "quote_router", None)
                          and app.state.quote_router.tier > 0))
                 if getattr(app.state, "request_gate", None) is not None else None),
        # 分域封禁/限频状态（429/418/403/451 + 首次/最近时间）
        "bans": (getattr(app.state, "ban_registry", None).snapshot()
                 if getattr(app.state, "ban_registry", None) is not None else None),
        # 行情路由状态：state/tier/chain/reason/switches
        "quote_router": (quote_router.state_dict() if quote_router is not None else None),
        # 兼容旧字段（前端/脚本可能还在读）
        "quote_failover": (quote_router.state_dict() if quote_router is not None else None),
    }
    # 跨模块问题汇总：单个模块自己「看起来正常」，但整体可能已经不该交易/不该相信。
    # 这里只做聚合展示，不改变 status 语义（systemd/探活仍依赖它）。
    problems: list[str] = []
    # 源新鲜度：connected 不等于"有数据"，十分钟没消息也算问题。
    problems.extend(source_problems(all_srcs, now_ms=int(time.time() * 1000)))
    trading_service = getattr(app.state, "trading_service", None)
    trading_view = None
    if trading_service is not None:
        storage = getattr(trading_service, "storage", {}) or {}
        if storage.get("degraded"):
            problems.append(f"交易库降级：{storage.get('reason') or storage.get('db_path')}")
        silent = [aid for aid, stream in trading_service.streams.items()
                  if stream.status.get("last_message_ms")
                  and time.time() * 1000 - stream.status["last_message_ms"] > 300_000]
        # 注意：流静默只是「观察值」，不是故障。OKX 在仓位无变化时本来就不推消息，
        # 真正的判定在 `TradingService._stream_silent()`（静默且对账也停摆）。
        # 这里若把它写进 problems，安静行情下会一直误报，属于报警疲劳。
        for account_id, state in trading_service.account_states.items():
            if state.status in ("DEGRADED", "CREDENTIAL_ERROR", "KEYRING_LOCKED"):
                problems.append(f"账户 {account_id} 状态 {state.status}")
        reconcile = (trading_service.reconciler.last_report
                     if trading_service.reconciler is not None else {})
        if reconcile.get("last_error"):
            problems.append(f"交易对账异常：{reconcile['last_error']}")
        trading_view = {
            "enabled": bool(getattr(trading_service, "_started", False)),
            "storage": {
                "db_path": storage.get("db_path"),
                "portable_expected": storage.get("portable_expected"),
                "degraded": bool(storage.get("degraded")),
                "writable": storage.get("writable"),
            },
            "accounts": [
                {"account_id": a.account_id, "status": a.status,
                 "trading_enabled": bool(a.trading_enabled),
                 "last_error_code": a.last_error_code}
                for a in trading_service.account_states.values()
            ],
            "silent_streams": sorted(silent),
            "reconciliation": {"runs": reconcile.get("runs"),
                               "last_error": reconcile.get("last_error") or "",
                               "last_run_ts": reconcile.get("last_run_ts")},
        }
    repair = getattr(app.state, "kline_repair", None)
    repair_health = repair.health() if repair is not None else {}
    # 补数积压：pending>0 且最老的等太久，说明补数通道卡住了。
    problems.extend(repair_problems(repair_health))
    # 注意：`failed` 是进程内累计计数（只增不减），不能当成「当前有故障」，
    # 否则会永久报假警。这里只暴露数字，交给面板展示趋势。
    vision = getattr(app.state, "market_data_v2_vision_guard", None)
    if vision is not None:
        last = (vision.snapshot() or {}).get("last_results") or []
        # 只把"真的出错（异常/不一致）"报成问题。
        # quality=insufficient 表示当天归档还没发布（实测滞后 32~42 小时），
        # 这是正常状态，报出来就是假警报（重启后必然出现一次）。
        if last and all((row or {}).get("quality") == "error" for row in last):
            problems.append("Vision 每日对账全部失败")

    return {
        "status": "ok" if healthy else "degraded",
        "problems": problems,
        "trading": trading_view,
        "repair": repair_health,
        "version": APP_VERSION,
        "build": APP_BUILD,
        "server_ts": snap["server_ts"],
        "uptime_ms": max(0, int((time.time() - started) * 1000)) if started else 0,
        "sources": {s["name"]: s for s in srcs},
        "source_list": srcs,
        "tick_count": len(snap["ticks"]),
        "crypto_mode": snap.get("crypto_mode") or {"mode": "auto", "active": "binance", "reason": "", "since": 0},
        "failover_history": failover.history() if failover is not None else [],
        "kline_cache": cache.stats() if cache is not None else {"entries": 0, "bars": 0, "hits": 0, "misses": 0, "hit_rate": 0},
        "websocket_clients": len(manager.active),
        "market_data": market_data,
    }


@app.get("/api/market-data/v2/history/guard")
async def api_market_data_v2_history_guard():
    guard = getattr(app.state, "market_data_v2_history_guard", None)
    if guard is None:
        return JSONResponse({"enabled": False, "guard": None})
    return JSONResponse({"enabled": True, "guard": guard.snapshot()})


@app.post("/api/market-data/v2/history/guard/scan")
async def api_market_data_v2_history_guard_scan():
    guard = getattr(app.state, "market_data_v2_history_guard", None)
    if guard is None:
        return JSONResponse({"error": "history guard disabled"}, status_code=503)
    return JSONResponse(await guard.scan_once())


@app.get("/api/market-data/v2/vision/status")
async def api_market_data_v2_vision_status():
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    guard = getattr(app.state, "market_data_v2_vision_guard", None)
    return JSONResponse({"guard": guard.snapshot() if guard else None,
                         "checks": v2.store.vision_checks(limit=20)})


@app.get("/api/market-data/v2/vision/validate")
async def api_market_data_v2_vision_validate(symbol: str, interval: str = "5m",
                                              day: str | None = None,
                                              market: str = "futures"):
    db = getattr(app.state, "kline_db", None)
    client = getattr(app.state, "http", None)
    if db is None or client is None:
        return JSONResponse({"error": "Kline database/HTTP unavailable"}, status_code=503)
    target = date.today() - timedelta(days=1)
    if day:
        try:
            target = date.fromisoformat(day)
        except ValueError:
            return JSONResponse({"error": "day must be YYYY-MM-DD"}, status_code=400)
    try:
        report = await validate_day(client, db, symbol.upper(), interval, target,
                                    market=market)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": f"{type(exc).__name__}: {exc}"},
                            status_code=502)
    return JSONResponse(report)


@app.get("/api/market-data/v2/history/coverage")
async def api_market_data_v2_history_coverage(symbol: str, interval: str = "5m",
                                               market: str = "futures"):
    db = getattr(app.state, "kline_db", None)
    if db is None:
        return JSONResponse({"error": "Kline database unavailable"}, status_code=503)
    if interval not in ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d"):
        return JSONResponse({"error": "invalid interval"}, status_code=400)
    if market not in ("futures", "spot"):
        return JSONResponse({"error": "invalid market"}, status_code=400)
    rows = await asyncio.to_thread(db.load_bars, symbol, interval, market=market)
    if not rows:
        return JSONResponse({"symbol": symbol, "interval": interval, "market": market,
                             "quality": "insufficient", "count": 0, "gaps": []})
    return JSONResponse(await asyncio.to_thread(
        audit_kline_series, symbol, interval, rows, market=market))


@app.get("/api/market-data/v2/history/coverage/all")
async def api_market_data_v2_history_coverage_all(interval: str = "5m",
                                                  market: str = "futures",
                                                  symbols: str = ""):
    db = getattr(app.state, "kline_db", None)
    store = getattr(app.state, "store", None)
    if db is None or store is None:
        return JSONResponse({"error": "Kline database unavailable"}, status_code=503)
    if interval not in ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d"):
        return JSONResponse({"error": "invalid interval"}, status_code=400)
    if market not in ("futures", "spot"):
        return JSONResponse({"error": "invalid market"}, status_code=400)
    if symbols.strip():
        selected = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    else:
        selected = sorted({it.symbol for it in store.config.items.values()
                           if it.source == "binance_futures"})
    payload = await asyncio.to_thread(audit_many, db, selected, interval,
                                      market=market)
    return JSONResponse(payload)


@app.post("/api/market-data/v2/history/repair")
async def api_market_data_v2_history_repair(payload: dict):
    symbol = str(payload.get("symbol") or "").upper()
    interval = str(payload.get("interval") or "5m")
    market = str(payload.get("market") or "futures")
    if not symbol:
        return JSONResponse({"error": "symbol required"}, status_code=400)
    if interval not in ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d"):
        return JSONResponse({"error": "invalid interval"}, status_code=400)
    if market not in ("futures", "spot"):
        return JSONResponse({"error": "invalid market"}, status_code=400)
    engine = getattr(app.state, "contract_klines", None)
    db = getattr(app.state, "kline_db", None)
    if engine is None or db is None:
        return JSONResponse({"error": "Kline repair engine unavailable"}, status_code=503)
    rows = await asyncio.to_thread(db.load_bars, symbol, interval, market=market)
    start = payload.get("start_ts")
    end = payload.get("end_ts")
    if start is None or end is None:
        gap = await asyncio.to_thread(first_repair_gap, rows, interval) if rows else None
        if gap is None:
            return JSONResponse({"quality": "ok", "repaired": False,
                                 "reason": "no internal gap", "symbol": symbol,
                                 "interval": interval, "market": market})
        start, end = gap
    try:
        start, end = int(start), int(end)
    except (TypeError, ValueError):
        return JSONResponse({"error": "start_ts/end_ts must be milliseconds"}, status_code=400)
    if start >= end:
        return JSONResponse({"error": "start_ts must be before end_ts"}, status_code=400)
    if end - start > 90 * 86_400_000:
        return JSONResponse({"error": "repair range too large (max 90d)"}, status_code=400)
    ok = await engine.fetch_repair_range(symbol, interval, start, end, market=market)
    after = await asyncio.to_thread(db.load_bars, symbol, interval, market=market)
    report = await asyncio.to_thread(audit_kline_series, symbol, interval, after,
                                     market=market)
    return JSONResponse({"quality": "ok" if ok else "error", "repaired": bool(ok),
                         "symbol": symbol, "interval": interval, "market": market,
                         "range": [start, end],
                         "remaining_gaps": report.get("gaps", []),
                         "remaining_missing": report.get("missing_count")})


@app.get("/api/market-data/v2/history/status")
async def api_market_data_v2_history_status():
    adapter = _freqtrade_adapter()
    availability = await adapter.availability()
    files = []
    try:
        for path in sorted(adapter.datadir.rglob("*.feather"))[:20]:
            files.append(str(path.relative_to(adapter.datadir)))
    except Exception:  # noqa: BLE001
        files = []
    return JSONResponse({"quality": "ok" if availability.available else "unsupported",
                         "kind": "freqtrade-sidecar",
                         "availability": availability.to_dict(),
                         "datadir": str(adapter.datadir), "sample_files": files})


@app.post("/api/market-data/v2/history/download")
async def api_market_data_v2_history_download(payload: dict):
    symbol = str(payload.get("symbol") or "").upper()
    timeframe = str(payload.get("timeframe") or "5m")
    timerange = str(payload.get("timerange") or "")
    do_import = bool(payload.get("import", True))
    if not symbol.endswith("USDT") or not timeframe or not timerange:
        return JSONResponse({"error": "symbol/timeframe/timerange required"}, status_code=400)
    if timeframe not in {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d"}:
        return JSONResponse({"error": "invalid timeframe"}, status_code=400)
    adapter = _freqtrade_adapter()
    base = symbol[:-4]
    pair = f"{base}/USDT:USDT"
    result = await adapter.download(exchange="binance", pair=pair, timeframe=timeframe,
                                    timerange=timerange)
    if not result.get("ok"):
        return JSONResponse(result, status_code=422)
    if do_import:
        db = getattr(app.state, "kline_db", None)
        if db is None:
            return JSONResponse({**result, "import": {"ok": False,
                                 "error": "kline database unavailable"}}, status_code=503)
        imported = await asyncio.to_thread(
            adapter.import_to_kline_store, db, pair=pair, timeframe=timeframe,
            market="futures")
        result["import"] = imported
        if not imported.get("ok"):
            return JSONResponse(result, status_code=422)
    return JSONResponse(result)


@app.get("/api/market-data/v2/cutover-check")
async def api_market_data_v2_cutover_check(hours: int = 168):
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    report = evaluate_quote_cutover(v2.store, hours=max(1, min(int(hours), 24 * 30)))
    report["flags"] = {
        "engine": engine_mode(),
        "quotes": env("MARKET_DATA_V2_QUOTES", "v1").lower(),
        "realtime": env("MARKET_DATA_V2_REALTIME", "off").lower(),
    }
    return JSONResponse(report)


@app.get("/api/market-data/v2/runtime")
async def api_market_data_v2_runtime():
    """Runtime/package probe: no exchange request, safe for installer smoke tests."""
    from importlib.metadata import version
    import platform

    def package_version(name: str) -> str | None:
        try:
            return version(name)
        except Exception:  # noqa: BLE001
            return None

    return JSONResponse({
        "python": platform.python_version(),
        "ccxt": package_version("ccxt"),
        "cryptofeed": package_version("cryptofeed"),
        "cryptofeed_available": package_version("cryptofeed") is not None,
        "freqtrade": package_version("freqtrade"),
        "mode": engine_mode(),
    })


@app.get("/api/market-data/v2/capabilities")
async def api_market_data_v2_capabilities():
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    return JSONResponse(v2.capabilities())


@app.get("/api/market-data/v2/scheduler")
async def api_market_data_v2_scheduler():
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    scheduler = getattr(app.state, "market_data_v2_scheduler", None)
    return JSONResponse({"mode": v2.mode,
                         "scheduler": scheduler.snapshot() if scheduler else None})


@app.get("/api/market-data/v2/shadow/quotes")
async def api_market_data_v2_shadow_quotes(hours: int = 168):
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    rows = v2.store.shadow_quote_series(hours=hours)
    compared = sum(r["compared"] for r in rows)
    mismatched = sum(r["mismatched"] for r in rows)
    return JSONResponse({
        "quality": "ok" if rows else "insufficient",
        "source": "Cryptofeed trades vs V1 tick shadow",
        "hours": hours, "points": rows,
        "summary": {"compared": compared, "mismatched": mismatched,
                    "mismatch_rate": round(mismatched / compared, 6) if compared else None},
    })


@app.get("/api/market-data/v2/realtime")
async def api_market_data_v2_realtime():
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    realtime = getattr(app.state, "market_data_v2_realtime", None)
    return JSONResponse({"mode": v2.mode,
                         "realtime": realtime.snapshot() if realtime else None})


@app.get("/api/market-data/v2/health")
async def api_market_data_v2_health():
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    return JSONResponse(await v2.health())


@app.get("/api/market-data/v2/health-center")
async def api_market_data_v2_health_center():
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    store = getattr(app.state, "store", None)
    items = list(store.config.items.values()) if store is not None else []
    instruments = instruments_for_items(items)
    payload = health_center_payload(v2, instruments)
    payload["mode"] = v2.mode
    payload["rest"] = v2.adapter.stats()
    payload["store"] = v2.store.stats()
    scheduler = getattr(app.state, "market_data_v2_scheduler", None)
    payload["scheduler"] = scheduler.snapshot() if scheduler else None
    realtime = getattr(app.state, "market_data_v2_realtime", None)
    payload["realtime"] = realtime.snapshot() if realtime else None
    guard = getattr(app.state, "market_data_v2_history_guard", None)
    payload["history_guard"] = guard.snapshot() if guard else None
    vision_guard = getattr(app.state, "market_data_v2_vision_guard", None)
    payload["vision"] = {"guard": vision_guard.snapshot() if vision_guard else None,
                         "checks": v2.store.vision_checks(limit=10)}
    return JSONResponse(payload)


@app.get("/api/market-data/v2/oi")
async def api_market_data_v2_oi(symbol: str, interval: str = "5m",
                                hours: int = 24, days: int = 0,
                                refresh: bool = False):
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    instrument = _v2_instrument(symbol)
    if instrument is None:
        return JSONResponse({"error": "no crypto V2 instrument for symbol"}, status_code=404)
    if interval not in ("5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d"):
        return JSONResponse({"quality": "unsupported", "reason": "OI interval is not native"},
                            status_code=422)
    sync_error = ""
    if days:
        hours = max(hours, min(int(days), 30) * 24)
    if refresh:
        try:
            points = min(10_000, max(500, (max(1, min(int(days), 30)) * 86_400_000)
                                     // max(1, INTERVAL_MS.get(interval, 300_000))))
            await v2.sync_oi(instrument, interval, limit=points)
        except Exception as exc:  # noqa: BLE001 - expose failure without hiding stored history
            sync_error = f"{type(exc).__name__}: {exc}"
    payload = v2.oi(instrument, interval, hours)
    payload["identity"] = instrument.to_dict()
    payload["sync_error"] = sync_error
    return JSONResponse(payload)


@app.get("/api/analysis/vol-regime")
async def api_vol_regime(symbol: str = "BTCUSDT", interval: str = "15m",
                         market: str = "futures"):
    """波动锥 + 状态雷达（只读本地 K 线库）。

    波动锥答"当前波动相对自己的历史偏大还是偏小"；雷达答"压缩还是扩张"。
    两者都是分位数，跨标的比绝对值没意义，所以只用百分位下结论。
    """
    from .analysis.screener import candles_from_rows
    from .analysis.volatility import regime as vol_regime
    from .analysis.volatility import vol_cone

    # 1200 根足够覆盖最长回看（波动锥 400 根），多读无益
    rows = app.state.kline_db.load_bars(symbol.upper(), interval, market=market,
                                        last_n=1200)
    candles = candles_from_rows(rows.values())
    if not candles:
        return JSONResponse(
            {"error": f"{symbol} 在 {market}/{interval} 下没有本地 K 线"},
            status_code=404)
    bands = vol_cone(candles, interval=interval)
    reg = vol_regime(candles)
    return JSONResponse({
        "symbol": symbol.upper(), "market": market, "interval": interval,
        "bars": len(candles),
        "last_ts": candles[-1].ts,
        "price": candles[-1].close,
        "cone": [b.to_dict() for b in bands],
        "regime": reg.to_dict() if reg else None,
        "note": "分位数口径：与自己历史比，不跨标的比绝对值；仅供观察",
    })


@app.get("/api/analysis/screener")
async def api_screener(market: str = "futures", interval: str = "15m",
                       limit: int = 20,
                       rsi_min: float | None = None, rsi_max: float | None = None,
                       atr_pct_min: float | None = None, atr_pct_max: float | None = None,
                       rvol_min: float | None = None,
                       change_pct_min: float | None = None,
                       change_pct_max: float | None = None,
                       states: str = "", min_score: float | None = None,
                       sort: str = "score", symbols: str = ""):
    """横截面扫描：在本地 K 线库上筛标的。

    只读；结果只用于观察选股，不参与任何下单或风控计算。
    """
    from .analysis.screener import Filters, scan

    filters = Filters(
        rsi_min=rsi_min, rsi_max=rsi_max,
        atr_pct_min=atr_pct_min, atr_pct_max=atr_pct_max,
        rvol_min=rvol_min,
        change_pct_min=change_pct_min, change_pct_max=change_pct_max,
        states=tuple(s.strip().upper() for s in states.split(",") if s.strip()),
        min_score=min_score, sort=sort, limit=limit,
    )
    wanted = [s.strip().upper() for s in symbols.split(",") if s.strip()] or None
    result = await asyncio.to_thread(
        scan, app.state.kline_db, market=market, interval=interval,
        symbols=wanted, filters=filters)
    return JSONResponse(result)


@app.get("/api/market-data/okx/bars")
async def api_okx_bars(base: str = "BTC", interval: str = "3m", limit: int = 300):
    """OKX 永续 K 线（独立命名空间）。

    首次请求会拉取历史并落库；之后优先读库，库里不够再补。
    数据来源与 Binance 完全隔离：market="okx_swap"。
    """
    from .market_data.okx_klines import MARKET

    want = base.upper()
    svc = getattr(app.state, "okx_klines", None)
    if svc is None:
        return JSONResponse({"error": "OKX K 线服务未启用"}, status_code=503)
    if svc.inst_id(want) is None:
        return JSONResponse({"error": f"OKX 无 {want} 永续合约映射"}, status_code=404)

    db = app.state.kline_db
    inst = svc.inst_id(want)
    bars = db.load_bars(inst, interval, market=MARKET)
    if len(bars) < min(limit, 200):
        try:
            await svc.refresh(app.state.http, want, interval, pages=2, min_gap_s=0)
        except Exception as exc:  # noqa: BLE001
            log.warning("OKX K 线补齐失败 %s %s: %r", want, interval, exc)
        bars = db.load_bars(inst, interval, market=MARKET)

    # 注意是切片 [-n:]，不是索引 [-n]：少一个冒号就变成"取第 n 个"，
    # 空库时直接 IndexError，够长时又把元组当列表用。
    rows = sorted(bars.items())[-max(1, min(limit, 1500)):]
    return JSONResponse({
        "venue": "okx", "market": MARKET, "base": want, "interval": interval,
        "count": len(rows),
        "bars": [{"ts": ts, "o": r[1], "h": r[2], "l": r[3], "c": r[4],
                  "v": r[5] if len(r) > 5 else None} for ts, r in rows],
        "note": "OKX 自身历史序列，不与 Binance 数据拼接",
    })


@app.get("/api/market-data/composite")
async def api_market_data_composite(base: str = "BTC"):
    """FP 综合参考价：三交易所成交价中位数（离群剔除）。

    只用于分析与校验，不替代交易所成交价，也不用于触发。
    """
    from .market_data.composite import Component, compute

    want = base.upper()
    parts: list[Component] = []
    snap = app.state.store.snapshot()
    for tick in (snap.get("ticks") or {}).values():
        sym = str(tick.get("symbol") or "").upper()
        src = str(tick.get("source") or "")
        if not sym.startswith(want) or src != "binance_futures":
            continue
        price = tick.get("price")
        if price:
            parts.append(Component("binance", float(price), tick.get("ts_exchange")))
        break
    okx = getattr(app.state, "okx_source", None)
    okx_px = getattr(okx, "_prices", {}) if okx is not None else {}
    if want in okx_px:
        parts.append(Component("okx", float(okx_px[want]), None))
    hl = next((x for x in (app.state.sources or [])
               if getattr(x, "name", "") == "hyperliquid"), None)
    if hl is not None and hasattr(hl, "snapshot"):
        row = (hl.snapshot().get("coins") or {}).get(want) or {}
        px = row.get("trade_px")
        if px:
            parts.append(Component("hyperliquid", float(px), row.get("trade_ts")))

    result = compute(want, parts).to_dict()
    return JSONResponse(result)


@app.get("/api/market-data/reference")
async def api_market_data_reference():
    """Hyperliquid 独立参考快照。

    三种价格（trade/mark/oracle）分开给，调用方不得混用：
    标记价用于保证金/强平，预言机价是指数参考，成交价才是市场成交。
    """
    src = next((x for x in (app.state.sources or [])
                if getattr(x, "name", "") == "hyperliquid"), None)
    if src is None or not hasattr(src, "snapshot"):
        return JSONResponse({"error": "Hyperliquid 参考源未启用"}, status_code=503)
    payload = src.snapshot()
    payload["venue"] = "hyperliquid"
    payload["note"] = "只读参考：不写入 Binance/OKX 数据，不用于触发止盈止损"
    return JSONResponse(payload)


@app.get("/api/market-data/coverage")
async def api_market_data_coverage():
    """三交易所合约覆盖报告：哪些标的在哪些所有可交易合约。

    只读本地映射快照，不联网、不打交易所接口。
    """
    mapping = _instrument_map()
    if mapping is None:
        return JSONResponse({"error": "合约映射表不可用"}, status_code=503)
    rows = mapping.coverage()
    # 各源暴露连接状态的方式不统一：有的有 .connected，有的只能走 status()。
    def _is_live(src) -> bool:
        flag = getattr(src, "connected", None)
        if isinstance(flag, bool):
            return flag
        status = getattr(src, "status", None)
        if callable(status):
            try:
                st = status()
                return bool(getattr(st, "connected", False))
            except Exception:  # noqa: BLE001
                return False
        return False

    by_source = {s.name: _is_live(s) for s in (app.state.sources or [])}
    # 映射表的 venue 名与运行时源名不是一套：显式对照，避免"看起来全离线"。
    venue_source = {"binance_usdm": "binance_futures", "okx_swap": "okx",
                    "hyperliquid": "hyperliquid"}
    live = {venue: bool(by_source.get(src, False)) for venue, src in venue_source.items()}
    for row in rows:
        row["live"] = {venue: live.get(venue, False) for venue in row["venues"]}
    return JSONResponse({
        "venues": {"binance_usdm": "Binance USDⓈ-M 永续",
                   "okx_swap": "OKX USDT 永续", "hyperliquid": "Hyperliquid 永续"},
        "bases": rows,
        "complete": sum(1 for r in rows if r["complete"]),
        "total": len(rows),
    })


@app.get("/api/market-data/v2/bars")
async def api_market_data_v2_bars(symbol: str, interval: str = "5m", limit: int = 500,
                                  spot: bool = False):
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    instrument = _v2_instrument(symbol, spot=spot)
    if instrument is None:
        return JSONResponse({"error": "no crypto V2 instrument for symbol"}, status_code=404)
    try:
        bars = await v2.bars(instrument, interval, limit=max(1, min(int(limit), 1500)))
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"quality": "error", "error": f"{type(exc).__name__}: {exc}"},
                            status_code=502)
    # 顶层 source 反映**实际来源**：V2 早已不写 CCXT 行，写死 "ccxt" 是误导。
    # 多来源混合时给出集合，单来源时给该来源。
    sources = sorted({bar.source for bar in bars if bar.source})
    return JSONResponse({
        "cash": None,
        "identity": instrument.to_dict(),
        "interval": interval,
        "quality": "ok" if bars else "insufficient",
        "source": (sources[0] if len(sources) == 1 else
                   ("mixed" if sources else "none")),
        "sources": sources,
        "points": [bar.to_dict() for bar in bars],
    })


@app.get("/api/market-data/v2/funding")
async def api_market_data_v2_funding(symbol: str, refresh: bool = False,
                                     limit: int = 200):
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    instrument = _v2_instrument(symbol)
    if instrument is None:
        return JSONResponse({"error": "no crypto V2 instrument for symbol"}, status_code=404)
    error = ""
    if refresh:
        try:
            points = await v2.adapter.fetch_funding_history(instrument, limit=limit)
            v2.store.write_funding(instrument.exchange, instrument.market_type,
                                   instrument.native_symbol, points)
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}: {exc}"
    rows = v2.store.funding_series(instrument.exchange, instrument.market_type,
                                   instrument.native_symbol, max(1, min(int(limit), 1000)))
    return JSONResponse({"quality": "ok" if rows else "insufficient",
                         "source": "exchange-native funding history",
                         "error": error, "points": rows})


@app.get("/api/market-data/v2/ratios")
async def api_market_data_v2_ratios(symbol: str, interval: str = "5m",
                                    limit: int = 500, refresh: bool = False):
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    instrument = _v2_instrument(symbol)
    if instrument is None:
        return JSONResponse({"error": "no crypto V2 instrument for symbol"}, status_code=404)
    kinds = ("global_account", "top_account", "top_position", "taker")
    error = ""
    if refresh:
        for kind in kinds:
            try:
                points = await v2.adapter.fetch_ratio_history(
                    instrument, kind, interval=interval, limit=limit)
                v2.store.write_ratios(instrument.exchange, instrument.market_type,
                                      instrument.native_symbol, kind, interval, points)
            except Exception as exc:  # noqa: BLE001 - one kind may be unsupported
                error = f"{kind}: {type(exc).__name__}: {exc}"
    payload = {}
    for kind in kinds:
        payload[kind] = v2.store.ratio_series(
            instrument.exchange, instrument.market_type, instrument.native_symbol,
            kind, interval, max(1, min(int(limit), 500)))
    return JSONResponse({"quality": "ok" if any(payload.values()) else "insufficient",
                         "source": "exchange-native ratio history", "error": error,
                         "interval": interval, "points": payload})


@app.get("/api/market-data/v2/shadow")
async def api_market_data_v2_shadow(symbol: str, interval: str = "5m", limit: int = 500):
    """Compare V1 local bars and V2 REST on common timestamps; read-only."""
    v2 = _v2_engine()
    if v2 is None:
        return JSONResponse({"error": "Market Data V2 disabled", "mode": engine_mode()},
                            status_code=503)
    instrument = _v2_instrument(symbol)
    if instrument is None:
        return JSONResponse({"error": "no crypto V2 instrument for symbol"}, status_code=404)
    local = await _local_bars(symbol, interval, limit,
                              market="spot" if instrument.market_type == "spot" else "futures")
    if not local:
        return JSONResponse({"quality": "insufficient", "reason": "V1 local history empty"},
                            status_code=409)
    v1_bars = [Bar(ts=int(r[0]), open=float(r[1]) if r[1] is not None else None,
                   high=float(r[2]) if r[2] is not None else None,
                   low=float(r[3]) if r[3] is not None else None,
                   close=float(r[4]) if r[4] is not None else None,
                   volume=float(r[5]) if r[5] is not None else None)
               for r in local]
    return JSONResponse(await v2.compare_and_record(instrument, interval, v1_bars, limit))


@app.get("/api/health")
async def api_health():
    """完整健康状态：数据源、延迟、缓存命中率、失败转移历史。"""
    return JSONResponse(_health_payload())


@app.get("/api/kline-health")
async def api_kline_health(symbol: str | None = None, interval: str | None = None,
                           market: str = "futures"):
    """K 线数据健康状态：来源、WS/REST、缺失数、完整率、待修复任务。

    新端点按 AGENTS.md 4.4 返回 quality / source / coverage_start。
    `market` 严格区分 futures / spot 的历史与缺口。
    """
    limiter: BinanceRateLimit | None = getattr(app.state, "binance_limiter", None)
    repair: KlineRepairQueue | None = getattr(app.state, "kline_repair", None)
    db: KlineStore | None = getattr(app.state, "kline_db", None)
    engine: FuturesKlines | None = getattr(app.state, "contract_klines", None)

    # 健康徽标按图表轮询；全量 SQLite 读取 + analyze 成本较高，短 TTL 缓存
    # 避免 4 张图在同一轮询周期重复扫描同一份历史。
    health_cache = getattr(app.state, "kline_health_cache", None)
    if health_cache is None:
        health_cache = app.state.kline_health_cache = {}
    # 只保留有限条目，避免长时间运行后按 (symbol,interval,market) 无限增长。
    if len(health_cache) > 256:
        oldest = sorted(health_cache.items(), key=lambda kv: kv[1][0])[:64]
        for key, _ in oldest:
            health_cache.pop(key, None)
    cache_key = (symbol, interval, market)
    cached = health_cache.get(cache_key)
    if cached is not None and time.monotonic() - cached[0] < 10.0:
        return JSONResponse(cached[1])

    # 报价 WS 状态与 K 线专属流是两件事，分开报。
    quotes_ws = True
    try:
        srcs = app.state.store.snapshot().get("sources") or {}
        names = (("binance_spot",) if market == "spot"
                 else ("binance_futures", "binance_us_perps", "binance_spot"))
        for name in names:
            st = srcs.get(name)
            if st is not None and not st.get("connected"):
                quotes_ws = False
    except Exception:  # noqa: BLE001 - 健康面板不应因快照失败而报错
        quotes_ws = True

    pairs: list[tuple[str, str]] = []
    if symbol and interval:
        # 图表徽标只关心自己这一条序列。此前无论如何都先跑
        # `list_series`（全库 GROUP BY，百万行级），每次轮询都会占住
        # SQLite 全局锁数百毫秒，把同周期的 K 线读取拖到数秒。
        pairs = [(symbol, interval)]
    else:
        known: list[dict] = []
        try:
            known = await asyncio.to_thread(db.list_series, market, 80) if db is not None else []
        except Exception:  # noqa: BLE001
            known = []
        if symbol:
            pairs = [(r["symbol"], r["interval"]) for r in known
                     if r["symbol"] == symbol][:6]
            if not pairs and engine is not None and market == "futures":
                pairs = [(symbol, iv) for (s, iv) in list(engine.cache)
                         if s == symbol][:6]
        else:
            pairs = [(r["symbol"], r["interval"]) for r in known][:20]
            if not pairs and engine is not None and market == "futures":
                pairs = [(s, iv) for (s, iv) in list(engine.cache)[:20]]
    items: list[dict] = []
    for sym, iv in pairs:
        cache = (engine.cache.get((sym, iv))
                 if engine is not None and market == "futures" else None)
        rows: dict[int, list] = {}
        # 本地库是历史的权威副本（内存里可能只有尾部增量）。
        if db is not None:
            try:
                rows = await asyncio.to_thread(
                    db.load_bars, sym, iv, market=market)
            except Exception:  # noqa: BLE001
                rows = {}
        if cache is not None:
            rows.update(cache.history)
        if not rows:
            continue
        report = await asyncio.to_thread(
            analyze, sym, iv, list(rows.values()), check_trailing=True)
        feed = engine.feeds.get((sym, iv)) if engine is not None else None
        ws_state = feed.connection.state if feed is not None else None
        items.append({
            **report.to_dict(),
            "quality": "ok" if report.complete else "partial",
            "source": "binance-spot" if market == "spot" else "binance",
            "market": market,
            "quotes_ws_connected": quotes_ws,
            "ws_connected": bool(market == "futures" and ws_state and ws_state.connected),
            "ws_reconnects": int(ws_state.reconnects) if market == "futures" and ws_state else 0,
            "last_ws_msg_ts": ws_state.last_msg_ts if market == "futures" and ws_state else None,
            "reconnect_backfills": int(feed.reconnect_count) if market == "futures" and feed else 0,
        })

    payload = {
        "quality": "ok" if items and all(i["quality"] == "ok" for i in items) else "partial",
        "source": "binance-spot" if market == "spot" else "binance",
        "market": market,
        "coverage_start": min((i["coverage_start"] for i in items if i["coverage_start"]), default=None),
        "server_ts": int(time.time() * 1000),
        "items": items,
        "rest": limiter.snapshot() if limiter is not None else {},
        "repair": repair.health() if repair is not None else {},
        "pending_tasks": (await asyncio.to_thread(db.pending_repairs, limit=20, market=market)
                          if db is not None else []),
        # 不在这里做 `db_stats()`：`GROUP BY market` 要扫全库并持有全局锁，
        # 而图表每 10 秒轮询一次徽标，会把 K 线读取堵成秒级。库占用改为
        # 由 `/api/kline-storage` 或维护任务按需读取。
        "subscriptions": engine.subscription_stats() if engine is not None else {},
    }
    health_cache[cache_key] = (time.monotonic(), payload)
    return JSONResponse(payload)


@app.get("/api/kline-storage")
async def api_kline_storage():
    """本地 K 线库占用、WAL、market 分布与保留策略预览（只读）。"""
    db: KlineStore | None = getattr(app.state, "kline_db", None)
    if db is None:
        return JSONResponse({"error": "本地 K 线库未初始化"}, status_code=503)

    def _payload() -> dict:
        return {
            "storage": db.db_stats(),
            "retention_plan": db.retention_plan(),
            "note": "retention_plan 只是预览；删除必须显式 confirm。日线及以上周期永久保留。",
        }

    # 统计要扫全库；放到线程里，避免卡住事件循环与其他 K 线请求。
    return JSONResponse(await asyncio.to_thread(_payload))


@app.post("/api/kline-storage/retention")
async def api_apply_kline_retention(payload: dict):
    """执行分周期保留策略。

    必须显式传入 `confirm="DELETE_OLD_KLINE"`；否则只返回预览，绝不删除。
    """
    db: KlineStore | None = getattr(app.state, "kline_db", None)
    if db is None:
        return JSONResponse({"error": "本地 K 线库未初始化"}, status_code=503)
    if payload.get("confirm") != "DELETE_OLD_KLINE":
        return JSONResponse({
            "error": "需要 confirm=DELETE_OLD_KLINE 才会删除历史",
            "retention_plan": db.retention_plan(),
        }, status_code=400)
    keep_days = payload.get("keep_days") or None
    result = await asyncio.to_thread(
        db.apply_retention, keep_days=keep_days, confirm=True)
    return JSONResponse(result)


@app.get("/metrics")
async def metrics():
    """最小 Prometheus 文本指标：进程、行情、WS、K 线缓存与修复队列。"""
    store: SnapshotStore = app.state.store
    ticks = getattr(store, "_ticks", {})
    sources = getattr(store, "_sources", {})
    cache = getattr(app.state, "kline_cache", None)
    repair = getattr(app.state, "kline_repair", None)
    started = getattr(app.state, "started_at", 0.0)
    rss = 0
    try:
        with open("/proc/self/statm", "r", encoding="ascii") as fh:
            rss = int(fh.read().split()[1]) * 4096
    except (OSError, ValueError, IndexError):
        pass

    lines = [
        "# HELP finpulse_up Backend process is serving.",
        "# TYPE finpulse_up gauge",
        "finpulse_up 1",
        "# TYPE finpulse_uptime_seconds gauge",
        f"finpulse_uptime_seconds {max(0.0, time.time() - started) if started else 0:.0f}",
        "# TYPE finpulse_process_rss_bytes gauge",
        f"finpulse_process_rss_bytes {rss}",
        "# TYPE finpulse_ticks gauge",
        f"finpulse_ticks {len(ticks)}",
        "# TYPE finpulse_websocket_clients gauge",
        f"finpulse_websocket_clients {len(manager.active)}",
    ]
    for name, state in sources.items():
        connected = 1 if getattr(state, "connected", False) else 0
        safe = str(name).replace('"', "")
        lines.append(f'finpulse_source_connected{{source="{safe}"}} {connected}')
    if cache is not None:
        stats = cache.stats()
        lines += [
            "# TYPE finpulse_kline_cache_entries gauge",
            f"finpulse_kline_cache_entries {stats['entries']}",
            "# TYPE finpulse_kline_cache_bars gauge",
            f"finpulse_kline_cache_bars {stats['bars']}",
            "# TYPE finpulse_kline_cache_hit_rate gauge",
            f"finpulse_kline_cache_hit_rate {stats['hit_rate']}",
        ]
    if repair is not None:
        health = repair.health()
        pending = int(health.get("pending", 0)) + int(health.get("running", 0))
        lines += [
            "# TYPE finpulse_repair_pending gauge",
            f"finpulse_repair_pending {pending}",
            "# TYPE finpulse_repair_done_total counter",
            f"finpulse_repair_done_total {int(health.get('done', 0))}",
            "# TYPE finpulse_repair_failed_total counter",
            f"finpulse_repair_failed_total {int(health.get('failed', 0))}",
        ]
    return Response("\n".join(lines) + "\n",
                    media_type="text/plain; version=0.0.4")


@app.get("/healthz")
async def healthz():
    payload = _health_payload()
    return JSONResponse({
        "status": payload["status"],
        "version": payload["version"],
        "build": payload["build"],
        "server_ts": payload["server_ts"],
        "sources": payload["source_list"],
        "tick_count": payload["tick_count"],
    })


@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    # WS 不经 HTTP 中间件：握手处单独校验 Origin。默认宽松，只记录可疑来源；
    # FINPULSE_STRICT_ORIGIN=1 时直接拒绝，不影响本机 Electron / curl 客户端。
    # WS 不受浏览器同源策略保护：任意网页都能连 ws://127.0.0.1，从这里能读到
    # 全部行情、挂单与持仓。所以**跨站 Origin 一律拒绝**，不再依赖宽松开关。
    # 本机 Electron 走 http://127.0.0.1:<port>（在白名单里），CLI/脚本不带 Origin，
    # 两者都不受影响。
    origin = websocket.headers.get("origin", "")
    client = websocket.client
    local_client = client is None or client.host in ("127.0.0.1", "::1", "localhost")
    if not local_client or (origin and not _origin_allowed(origin)):
        log.warning("本地边界拒绝 WS 握手 origin=%s client=%s",
                    origin, getattr(client, "host", None))
        await websocket.close(code=1008)
        return
    await websocket.accept()
    sender = ClientSender(websocket)
    store: SnapshotStore = app.state.store
    initial = [store.meta(), store.snapshot()]
    for attr in ("live_news", "eqn_news"):
        feed = getattr(app.state, attr, None)
        if feed is not None:
            initial.append(feed.snapshot())
    for payload in initial:
        sender.enqueue(payload["type"], json.dumps(payload, ensure_ascii=False))
    manager.active.add(sender)

    async def receive() -> None:
        while True:
            await websocket.receive_text()

    tasks = [asyncio.create_task(receive()), asyncio.create_task(sender.run())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        manager.active.discard(sender)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await websocket.close()
        except (RuntimeError, WebSocketDisconnect, OSError):
            pass
