"""FastAPI 入口：装配数据源、内存快照、WebSocket 推送、/healthz。"""
from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import load_config
from .sources.binance_futures import BinanceFuturesSource
from .sources.binance_spot import BinanceSpotSource
from .sources.longbridge_quotes import LongbridgeSource
from .sources.proxy_sources import ProxySource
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
    futures.set_liquidation_cb(store.add_liquidation)
    proxy = ProxySource(items, store.update_status)
    spot = BinanceSpotSource(items, store.update_status)
    longbridge = LongbridgeSource(
        items, store.update_status,
        app_key=cfg.longbridge_app_key,
        app_secret=cfg.longbridge_app_secret,
        access_token=cfg.longbridge_access_token,
    )
    return [futures, proxy, spot, longbridge]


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

    for src in app.state.sources:
        try:
            await src.start(store.update_tick)
        except Exception as e:  # noqa: BLE001
            log.error("数据源 %s 启动失败（不影响其他源）: %s", src.name, e)

    log.info("已启动 %d 个数据源", len(app.state.sources))
    task = asyncio.create_task(_broadcaster(store), name="broadcaster")
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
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
    return FileResponse(str(STATIC_DIR / "index.html"))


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
