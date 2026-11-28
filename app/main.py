"""FastAPI 入口：装配数据源、内存快照、WebSocket 推送、/healthz。"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import alerts as alert_store
from . import watchlist
from .alerts import AlertEngine
from .config import DisplayItem, load_config
from .futu_auth import API_HOST, FutuCredentials
from .live_news import EqnNews, OneMsNews
from .news import NewsCollector, NewsStore
from .news.symbols import normalize_symbol, register_alias
from .search import UNDERLYING_TAG, binance_universe, search_binance, search_futu
from .sources.binance_futures import BinanceFuturesSource, BinanceUsPerpsSource
from .sources.binance_spot import BinanceSpotSource
from .sources.futu_quotes import FutuSource
from .store import SnapshotStore
from .telegram import TelegramNotifier

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-5s [%(name)s] %(message)s",
)
# 降低第三方库噪音
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("websockets").setLevel(logging.WARNING)
log = logging.getLogger("tboard")

STATIC_DIR = Path(__file__).resolve().parent / "static"
WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"
BINANCE_FAPI = "https://fapi.binance.com"
BINANCE_VISION = "https://data-api.binance.vision"
KLINE_CACHE_TTL = 30
KLINE_STALE_TTL = 900
KL_INTERVALS = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w", "1M", "1y"}
# 富途 ktype：1=1m, 6=5m, 7=15m, 9=60m, 15=240m, 2=日, 3=周, 4=月
FUTU_KTYPE = {"1m": 1, "5m": 6, "15m": 7, "1h": 9, "4h": 15, "1d": 2, "1w": 3, "1M": 4}


class ConnectionManager:
    def __init__(self) -> None:
        self.active: set[WebSocket] = set()
        self._send_lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.active.discard(ws)

    async def broadcast(self, payload: dict) -> None:
        dead = []
        async with self._send_lock:
            for ws in list(self.active):
                try:
                    await ws.send_json(payload)
                except Exception:  # noqa: BLE001
                    dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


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


async def _fetch_futu_history(symbol: str, interval: str, limit: int) -> list:
    """富途历史 K 线，失败抛异常。3m 自动用 5m。"""
    creds = app.state.futu_creds
    if creds is None:
        raise RuntimeError("futu credentials unavailable")
    ktype = FUTU_KTYPE.get({"3m": "5m", "8h": "1h", "1y": "1M"}.get(interval, interval))
    if ktype is None:
        raise ValueError("invalid futu interval")
    limit = max(10, min(int(limit), 20000))
    client = app.state.http
    path = f"/api/v1.0/quote/{symbol}/history-kline"
    end = (datetime.now(ZoneInfo("America/New_York")) + timedelta(days=1)).strftime("%Y-%m-%d")
    bars: list = []
    remaining = limit
    token = None
    next_time = None
    first = True
    while remaining > 0:
        params = {"ktype": ktype, "autype": 1, "num": 370, "extended_time": 0}
        if first:
            params["end"] = end
        elif token:
            params["page_token"] = token
        elif next_time:
            params["next_time"] = next_time
        else:
            break
        d = None
        for attempt in range(3):
            try:
                query = urlencode(params)
                headers = await creds.headers("GET", path, query=query)
                r = await client.get(API_HOST + path + "?" + query, headers=headers)
                r.raise_for_status()
                d = r.json()
                break
            except Exception:  # noqa: BLE001
                if attempt == 2:
                    raise
                await asyncio.sleep(0.6)
        first = False
        if not d:
            break
        if d.get("ret_code") not in (0, None):
            raise RuntimeError(f"futu ret_code={d.get('ret_code')} {d.get('ret_msg')}")
        data = d.get("data") or {}
        page = data.get("kline_list") or []
        if not page:
            break
        prec = int(data.get("volume_precision") or 0)
        mapped = []
        for k in page:
            o, h, l, c = k.get("open"), k.get("high"), k.get("low"), k.get("close")
            if o in (None, 0) or c in (None, 0):
                continue
            vol = float(k.get("volume") or 0)
            if prec:
                vol /= 10 ** prec
            mapped.append([k.get("time_key"), o, h, l, c, vol])
        bars = mapped + bars
        remaining -= len(page)
        pg = d.get("pagination") or {}
        has_more = bool(pg.get("has_more"))
        token = pg.get("next_page_token")
        next_time = data.get("next_time")
        if not has_more or (not token and not next_time):
            break
    return bars


async def _futu_search_rows(query: str) -> list[dict]:
    query = (query or "").strip()
    if not query:
        return []
    cache = getattr(app.state, "futu_search_cache", None)
    if cache is None:
        cache = app.state.futu_search_cache = {}
    hit = cache.get(query.lower())
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    creds = app.state.futu_creds
    if creds is None:
        return []
    path = "/api/v1.0/quote/search-quote"
    params = {"keyword": query, "num": "30", "max_count": "30"}
    qs = urlencode(params)
    headers = await creds.headers("GET", path, query=qs)
    r = await app.state.http.get(API_HOST + path + "?" + qs, headers=headers)
    r.raise_for_status()
    d = r.json()
    if d.get("ret_code") not in (0, None):
        return []
    rows = []
    for it in (d.get("data") or {}).get("items") or []:
        if str(it.get("sec_type") or "") not in ("STOCK", "ETF"):
            continue
        code = str(it.get("code") or "").upper()
        if not code or "." not in code:
            continue
        rows.append({
            "code": code,
            "market": str(it.get("market") or "").upper(),
            "name": str(it.get("name") or code),
            "sec_type": str(it.get("sec_type") or ""),
        })
    cache[query.lower()] = (time.time(), rows)
    return rows


def _futu_pref_markets(tag: str) -> set[str]:
    if tag == "港股":
        return {"HK"}
    if tag == "A股":
        return {"SH", "SZ", "CN"}
    if tag == "韩国":
        return {"KR"}
    if tag in ("美股", "美国", "盘前"):
        return {"US"}
    return set()


async def _fallback_stock_klines(item, symbol: str, interval: str, limit: int) -> tuple[list, str] | None:
    base = symbol[:-4] if symbol.upper().endswith("USDT") else symbol
    tag = str(getattr(item, "tag", "") or "")
    pref = _futu_pref_markets(tag)
    tried: set[str] = set()

    # 美股/ETF 先走最常见的 US.<TICKER>，避免一次搜索请求
    if pref == {"US"} and re.fullmatch(r"[A-Z0-9.]{1,20}", base):
        code = f"US.{base}"
        tried.add(code)
        try:
            bars = await _fetch_futu_history(code, interval, limit)
            if bars:
                return bars, f"futu:{code}"
        except Exception:
            pass

    queries = [base]
    label = str(getattr(item, "label", "") or "")
    if label and label.lower() != base.lower():
        queries.append(label)

    candidates: list[tuple[int, str]] = []
    for q in queries:
        try:
            rows = await _futu_search_rows(q)
        except Exception as exc:  # noqa: BLE001
            log.debug("富途搜索失败 %s: %s", q, exc)
            continue
        for row in rows:
            code = row["code"]
            if code in tried:
                continue
            market = row["market"]
            score = 0
            if pref and market not in pref:
                score += 100
            suffix = code.split(".")[-1].upper()
            if suffix == base.upper():
                score -= 20
            name = row["name"].lower()
            if base.lower() == name:
                score -= 15
            elif base.lower() in name:
                score -= 5
            if label and label.lower() in name:
                score -= 5
            candidates.append((score, code))
    candidates.sort(key=lambda x: x[0])
    for _, code in candidates[:4]:
        if code in tried:
            continue
        tried.add(code)
        try:
            bars = await _fetch_futu_history(code, interval, limit)
            if bars:
                log.info("富途备用 K 线 %s -> %s", symbol, code)
                return bars, f"futu:{code}"
        except Exception:
            continue
    return None


async def _fetch_spot_klines(symbol: str, interval: str, limit: int) -> list:
    client = app.state.http
    params = {"symbol": symbol, "interval": interval, "limit": max(10, min(limit, 1000))}
    r = await client.get(f"{BINANCE_VISION}/api/v3/klines", params=params)
    r.raise_for_status()
    data = r.json()
    return data if isinstance(data, list) else []


async def _fallback_klines(item, symbol: str, interval: str, limit: int) -> tuple[list, str] | None:
    if item is not None and item.market == "crypto":
        try:
            bars = await _fetch_spot_klines(symbol, interval, limit)
            if bars:
                log.info("币安合约 K 线不可用，使用现货备用 %s %s", symbol, interval)
                return bars, "binance-spot"
        except Exception as exc:  # noqa: BLE001
            log.warning("现货备用 K 线失败 %s %s: %r", symbol, interval, exc)
        return None
    try:
        return await _fallback_stock_klines(item, symbol, interval, limit)
    except Exception as exc:  # noqa: BLE001
        log.debug("富途备用 K 线失败 %s: %s", symbol, exc)
        return None


def _binance_ban_until(text: str) -> int:
    match = re.search(r"banned until (\d{10,})", text or "", re.IGNORECASE)
    return int(match.group(1)) if match else 0


def _kline_response(bars: list, source: str, cache_state: str | None = None):
    headers = {"X-Tboard-Kline-Source": source}
    if cache_state:
        headers["X-Tboard-Kline-Cache"] = cache_state
    return JSONResponse(bars, headers=headers)


def build_sources(cfg, store: SnapshotStore):
    items = list(cfg.items.values())
    futures = BinanceFuturesSource(items, store.update_status)
    spot = BinanceSpotSource(items, store.update_status)
    futu = FutuSource(items, store.update_status, FutuCredentials())
    us_perps = BinanceUsPerpsSource(items, store.update_status)
    return [futures, spot, futu, us_perps]


async def _broadcaster(store: SnapshotStore) -> None:
    last_version = -1
    last_ts = 0.0
    while True:
        await asyncio.sleep(0.3)
        now = time.time() * 1000
        if store.version != last_version or now - last_ts > 2000:
            payload = store.snapshot()
            last_version = store.version
            last_ts = now
            await manager.broadcast(payload)


def _to_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


async def _coin_info_loop(app) -> None:
    """币安资产接口（币种信息页同源）：市值=价格×流通量，排名按市值排序，24h成交额=qv。"""
    url = "https://www.binance.com/bapi/asset/v2/public/asset-service/product/get-products"
    while True:
        try:
            r = await app.state.http.get(url, timeout=20)
            r.raise_for_status()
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
            log.warning("币种信息拉取失败: %s", exc)
        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = load_config()
    store = SnapshotStore(cfg)
    app.state.store = store
    app.state.sources = build_sources(cfg, store)
    app.state.futu_creds = next(
        (s.creds for s in app.state.sources if getattr(s, "name", "") == "futu"), None
    )

    for src in app.state.sources:
        try:
            await src.start(store.update_tick)
        except Exception as e:  # noqa: BLE001
            log.error("数据源 %s 启动失败（不影响其他源）: %s", src.name, e)

    log.info("已启动 %d 个数据源", len(app.state.sources))
    app.state.http = httpx.AsyncClient(timeout=15)
    app.state.kline_cache = {}
    app.state.futu_search_cache = {}
    app.state.binance_ban_until = 0
    app.state.coin_info = {}
    app.state.coin_info_ts = 0

    app.state.telegram = TelegramNotifier(app.state.http)
    await app.state.telegram.start()

    async def push_news(payload: dict) -> None:
        await manager.broadcast(payload)
        notifier = getattr(app.state, "telegram", None)
        if notifier is not None:
            notifier.handle(payload)

    app.state.live_news = OneMsNews(app.state.http, push_news)
    await app.state.live_news.start()
    app.state.eqn_news = EqnNews(app.state.http, push_news)
    await app.state.eqn_news.start()

    app.state.alert_engine = AlertEngine(store, manager.broadcast)
    await app.state.alert_engine.start()
    log.info("提醒引擎已启动: %s", alert_store.path())

    # 个股资讯：本地归档（TradingNews/archive）+ 实时 RSS/财联社
    app.state.news_store = None
    app.state.news_collector = None
    news_store = None
    try:
        news_store = NewsStore()
        collector = NewsCollector(news_store)
        await collector.start()          # 内含归档导入 + 后台轮询任务
        app.state.news_store = news_store
        app.state.news_collector = collector
        log.info("资讯服务已启动: %s", news_store.db_path)
    except Exception as e:  # noqa: BLE001 - 资讯失败不影响行情
        log.exception("资讯服务启动失败（行情不受影响）: %s", e)
        if news_store is not None:
            news_store.close()

    task = asyncio.create_task(_broadcaster(store), name="broadcaster")
    coin_task = asyncio.create_task(_coin_info_loop(app), name="coin-info")
    try:
        yield
    finally:
        task.cancel()
        coin_task.cancel()
        await asyncio.gather(task, coin_task, return_exceptions=True)
        if getattr(app.state, "alert_engine", None) is not None:
            await app.state.alert_engine.stop()
        if getattr(app.state, "live_news", None) is not None:
            await app.state.live_news.stop()
        if getattr(app.state, "eqn_news", None) is not None:
            await app.state.eqn_news.stop()
        if getattr(app.state, "telegram", None) is not None:
            await app.state.telegram.stop()
        if app.state.news_collector is not None:
            await app.state.news_collector.stop()
        if app.state.news_store is not None:
            app.state.news_store.close()
        await app.state.http.aclose()
        for src in reversed(app.state.sources):
            try:
                await src.stop()
            except Exception as e:  # noqa: BLE001
                log.debug("停止 %s 失败: %s", src.name, e)


app = FastAPI(title="Tboard", lifespan=lifespan)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_WEB_ASSETS = WEB_DIST / "assets"
if _WEB_ASSETS.exists():
    app.mount("/assets", StaticFiles(directory=str(_WEB_ASSETS)), name="web-assets")


@app.get("/")
async def index():
    if (WEB_DIST / "index.html").exists():
        return FileResponse(str(WEB_DIST / "index.html"), headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        })
    return FileResponse(str(STATIC_DIR / "futures.html"), headers={
        "Cache-Control": "no-store, no-cache, must-revalidate",
        "Pragma": "no-cache",
    })


@app.get("/classic")
async def classic_page():
    return FileResponse(str(STATIC_DIR / "futures.html"))


@app.get("/futures")
async def futures_page():
    return FileResponse(str(STATIC_DIR / "futures.html"))


def _aggregate_yearly(bars: list) -> list:
    """把月度 K 线合并为年度 K 线（1y 周期）。"""
    out: list = []
    cur_year: int | None = None
    for b in bars:
        try:
            ts = int(b[0])
        except (TypeError, ValueError, IndexError):
            continue
        year = datetime.fromtimestamp(ts / 1000).year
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
        agg[6] = b[6]  # close time
        for idx in (5, 7, 8, 9, 10):
            try:
                agg[idx] = float(agg[idx]) + float(b[idx])
            except (TypeError, ValueError, IndexError):
                pass
    return out


@app.get("/api/klines")
async def api_klines(symbol: str, interval: str = "1m", limit: int = 1500):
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

    now = time.time()
    cache = app.state.kline_cache
    key = (symbol, interval, limit)
    hit = cache.get(key)
    if hit and now - hit[0] < KLINE_CACHE_TTL:
        return _kline_response(hit[1], hit[2], "hit")

    ban_until = int(getattr(app.state, "binance_ban_until", 0) or 0)
    if ban_until > now * 1000:
        fallback = await _fallback_klines(item, symbol, interval, limit)
        if fallback:
            bars, source = fallback
            cache[key] = (now, bars, source)
            return _kline_response(bars, source, "fallback")
        if hit and now - hit[0] < KLINE_STALE_TTL:
            return _kline_response(hit[1], hit[2], "stale")
        until = datetime.fromtimestamp(ban_until / 1000).astimezone().strftime("%H:%M")
        return JSONResponse({
            "error": f"币安 K 线接口被限频，预计 {until} 恢复；备用源也不可用，请稍后重试",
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
            chunk = min(1500, remaining)
            params = {"symbol": symbol, "interval": fetch_interval, "limit": chunk}
            if end is not None:
                params["endTime"] = end
            data = None
            for attempt in range(3):
                try:
                    r = await client.get(f"{BINANCE_FAPI}/fapi/v1/klines", params=params)
                    r.raise_for_status()
                    data = r.json()
                    break
                except httpx.HTTPStatusError as exc:
                    code = exc.response.status_code
                    if code in (418, 429, 451):
                        ban = _binance_ban_until(exc.response.text)
                        if ban:
                            app.state.binance_ban_until = ban
                        raise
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
        cache[key] = (now, bars, "binance")
        return _kline_response(bars, "binance")

    # 上游失败或被限频：优先备用源
    fallback = await _fallback_klines(item, symbol, interval, limit)
    if fallback:
        fallback_bars, source = fallback
        cache[key] = (now, fallback_bars, source)
        return _kline_response(fallback_bars, source, "fallback")

    if hit and now - hit[0] < KLINE_STALE_TTL:
        return _kline_response(hit[1], hit[2], "stale")

    ban_until = int(getattr(app.state, "binance_ban_until", 0) or 0)
    if ban_until > now * 1000:
        until = datetime.fromtimestamp(ban_until / 1000).astimezone().strftime("%H:%M")
        msg = f"币安 K 线接口被限频，预计 {until} 恢复；备用源也不可用，请稍后重试"
    else:
        name = type(upstream_error).__name__ if upstream_error else "empty response"
        if isinstance(upstream_error, httpx.HTTPStatusError):
            name = f"HTTP {upstream_error.response.status_code}"
        msg = f"K 线数据源暂时不可用（{name}），已尝试备用源，请稍后重试"
    log.warning("K 线失败 %s %s: %s", symbol, interval, upstream_error)
    return JSONResponse({"error": msg, "ban_until": ban_until}, status_code=503)


@app.get("/api/futu-klines")
async def api_futu_klines(symbol: str, interval: str = "1d", limit: int = 3000):
    """富途历史 K 线（只读），转为 Binance 风格数组，支持分页拉取。"""
    store: SnapshotStore = app.state.store
    allowed = {it.symbol for it in store.config.items.values() if it.source == "futu"}
    if symbol not in allowed:
        return JSONResponse({"error": "symbol not allowed"}, status_code=400)
    if interval not in FUTU_KTYPE and interval != "3m":
        return JSONResponse({"error": "invalid interval"}, status_code=400)
    limit = max(10, min(int(limit), 20000))
    now = time.time()
    key = ("futu", symbol, interval, limit)
    hit = app.state.kline_cache.get(key)
    if hit and now - hit[0] < KLINE_CACHE_TTL:
        return _kline_response(hit[1], hit[2], "hit")
    try:
        bars = await _fetch_futu_history(symbol, interval, limit)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except RuntimeError as exc:
        status = 503 if "credentials" in str(exc) else 502
        return JSONResponse({"error": f"futu: {exc}"}, status_code=status)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": f"futu upstream: {type(exc).__name__}"}, status_code=502)
    app.state.kline_cache[key] = (now, bars, "futu")
    return _kline_response(bars, "futu")


@app.get("/api/search")
async def api_search(q: str, limit: int = 12):
    """搜索币安官方 exchangeInfo + 富途官方 search-quote。"""
    query = (q or "").strip()
    limit = max(1, min(int(limit), 20))
    if not query:
        return JSONResponse({"q": query, "items": [], "errors": []})

    store: SnapshotStore = app.state.store
    tasks = [search_binance(app.state.http, query, limit)]
    labels = ["binance"]
    if app.state.futu_creds is not None:
        tasks.append(search_futu(app.state.http, app.state.futu_creds, query, limit))
        labels.append("futu")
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
            item["key"] = found.key if found else None
            items.append(item)
    return JSONResponse({"q": query, "items": items, "errors": errors})


_LOGO_CACHE: dict[str, tuple[bytes, str]] = {}


@app.get("/api/coin-info")
async def api_coin_info():
    """币种信息：市值 / 市值排名 / 24h成交额（来自币安资产接口，后端每 5 分钟刷新）。"""
    return JSONResponse({
        "updated": getattr(app.state, "coin_info_ts", 0),
        "items": getattr(app.state, "coin_info", {}),
    })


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
    _LOGO_CACHE[base] = (r.content, ctype)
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
    _LOGO_STOCK_CACHE[ticker] = (r.content, ctype)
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
    _LOGO_TV_CACHE[slug] = (r.content, ctype)
    return Response(content=r.content, media_type=ctype,
                    headers={"Cache-Control": "max-age=86400"})


@app.get("/api/watchlist")
async def api_watchlist():
    store: SnapshotStore = app.state.store
    group = next((g for g in store.config.groups if g.id == "user:watchlist"), None)
    keys = list(group.keys) if group else []
    return JSONResponse({"entries": watchlist.load(), "keys": keys})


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
            universe = await binance_universe(app.state.http)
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
    elif source == "futu":
        code = str(payload.get("code") or "").upper().strip()
        if not re.fullmatch(r"US\.[A-Z0-9.]{1,20}", code):
            return JSONResponse({"error": "only US futu codes are supported"}, status_code=400)
        key = f"{code}.WATCH"
        item = DisplayItem(
            key=key, label=label or code, market="us",
            source="futu", symbol=code, tag="美股",
        )
        kind, value = "futu", code
        entry = {"code": code, "name": item.label,
                 "sec_type": str(payload.get("sec_type") or ""), "tag": "美股"}
    else:
        return JSONResponse({"error": "source must be binance or futu"}, status_code=400)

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

    watchlist.add(kind, entry)
    store.register_item(item)
    try:
        src_name = ("futu" if kind == "futu" else
                    "binance_futures" if item.source == "binance_futures" else
                    "binance_us_perps")
        src = next((s for s in app.state.sources
                    if getattr(s, "name", "") == src_name), None)
        added = await src.add_item(item) if src is not None else False
        if not added:
            raise RuntimeError("source 未接受该标的")
    except Exception as exc:  # noqa: BLE001
        store.remove_item(key)
        watchlist.remove(kind, value)
        try:
            if 'src' in locals() and src is not None:
                await src.remove_item(key)
        except Exception:  # noqa: BLE001
            pass
        log.warning("添加自选失败 %s: %s", key, exc)
        return JSONResponse({"error": f"source: {type(exc).__name__}"}, status_code=502)

    if item.market != "crypto":
        ticker = item.symbol[:-4] if kind == "binance" else item.symbol.replace("US.", "", 1)
        register_alias(ticker, item.label, str(payload.get("name") or ""))
        news_store = getattr(app.state, "news_store", None)
        if news_store is not None:
            _schedule_news_reindex(news_store)

    await _broadcast_watchlist(store)
    return JSONResponse({"ok": True, "key": key, "in_watchlist": True,
                         "item": {"key": key, "label": item.label,
                                  "symbol": item.symbol, "source": item.source}})


@app.delete("/api/watchlist")
async def api_watchlist_remove(key: str):
    """移除自选：*.WATCH 会停订阅；内置 key 只从自选分组移除。"""
    store: SnapshotStore = app.state.store
    if not store.is_watchlisted(key) and not key.endswith(".WATCH"):
        return JSONResponse({"error": "不在自选中"}, status_code=404)

    if not key.endswith(".WATCH"):
        watchlist.remove_ref(key)
        store.unregister_watch_ref(key)
        await _broadcast_watchlist(store)
        return JSONResponse({"ok": True, "key": key, "ref": True})

    item = store.config.items.get(key)
    if item is None:
        return JSONResponse({"error": "not found"}, status_code=404)

    if item.source in ("binance_tradifi", "binance_futures"):
        kind = "binance"
        value = item.symbol[:-4] if item.symbol.endswith("USDT") else item.symbol
        src_name = "binance_futures" if item.source == "binance_futures" else "binance_us_perps"
    else:
        kind = "futu"
        value = item.symbol
        src_name = "futu"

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
            "title": "Tboard Telegram 推送测试",
            "summary": "如果你看到这条消息，说明 1ms + EquationNews 的实时资讯转发已接通。",
            "sentiment": "neutral",
            "importance": 2,
            "symbols": ["BTCUSDT"],
            "source": {"name": "Tboard"},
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


@app.get("/api/news")
async def api_news(symbol: str, days: int = 200, limit: int = 200,
                   offset: int = 0, q: str | None = None):
    """某只美股近 N 天资讯（来自本地 SQLite，只读）。"""
    store = getattr(app.state, "news_store", None)
    if store is None:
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


@app.get("/api/news/status")
async def api_news_status():
    collector = getattr(app.state, "news_collector", None)
    store = getattr(app.state, "news_store", None)
    if collector is None or store is None:
        return JSONResponse({"error": "news service unavailable"}, status_code=503)
    return JSONResponse(collector.status())


@app.get("/healthz")
async def healthz():
    store: SnapshotStore = app.state.store
    snap = store.snapshot()
    srcs = list(snap["sources"].values())
    healthy = all(s["connected"] for s in srcs) if srcs else False
    return JSONResponse({
        "status": "ok" if healthy else "degraded",
        "server_ts": snap["server_ts"],
        "sources": srcs,
        "tick_count": len(snap["ticks"]),
    })


@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    store: SnapshotStore = app.state.store
    try:
        await websocket.send_json(store.meta())
        await websocket.send_json(store.snapshot())
        live_news = getattr(app.state, "live_news", None)
        if live_news is not None:
            await websocket.send_json(live_news.snapshot())
        eqn_news = getattr(app.state, "eqn_news", None)
        if eqn_news is not None:
            await websocket.send_json(eqn_news.snapshot())
        while True:
            # 客户端目前不发送业务消息；保持连接直到断开
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:  # noqa: BLE001
        manager.disconnect(websocket)
