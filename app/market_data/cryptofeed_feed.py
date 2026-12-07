"""Cryptofeed realtime adapter (optional, isolated from the event loop).

Cryptofeed owns its own asyncio loop/thread.  Callbacks are rebound to the
FinPulse loop with ``call_soon_threadsafe`` so market-data ingestion never
blocks FastAPI request handling.

Cryptofeed's ``open_interest`` channel polls exchange REST endpoints.  It is
therefore *not* an exchange-native OI WebSocket stream and must be included in
the same REST budget as CCXT.  This adapter does not subscribe to OI unless the
caller explicitly opts in.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)


class CryptofeedUnavailable(RuntimeError):
    pass


@dataclass
class RealtimeStats:
    connected: bool = False
    last_msg_ts: Optional[int] = None
    messages: int = 0
    errors: int = 0
    reconnects: int = 0
    detail: str = "stopped"
    channels: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"connected": self.connected, "last_msg_ts": self.last_msg_ts,
                "messages": self.messages, "errors": self.errors,
                "reconnects": self.reconnects, "detail": self.detail,
                "channels": self.channels}


class CryptofeedRealtime:
    """One FeedHandler thread for the configured exchange subscriptions."""

    def __init__(self, *, exchange: str, symbols: list[str],
                 channels: Optional[list[str]] = None,
                 loop: Optional[asyncio.AbstractEventLoop] = None,
                 on_event: Optional[Callable[[dict], None]] = None) -> None:
        self.exchange = exchange
        self.symbols = list(symbols)
        self.channels = channels or ["trades", "candles"]
        self.loop = loop
        self.on_event = on_event
        self.stats = RealtimeStats(channels=list(self.channels))
        self._handler: Any = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def _emit(self, payload: dict) -> None:
        payload.setdefault("received_at", int(time.time() * 1000))
        self.stats.messages += 1
        self.stats.last_msg_ts = payload["received_at"]
        callback = self.on_event
        if callback is None:
            return
        if self.loop is not None and self.loop.is_running():
            self.loop.call_soon_threadsafe(callback, payload)
        else:
            callback(payload)

    def _normalise(self, kind: str, data: Any) -> dict:
        """Convert cryptofeed callback objects into provenance-rich payloads."""
        def attr(*names):
            for name in names:
                value = getattr(data, name, None)
                if value is not None:
                    return value
            return None

        payload = {"type": kind, "exchange": self.exchange,
                   "symbol": attr("symbol", "pair"), "raw_type": type(data).__name__}
        if kind == "trade":
            payload.update({
                "ts": int((attr("timestamp") or time.time()) * 1000),
                "price": attr("price"), "amount": attr("amount"),
                "side": attr("side"), "id": attr("id"),
                "source": f"cryptofeed:{self.exchange}",
            })
        elif kind == "candle":
            payload.update({
                "ts": int((attr("start") or attr("timestamp") or time.time()) * 1000),
                "open": attr("open"), "high": attr("high"), "low": attr("low"),
                "close": attr("close"), "volume": attr("volume"),
                "closed": bool(attr("closed") if attr("closed") is not None else True),
                "source": f"cryptofeed:{self.exchange}",
            })
        elif kind == "funding":
            payload.update({
                "ts": int((attr("timestamp") or time.time()) * 1000),
                "rate": attr("rate"), "mark_price": attr("mark_price"),
                "source": f"cryptofeed:{self.exchange}",
            })
        else:
            payload["data"] = str(data)
        return payload

    def _run(self) -> None:
        try:
            from cryptofeed import FeedHandler  # type: ignore
            from cryptofeed.defines import CANDLES, FUNDING, TRADES, L2_BOOK  # type: ignore
            from cryptofeed.exchanges import Binance, BinanceFutures, OKX  # type: ignore
        except Exception as exc:  # pragma: no cover
            self.stats.errors += 1
            self.stats.detail = f"cryptofeed unavailable: {exc}"
            return
        factory = {"binance": Binance, "binanceusdm": BinanceFutures, "okx": OKX}.get(self.exchange)
        if factory is None:
            self.stats.errors += 1
            self.stats.detail = f"unsupported cryptofeed exchange: {self.exchange}"
            return
        channel_map = {"trades": TRADES, "candles": CANDLES,
                       "funding": FUNDING, "l2_book": L2_BOOK}
        subs = {}
        callbacks = {}
        for channel in self.channels:
            if channel not in channel_map:
                continue
            subs[channel_map[channel]] = list(self.symbols)
            callbacks[channel_map[channel]] = (
                lambda *args, kind=channel: self._emit(
                    self._normalise(kind, args[0] if args else None))
            )
        if not subs:
            self.stats.detail = "no supported channels"
            return
        try:
            handler = FeedHandler()
            handler.add_feed(factory(subscription=subs, callbacks=callbacks))
            self._handler = handler
            self.stats.detail = f"subscribed {sum(len(v) for v in subs.values())} streams"
            handler.run(start_loop=False, install_signal_handlers=False)
            self.stats.connected = True
            while not self._stop.wait(1.0):
                pass
        except Exception as exc:  # noqa: BLE001
            self.stats.errors += 1
            self.stats.detail = f"{type(exc).__name__}: {exc}"
            log.warning("cryptofeed %s 失败: %s", self.exchange, exc)
        finally:
            self.stats.connected = False
            try:
                if self._handler is not None:
                    self._handler.stop()
            except Exception:  # noqa: BLE001
                pass

    async def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"cryptofeed-{self.exchange}",
                                        daemon=True)
        self._thread.start()
        self.stats.detail = "starting"

    async def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            await asyncio.to_thread(thread.join, 10)
        self._thread = None
        self.stats.connected = False
        self.stats.detail = "stopped"
