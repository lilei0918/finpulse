"""Private exchange WebSocket streams via CCXT Pro.

These streams are an acceleration/notification layer; REST reconciliation remains
the source of truth and must be able to repair missed events.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable, Optional

import ccxt.pro as ccxtpro

from .adapters.ccxt_adapter import CcxtAdapter

log = logging.getLogger(__name__)

OrderCallback = Callable[[str, dict], Awaitable[None]]
PositionCallback = Callable[[str, list[dict]], Awaitable[None]]


def make_pro_client(adapter: CcxtAdapter):
    creds = adapter.credentials
    config = {
        "apiKey": creds.get("api_key", ""),
        "secret": creds.get("secret", ""),
        "enableRateLimit": True,
        "options": {"defaultType": "swap", "warnOnFetchOpenOrdersWithoutSymbol": False},
    }
    if adapter.exchange == "okx":
        config["password"] = creds.get("passphrase", "")
        client = ccxtpro.okx(config)
        if adapter.mode in ("demo", "testnet"):
            client.set_sandbox_mode(True)
        # OKX retires wss :8443; use :443 for both public and private streams.
        ws_url = (client.urls.get("api") or {}).get("ws")
        if ws_url:
            client.urls["api"]["ws"] = str(ws_url).replace(":8443", ":443")
        return client
    if adapter.exchange in ("binance", "binanceusdm"):
        client = ccxtpro.binanceusdm(config)
        if adapter.mode == "demo":
            client.enable_demo_trading(True)
            # ccxt.pro 只把**现货** WS 换到 demo 域名，合约 WS 仍指老 testnet
            # （wss://fstream.binancefuture.com/ws）。demo 密钥在 testnet 上认证必然失败，
            # 结果就是私有流无限重连、订单状态只能靠轮询。
            # 官方 Demo Mode 的 U 本位流地址：wss://demo-fstream.binance.com
            ws = client.urls.setdefault("api", {}).setdefault("ws", {})
            ws["future"] = "wss://demo-fstream.binance.com/ws"
        elif adapter.mode == "testnet":
            client.set_sandbox_mode(True)
        return client
    raise ValueError(f"unsupported stream exchange: {adapter.exchange}")


class PrivateOrderStream:
    def __init__(self, adapter: CcxtAdapter, on_order: OrderCallback,
                 on_positions: Optional[PositionCallback] = None) -> None:
        self.adapter = adapter
        self.on_order = on_order
        self.on_positions = on_positions
        self.client = make_pro_client(adapter)
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()
        self._ready = asyncio.Event()
        self._order_ready = asyncio.Event()
        self._positions_ready = asyncio.Event()
        self.status = {"connected": False, "orders": 0, "position_updates": 0,
                       "orders_connected": False, "positions_connected": False,
                       "errors": 0, "reconnects": 0, "last_error": "",
                       "last_message_ms": None}

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop.clear()
        self._ready.clear()
        self._order_ready.clear()
        self._positions_ready.clear()
        self._task = asyncio.create_task(self._run(), name=f"private-{self.adapter.account_id}")

    async def stop(self) -> None:
        self._stop.set()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.status["connected"] = False
        await self.client.close()

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await self.client.load_markets()
                async with asyncio.TaskGroup() as group:
                    group.create_task(self._watch_orders())
                    if self.on_positions is not None:
                        group.create_task(self._watch_positions())
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.status["errors"] += 1
                self.status["connected"] = False
                self.status["orders_connected"] = False
                self.status["positions_connected"] = False
                self.status["reconnects"] += 1
                self.status["last_error"] = type(exc).__name__
                log.warning("[%s] private stream 重连: %s", self.adapter.account_id, exc)
                await asyncio.sleep(2)

    async def wait_ready(self, timeout: float = 10.0) -> bool:
        """Wait for a real private payload.

        Position snapshots are the reliable keepalive on OKX (an empty order
        book may legitimately produce no order event), so require positions
        when that subscription is enabled and fall back to orders otherwise.
        Both channel states remain exposed in ``status``.
        """
        event = self._positions_ready if self.on_positions is not None else self._order_ready
        try:
            await asyncio.wait_for(event.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    def _received(self, channel: str) -> None:
        self.status["last_message_ms"] = int(time.time() * 1000)
        if channel == "orders":
            self.status["orders_connected"] = True
            self._order_ready.set()
        elif channel == "positions":
            self.status["positions_connected"] = True
            self._positions_ready.set()
        self.status["connected"] = (self.status["orders_connected"]
                                    or self.status["positions_connected"])
        if self.status["connected"]:
            self._ready.set()

    async def _watch_orders(self) -> None:
        while not self._stop.is_set():
            orders = await self.client.watch_orders()
            self._received("orders")
            for raw in orders or []:
                try:
                    await self.on_order(self.adapter.account_id, raw)
                    self.status["orders"] += 1
                except Exception as exc:  # noqa: BLE001
                    self.status["errors"] += 1
                    self.status["last_error"] = f"order callback: {exc}"
                    log.warning("private order callback failed: %s", exc)

    async def _watch_positions(self) -> None:
        while not self._stop.is_set():
            positions = await self.client.watch_positions()
            self._received("positions")
            try:
                await self.on_positions(self.adapter.account_id, positions or [])
                self.status["position_updates"] += 1
            except Exception as exc:  # noqa: BLE001
                self.status["errors"] += 1
                self.status["last_error"] = f"position callback: {exc}"
