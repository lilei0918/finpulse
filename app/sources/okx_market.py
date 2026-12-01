"""OKX 加密永续备用行情源。

平时不启动（`manual_only`），由 `app.failover` 在币安行情不可用时拉起、
币安恢复后停掉；这样不会为了一个备用源常驻占用带宽。
使用 REST 批量 tickers，按 2 秒轮询；TradFi 标的不在 OKX 覆盖范围内。
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Optional

import httpx

from ..models import QUALITY_REALTIME, SESSION_247, SourceStatus, Tick
from .base import DataSource, EmitFn, now_ms

log = logging.getLogger(__name__)

BASE = "https://www.okx.com"
SWAP_TICKERS = "/api/v5/market/tickers"
POLL_SECONDS = 2.0


def inst_id(symbol: str) -> str:
    base = symbol[:-4] if symbol.endswith("USDT") else symbol
    return f"{base}-USDT-SWAP"


class OkxMarketSource(DataSource):
    name = "okx"
    manual_only = True

    def __init__(self, items, status_cb):
        self.status_cb = status_cb
        self._emit: Optional[EmitFn] = None
        self._client: Optional[httpx.AsyncClient] = None
        self._task: Optional[asyncio.Task] = None
        self._connected = False
        self._last_msg: Optional[int] = None
        self._latency: Optional[int] = None
        self._msg_count = 0
        self._bytes_received = 0
        self._errors = 0
        self._reconnects = 0
        self._detail = "stopped"
        self.sync_items(items)

    def sync_items(self, items) -> None:
        """按当前配置重建订阅表：备用源启动前自选可能已经变过。"""
        self.items = [
            it for it in items
            if it.market == "crypto" and it.source == "binance_futures"
        ]
        self.by_inst: dict[str, list] = {}
        for item in self.items:
            self.by_inst.setdefault(inst_id(item.symbol), []).append(item)

    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def status(self) -> SourceStatus:
        return SourceStatus(
            name=self.name,
            connected=self._connected,
            last_msg_ts=self._last_msg,
            error_count=self._errors,
            reconnects=self._reconnects,
            detail=self._detail,
            latency_ms=self._latency,
            msg_count=self._msg_count,
            bytes_received=self._bytes_received,
        )

    def _push(self) -> None:
        self.status_cb(self.status())

    async def start(self, emit: EmitFn) -> None:
        if self._task is not None and not self._task.done():
            return
        self._emit = emit
        self._client = httpx.AsyncClient(timeout=12)
        self._detail = "connecting"
        self._push()
        self._task = asyncio.create_task(self._run(), name="okx-market")
        log.info("[okx] 启动：%d 个品种", len(self.items))

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        self._connected = False
        self._detail = "stopped"
        self._push()

    async def _run(self) -> None:
        while True:
            try:
                assert self._client is not None
                req_start = now_ms()
                response = await self._client.get(
                    f"{BASE}{SWAP_TICKERS}", params={"instType": "SWAP"},
                )
                latency = now_ms() - req_start
                response.raise_for_status()
                payload = response.json()
                self._msg_count += 1
                self._bytes_received += len(response.content)
                if str(payload.get("code")) != "0":
                    raise RuntimeError(str(payload.get("msg") or payload.get("code")))
                rows = payload.get("data") or []
                now = now_ms()
                emitted = 0
                for row in rows:
                    items = self.by_inst.get(str(row.get("instId") or ""))
                    if not items or self._emit is None:
                        continue
                    try:
                        price = float(row["last"])
                        open24 = float(row.get("open24h") or 0)
                        volume = float(row.get("volCcy24h") or 0)
                        ts = int(row.get("ts") or now)
                    except (KeyError, TypeError, ValueError):
                        continue
                    change = (price / open24 - 1) * 100 if open24 > 0 else None
                    turnover = volume * price if volume > 0 else None
                    for item in items:
                        self._emit(Tick(
                            key=item.key, source=self.name, symbol=item.symbol,
                            market=item.market, price=price, change_pct=change,
                            quality=QUALITY_REALTIME, session=SESSION_247,
                            ts_exchange=ts,
                            extra={"turnover": turnover, "okx_inst": row.get("instId")},
                        ))
                        emitted += 1
                if emitted:
                    self._connected = True
                    self._last_msg = now
                    self._latency = latency
                    self._detail = f"swap:{len(self.by_inst)} symbols"
                else:
                    self._connected = False
                    self._detail = "no matching swap tickers"
                self._push()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self._connected = False
                self._reconnects += 1
                self._errors += 1
                self._detail = f"error:{type(exc).__name__}"
                log.warning("[okx] 行情轮询失败: %s", exc)
                self._push()
            await asyncio.sleep(POLL_SECONDS)
