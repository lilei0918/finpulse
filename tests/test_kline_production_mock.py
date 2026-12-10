"""生产调用链故障注入：真实 httpx + 网关 + 修复队列，对本地 Mock 服务。

不向币安发真实请求，不触发真实 IP 封禁。
覆盖：REST 429、空响应、部分数据、ZIP 404 后 REST 回填及组合恢复。
"""
from __future__ import annotations

import asyncio
import json
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.binance_gateway import BinanceRequestGateway
from app.binance_ratelimit import BinanceRateLimit
from app.kline_db import KlineStore
from app.kline_repair import KlineRepairQueue
from app.sources import futures_klines as fk
from app.sources.futures_klines import FeedCache, FuturesKlines

STEP_MS = {"1m": 60_000, "15m": 900_000}


def _rows(start: int, count: int, step: int) -> list[list]:
    out = []
    for i in range(count):
        ts = start + i * step
        px = 100.0 + i * 0.01
        out.append([ts, px, px + 1, px - 1, px + 0.5, 10.0,
                    ts + step - 1, 1000.0, 5, 4.0, 800.0, 0])
    return out


class _Handler(BaseHTTPRequestHandler):
    server_version = "MockBinance/1.0"

    def log_message(self, *_args):  # noqa: D401 - 静默测试日志
        return None

    def do_GET(self):  # noqa: N802
        parsed = urlsplit(self.path)
        state = self.server.state  # type: ignore[attr-defined]
        if parsed.path.endswith(".zip") or "/data/" in parsed.path:
            state["archive_calls"] += 1
            if state["archive_missing"]:
                self._send(404, b"not found", "text/plain")
                return
            self._send(200, b"", "application/zip")
            return
        if "/fapi/v1/klines" in parsed.path or "/api/v3/klines" in parsed.path:
            state["rest_calls"] += 1
            script = state["script"]
            mode = script.pop(0) if script else "ok"
            query = parse_qs(parsed.query)
            interval = (query.get("interval") or ["15m"])[0]
            step = STEP_MS.get(interval, 900_000)
            start = int((query.get("startTime") or ["0"])[0])
            end = int((query.get("endTime") or [str(start)])[0])
            limit = int((query.get("limit") or ["1"])[0])
            if mode == "429":
                self._send(429, b"rate limited", "text/plain",
                           headers={"Retry-After": "0.02"})
                return
            if mode == "empty":
                self._send(200, b"[]", "application/json")
                return
            count = max(1, (end - start) // step + 1)
            count = min(limit, count)
            if mode == "partial":
                count = max(1, count // 2)
            payload = json.dumps(_rows(start, count, step)).encode()
            self._send(200, payload, "application/json")
            return
        self._send(404, b"unknown", "text/plain")

    def _send(self, code: int, body: bytes, content_type: str,
              headers: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)


class MockBinance:
    def __init__(self, script: list[str] | None = None,
                 archive_missing: bool = True):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.state = {  # type: ignore[attr-defined]
            "script": list(script or []),
            "archive_missing": archive_missing,
            "rest_calls": 0,
            "archive_calls": 0,
        }
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    @property
    def state(self) -> dict:
        return self.server.state  # type: ignore[attr-defined]

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def _wire(db: KlineStore, base: str, limiter: BinanceRateLimit,
          gateway: BinanceRequestGateway, queue: KlineRepairQueue) -> FuturesKlines:
    klines = FuturesKlines(
        gateway.client, fapi_base=base, rest_fill=True,
        limiter=limiter, gateway=gateway, kline_db=db, repair=queue,
    )

    async def fetch(symbol, market, interval, start_ts, end_ts):
        return await klines.fetch_repair_range(
            symbol, interval, start_ts, end_ts, market=market)

    async def verify(symbol, market, interval, start_ts, end_ts):
        return await klines.missing_in_range(
            symbol, interval, start_ts, end_ts, market=market)

    queue.set_fetcher(fetch)
    queue.set_verifier(verify)
    return klines


@pytest.mark.asyncio
async def test_rest_429_empty_partial_then_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr("app.kline_repair.BACKOFF_BASE_S", 0.02)
    monkeypatch.setattr("app.kline_repair.BACKOFF_MAX_S", 0.05)
    base_ts = 1_767_571_200_000
    script = ["429", "empty", "partial", "ok"]
    with MockBinance(script) as mock:
        db = KlineStore(path=tmp_path / "kline.db")
        limiter = BinanceRateLimit(weight_limit=1000)
        async with httpx.AsyncClient(timeout=5) as client:
            gateway = BinanceRequestGateway(
                client, limits={"futures": 1000}, concurrency=1)
            queue = KlineRepairQueue(db, limiter, poll_interval=0.01,
                                 backoff_base_s=0.0, backoff_max_s=0.0)
            klines = _wire(db, mock.base, limiter, gateway, queue)
            queue.enqueue("BTCUSDT", "15m", base_ts, base_ts + 7 * 900_000,
                          reason="integrity", priority=1)
            await queue.start()
            for _ in range(300):
                if db.missing_in_range(
                        "BTCUSDT", "15m", base_ts, base_ts + 7 * 900_000) == 0:
                    break
                await asyncio.sleep(0.02)
            await queue.stop()
            await gateway.close()
        assert db.missing_in_range(
            "BTCUSDT", "15m", base_ts, base_ts + 7 * 900_000) == 0
        assert queue.stats["partial"] >= 1
        assert queue.stats["failed"] >= 1  # 429 首次失败
        assert mock.state["rest_calls"] >= 3
        assert (limiter.state.ban_until_ms == 0) or (not limiter.is_banned())
        db.close()


@pytest.mark.asyncio
async def test_archive_zip_404_falls_back_to_rest_through_gateway(tmp_path, monkeypatch):
    base_ts = 1_767_571_200_000
    with MockBinance(script=[]) as mock:
        monkeypatch.setattr(fk, "ARCHIVE", f"{mock.base}/data/futures/um")
        db = KlineStore(path=tmp_path / "kline.db")
        limiter = BinanceRateLimit(weight_limit=1000)
        async with httpx.AsyncClient(timeout=5) as client:
            gateway = BinanceRequestGateway(
                client, limits={"futures": 1000}, concurrency=1)
            queue = KlineRepairQueue(db, limiter, poll_interval=0.01,
                                 backoff_base_s=0.0, backoff_max_s=0.0)
            klines = _wire(db, mock.base, limiter, gateway, queue)
            cache = FeedCache()
            rows = await klines.history(
                "BTCUSDT", "1m", cache, today=date(2026, 1, 5))
            await gateway.close()
        assert rows, "ZIP 全部 404 时必须由 REST 回填"
        assert mock.state["archive_calls"] >= 1
        assert mock.state["rest_calls"] >= 1
        # 回填数据已写入本地库，后续可直接本地优先。
        db.flush()
        stored = db.load_bars("BTCUSDT", "1m")
        assert stored
        db.close()
