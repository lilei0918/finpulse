"""FastAPI 入口：装配数据源、内存快照、WebSocket 推送、/healthz。"""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import load_config
from .futu_auth import API_HOST, FutuCredentials
from .news import NewsCollector, NewsStore
from .news.symbols import normalize_symbol
from .sources.binance_futures import BinanceFuturesSource, BinanceUsPerpsSource
from .sources.binance_spot import BinanceSpotSource
from .sources.futu_quotes import FutuSource
from .store import SnapshotStore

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
BINANCE_FAPI = "https://fapi.binance.com"
KL_INTERVALS = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w", "1M"}
# 富途 ktype：1=1m, 6=5m, 7=15m, 9=60m, 15=240m, 2=日, 3=周, 4=月
FUTU_KTYPE = {"1m": 1, "5m": 6, "15m": 7, "1h": 9, "4h": 15, "1d": 2, "1w": 3, "1M": 4}


class ConnectionManager:
    def __init__(self) -> None:
        self.active: set[WebSocket] = set()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.active.discard(ws)

    async def broadcast(self, payload: dict) -> None:
        dead = []
        for ws in list(self.active):
            try:
                await ws.send_json(payload)
            except Exception:  # noqa: BLE001
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


manager = ConnectionManager()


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
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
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


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "futures.html"))


@app.get("/futures")
async def futures_page():
    return FileResponse(str(STATIC_DIR / "futures.html"))


@app.get("/api/klines")
async def api_klines(symbol: str, interval: str = "1m", limit: int = 1500):
    """代理 Binance USDⓈ-M K 线（只读），分页拉取以支持全历史。

    limit 为返回总根数上限（≤20000）；从最新往前按 1500/页回溯，
    直到取满或没有更早数据。仅允许已配置的标的。
    """
    store: SnapshotStore = app.state.store
    allowed = {it.symbol for it in store.config.items.values()}
    if symbol not in allowed:
        return JSONResponse({"error": "symbol not allowed"}, status_code=400)
    if interval not in KL_INTERVALS:
        return JSONResponse({"error": "invalid interval"}, status_code=400)
    limit = max(10, min(int(limit), 20000))

    client = app.state.http
    bars: list = []
    end: int | None = None
    remaining = limit
    try:
        while remaining > 0:
            chunk = min(1500, remaining)
            params = {"symbol": symbol, "interval": interval, "limit": chunk}
            if end is not None:
                params["endTime"] = end
            data = None
            for attempt in range(3):
                try:
                    r = await client.get(f"{BINANCE_FAPI}/fapi/v1/klines", params=params)
                    r.raise_for_status()
                    data = r.json()
                    break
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
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"error": f"upstream: {type(e).__name__}"}, status_code=502)
    return JSONResponse(bars)


@app.get("/api/futu-klines")
async def api_futu_klines(symbol: str, interval: str = "1d", limit: int = 3000):
    """富途历史 K 线（只读），转为 Binance 风格数组，支持分页拉取。

    仅允许已配置的富途标的。分钟级 extended_time=1（含盘前盘后）。
    """
    store: SnapshotStore = app.state.store
    allowed = {it.symbol for it in store.config.items.values() if it.source == "futu"}
    if symbol not in allowed:
        return JSONResponse({"error": "symbol not allowed"}, status_code=400)
    ktype = FUTU_KTYPE.get(interval)
    if ktype is None:
        return JSONResponse({"error": "invalid interval"}, status_code=400)
    limit = max(10, min(int(limit), 20000))
    creds = app.state.futu_creds
    if creds is None:
        return JSONResponse({"error": "futu credentials unavailable"}, status_code=503)

    client = app.state.http
    path = f"/api/v1.0/quote/{symbol}/history-kline"
    # 用标的市场时区的"明天"作为截止，避免未来空分钟
    end = (datetime.now(ZoneInfo("America/New_York")) + timedelta(days=1)).strftime("%Y-%m-%d")
    # 常规交易时段（extended_time=0）：避免盘前/盘后/未来空分钟产生 0 值
    extended = 0

    bars: list = []
    remaining = limit
    token = None
    next_time = None
    first = True
    try:
        while remaining > 0:
            params = {"ktype": ktype, "autype": 1, "num": 370, "extended_time": extended}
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
                return JSONResponse(
                    {"error": f"futu ret_code={d.get('ret_code')} {d.get('ret_msg')}"},
                    status_code=502,
                )
            data = d.get("data") or {}
            page = data.get("kline_list") or []
            if not page:
                break
            prec = int(data.get("volume_precision") or 0)
            mapped = []
            for k in page:
                o = k.get("open")
                h = k.get("high")
                l = k.get("low")
                c = k.get("close")
                if o in (None, 0) or c in (None, 0):
                    continue  # 盘前/盘后/无成交的空分钟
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
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"error": f"upstream: {type(e).__name__}"}, status_code=502)
    return JSONResponse(bars)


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
        while True:
            # 客户端目前不发送业务消息；保持连接直到断开
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:  # noqa: BLE001
        manager.disconnect(websocket)
