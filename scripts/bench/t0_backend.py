"""T0 后端启动器：把生产 app.main 的上游地址改写到本地 mock。

不修改 app/ 下的生产代码；只在测量进程内替换模块常量，并在 FastAPI 上
挂两个仅用于测量的路由：

    POST /__bench/start   启动事件循环延迟采样
    POST /__bench/reset   清空采样
    GET  /__bench         返回采样原始值

启动：
    T0_MOCK_BASE=http://127.0.0.1:19001 \
    T0_MOCK_WS=ws://127.0.0.1:19001 \
    FINPULSE_RESOURCE_DIR=/tmp/... \
    .venv/bin/python -m scripts.bench.t0_backend --port 18765
"""
from __future__ import annotations

import argparse
import asyncio
import os
import time
from collections import deque

import uvicorn

MOCK_BASE = os.environ.get("T0_MOCK_BASE", "http://127.0.0.1:19001").rstrip("/")
MOCK_WS = os.environ.get("T0_MOCK_WS", "ws://127.0.0.1:19001").rstrip("/")

# 先导入生产模块，再替换全局常量。所有数据源在 start()/请求时才读取这些常量。
from app import main as app_main  # noqa: E402

app_main.BINANCE_FAPI = MOCK_BASE
app_main.BINANCE_VISION = MOCK_BASE

from app.news import feeds as news_feeds  # noqa: E402
from app.news import store as news_store_mod  # noqa: E402
from app.sources import binance_futures as futures_mod  # noqa: E402
from app.sources import binance_spot as spot_mod  # noqa: E402
from app.sources import futures_klines as fklines_mod  # noqa: E402
from app.sources import stock_cn as stock_cn_mod  # noqa: E402
from app.sources import stock_global as stock_global_mod  # noqa: E402
from app import live_news as live_news_mod  # noqa: E402

futures_mod.REST_BASE = MOCK_BASE
futures_mod.WS_MARKET = f"{MOCK_WS}/market/stream"
futures_mod.WS_PUBLIC = f"{MOCK_WS}/public/stream"
spot_mod.SPOT_REST = MOCK_BASE
spot_mod.WS_SPOT = f"{MOCK_WS}/stream"
fklines_mod.ARCHIVE = f"{MOCK_BASE}/data/futures/um"
# futures_klines 用 from .binance_futures import WS_MARKET 单独拷贝了常量，
# 只改 binance_futures 模块不会影响图表 feed；必须同时替换实际使用的地址。
fklines_mod.WS_MARKET = futures_mod.WS_MARKET
live_news_mod.API_BASE = MOCK_BASE
live_news_mod.WS_URL = f"{MOCK_WS}/v1/ws"
live_news_mod.EQN_API = f"{MOCK_BASE}/public/v1"
live_news_mod.EQN_WS = f"{MOCK_WS}/public/ws"

# A股/美股/港股现货源在 T0 不参与测量，避免真实网络抖动污染四图基线。
async def _no_stock_quotes(*args, **kwargs):
    return {}

stock_cn_mod.fetch_quotes = _no_stock_quotes
stock_global_mod.fetch_quotes = _no_stock_quotes

# OKX K线在 T0 归档夹具下不访问真实上游，直接走本地 mock 归档。
async def _no_okx_klines(*args, **kwargs):
    return []

app_main.fetch_okx_klines = _no_okx_klines


async def _idle_task(self) -> None:
    """T0 只测行情与图表；实时资讯 WS 在 T2 不测，避免 ws:// 的 ssl 参数噪音。"""
    return


live_news_mod.EqnNews._run = _idle_task
live_news_mod.EqnNews._poll = _idle_task

_orig_eqn_start = live_news_mod.EqnNews.start
_orig_one_start = live_news_mod.OneMsNews.start


async def _timed_eqn_start(self) -> None:
    await _orig_eqn_start(self)
    app_main.app.state.eqn_started_epoch = time.time()


async def _timed_one_start(self) -> None:
    await _orig_one_start(self)
    app_main.app.state.one_started_epoch = time.time()


live_news_mod.EqnNews.start = _timed_eqn_start
live_news_mod.OneMsNews.start = _timed_one_start

# 资讯采集只使用本地空 RSS，避免基线测量受真实网络影响。
news_feeds.FEEDS = (
    news_feeds.Feed("mock-rss", "Mock RSS", "markets", "en", MOCK_BASE + "/rss"),
)
# 不导入宿主机的 newsboard 历史缓存。
news_store_mod.LEGACY_CACHES = ()

# T2 验收用：模拟归档导入/清理阻塞；只在测量进程内生效。
_import_delay = float(os.environ.get("T0_NEWS_IMPORT_DELAY", "0") or 0)
if _import_delay:
    _orig_import_archive = news_store_mod.NewsStore.import_archive

    def _delayed_import_archive(self, *args, **kwargs):
        time.sleep(_import_delay)
        return _orig_import_archive(self, *args, **kwargs)

    news_store_mod.NewsStore.import_archive = _delayed_import_archive


async def _noop_coin_info(app) -> None:
    app.state.coin_info = {}
    app.state.coin_info_ts = 0
    while True:
        await asyncio.sleep(3600)


app_main._coin_info_loop = _noop_coin_info


class LoopMonitor:
    def __init__(self, interval: float = 0.02) -> None:
        self.interval = interval
        self.samples: deque[float] = deque(maxlen=200_000)
        self.task: asyncio.Task | None = None

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        expected = loop.time() + self.interval
        while True:
            await asyncio.sleep(max(0.0, expected - loop.time()))
            now = loop.time()
            delay_ms = max(0.0, (now - expected) * 1000.0)
            self.samples.append(delay_ms)
            expected += self.interval
            if expected < now:
                expected = now + self.interval

    def start(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run(), name="t0-loop-monitor")

    def reset(self) -> None:
        self.samples.clear()


monitor = LoopMonitor()


@app_main.app.post("/__bench/start")
async def bench_start():
    monitor.start()
    return {"ok": True, "interval_ms": monitor.interval * 1000}


@app_main.app.post("/__bench/reset")
async def bench_reset():
    monitor.reset()
    return {"ok": True}


@app_main.app.get("/__bench/news")
async def bench_news():
    eqn = getattr(app_main.app.state, "eqn_news", None)
    one = getattr(app_main.app.state, "live_news", None)
    return {
        "news_ready": bool(getattr(app_main.app.state, "news_ready", False)),
        "news_ready_epoch": getattr(app_main.app.state, "news_ready_epoch", None),
        "news_store": getattr(app_main.app.state, "news_store", None) is not None,
        "collector": getattr(app_main.app.state, "news_collector", None) is not None,
        "one_started_epoch": getattr(app_main.app.state, "one_started_epoch", None),
        "eqn_started_epoch": getattr(app_main.app.state, "eqn_started_epoch", None),
        "one_error": getattr(one, "last_error", None),
        "eqn_error": getattr(eqn, "last_error", None),
        "one_items": len(getattr(one, "items", []) or []) if one is not None else None,
        "eqn_items": len(getattr(eqn, "items", []) or []) if eqn is not None else None,
        "server_ts": time.time(),
    }


@app_main.app.get("/__bench")
async def bench_get():
    values = list(monitor.samples)
    return {
        "started": monitor.task is not None and not monitor.task.done(),
        "interval_ms": monitor.interval * 1000,
        "count": len(values),
        "samples": values,
        "server_ts": time.time(),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--log-level", default="warning")
    args = parser.parse_args()
    uvicorn.run(app_main.app, host=args.host, port=args.port,
                log_level=args.log_level, access_log=False)


if __name__ == "__main__":
    main()
