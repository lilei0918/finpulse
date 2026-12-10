"""Binance 现货数据源：为加密永续计算基差提供现货价。

现货 WS 未做 /public /market 路由拆分，使用 wss://stream.binance.com:9443/stream。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

import httpx

from ..models import QUALITY_REALTIME, SESSION_247, SourceStatus, Tick
from .base import DataSource, EmitFn, now_ms
from .binance_ws import BinanceWSConnection, StatusAggregator

log = logging.getLogger(__name__)

SPOT_REST = "https://data-api.binance.vision"
WS_SPOT = "wss://data-stream.binance.vision/stream"


class BinanceSpotSource(DataSource):
    name = "binance_spot"

    def __init__(self, items, status_cb, gateway=None):
        self.gateway = gateway
        self.items = [it for it in items if it.source == "binance_spot"]
        self.by_symbol = {it.symbol: it for it in self.items}
        self.status_cb = status_cb
        self.agg = StatusAggregator(self.name, status_cb)
        self._emit: Optional[EmitFn] = None
        self._task: Optional[asyncio.Task] = None
        self._conn: Optional[BinanceWSConnection] = None
        self._client: Optional[httpx.AsyncClient] = None

    async def start(self, emit: EmitFn) -> None:
        self._emit = emit
        self._client = httpx.AsyncClient(timeout=15)
        self.agg.push_status(force=True)
        symbols = list(self.by_symbol.keys())
        if not symbols:
            return
        streams = [f"{s.lower()}@aggTrade" for s in symbols]
        state = self.agg.add_conn("spot")
        self._conn = BinanceWSConnection(
            "spot", WS_SPOT, streams, self._on_trade, state,
            # 只有 @aggTrade：冷门标的可能长时间无成交，阈值给宽一些，
            # 避免把"没人交易"误判成"连接死了"。
            silence_timeout_s=180,
            on_state_change=self.agg.push_status,
        )
        await self._conn.start()
        self._task = asyncio.create_task(self._poll_price())
        log.info("[%s] 启动：%d 个现货符号", self.name, len(symbols))

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        if self._conn:
            await self._conn.stop()
            self._conn = None
        if self._client:
            await self._client.aclose()

    def status(self) -> SourceStatus:
        conns = self.agg.conns
        connected = bool(conns) and all(c.connected for c in conns.values())
        last = [c.last_msg_ts for c in conns.values() if c.last_msg_ts]
        return SourceStatus(
            name=self.name,
            connected=connected,
            last_msg_ts=max(last) if last else None,
            error_count=sum(c.error_count for c in conns.values()),
            reconnects=sum(c.reconnects for c in conns.values()),
            detail=" ".join(f"{k}:{'up' if v.connected else 'down'}" for k, v in conns.items()),
        )

    async def _on_trade(self, data: dict) -> None:
        if data.get("e") != "aggTrade" or self._emit is None:
            return
        symbol = data.get("s")
        item = self.by_symbol.get(symbol)
        if item is None:
            return
        try:
            price = float(data["p"])
        except (KeyError, ValueError):
            return
        self._emit(Tick(
            key=item.key, source=self.name, symbol=symbol, market=item.market,
            price=price, quality=QUALITY_REALTIME, session=SESSION_247,
            ts_exchange=int(data.get("E", now_ms())),
        ))

    async def _poll_price(self) -> None:
        symbols = list(self.by_symbol.keys())
        while True:
            try:
                assert self._client is not None
                for sym in symbols:
                    if self.gateway is not None:
                        d = await self.gateway.json(
                            f"{SPOT_REST}/api/v3/ticker/price", params={"symbol": sym},
                            scope="spot")
                    else:
                        r = await self._client.get(f"{SPOT_REST}/api/v3/ticker/price?symbol={sym}")
                        r.raise_for_status()
                        d = r.json()
                    item = self.by_symbol[sym]
                    if self._emit:
                        self._emit(Tick(
                            key=item.key, source=self.name, symbol=sym, market=item.market,
                            price=float(d["price"]), quality=QUALITY_REALTIME,
                            session=SESSION_247,
                        ))
                    await asyncio.sleep(0.2)
                self.agg.set_poll(True)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.agg.set_poll(False, f"spot:{type(e).__name__}")
                log.warning("[%s] 现货价格轮询异常: %s", self.name, e)
            await asyncio.sleep(10)
