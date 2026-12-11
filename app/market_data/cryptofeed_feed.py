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
import os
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

    @staticmethod
    def cryptofeed_symbol(exchange: str, symbol: str) -> str:
        """Map CCXT/config symbols to Cryptofeed's exchange convention."""
        text = str(symbol or "").strip()
        if "-" in text and "/" not in text:
            return text
        if "/" in text:
            base, rest = text.split("/", 1)
            quote = rest.split(":", 1)[0]
        else:
            upper = text.upper()
            quote = next((q for q in ("USDT", "USDC", "BUSD", "FDUSD", "BTC", "ETH")
                          if upper.endswith(q) and len(upper) > len(q)), "USDT")
            base = upper[:-len(quote)] if upper.endswith(quote) else upper
        if exchange == "binanceusdm":
            return f"{base}-{quote}-PERP"
        if exchange == "okx":
            return f"{base}-{quote}-SWAP"
        return f"{base}-{quote}"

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
        self._symbol_map = {
            self.cryptofeed_symbol(exchange, symbol): symbol for symbol in self.symbols
        }
        self._handler: Any = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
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

        raw_symbol = str(attr("symbol", "pair") or "")
        payload = {"type": kind, "exchange": self.exchange,
                   "symbol": self._symbol_map.get(raw_symbol, raw_symbol),
                   "cryptofeed_symbol": raw_symbol,
                   "raw_type": type(data).__name__}
        def number(value):
            try:
                return float(value) if value is not None else None
            except (TypeError, ValueError):
                return None
        if kind == "trade":
            payload.update({
                "ts": int((attr("timestamp") or time.time()) * 1000),
                "price": number(attr("price")), "amount": number(attr("amount")),
                "side": str(attr("side")) if attr("side") is not None else None,
                "id": attr("id"),
                "source": f"cryptofeed:{self.exchange}",
            })
        elif kind == "candle":
            payload.update({
                "ts": int((attr("start") or attr("timestamp") or time.time()) * 1000),
                "open": number(attr("open")), "high": number(attr("high")),
                "low": number(attr("low")), "close": number(attr("close")),
                "volume": number(attr("volume")),
                "closed": bool(attr("closed") if attr("closed") is not None else True),
                "source": f"cryptofeed:{self.exchange}",
            })
        elif kind == "funding":
            raw = attr("raw")
            payload.update({
                "ts": int((attr("timestamp") or time.time()) * 1000),
                "rate": number(attr("rate")), "mark_price": number(attr("mark_price")),
                "index_price": number(raw.get("i")) if isinstance(raw, dict) else None,
                "next_funding_ts": (int(raw.get("T") or 0) or None)
                                   if isinstance(raw, dict) else None,
                "raw": raw if isinstance(raw, dict) else None,
                "source": f"cryptofeed:{self.exchange}",
            })
        elif kind == "ticker":
            payload.update({
                "ts": int((attr("timestamp") or time.time()) * 1000),
                "bid": number(attr("bid")), "ask": number(attr("ask")),
                "source": f"cryptofeed:{self.exchange}",
            })
        elif kind == "open_interest":
            payload.update({
                "ts": int((attr("timestamp") or time.time()) * 1000),
                "amount": number(attr("open_interest")),
                "source": f"cryptofeed:{self.exchange}",
            })
        elif kind == "liquidation":
            side = str(attr("side") or "").lower()
            # Binance forceOrder SELL = long liquidated; Cryptofeed preserves SELL.
            normalized_side = "long" if side == "sell" else "short" if side == "buy" else side
            payload.update({
                "ts": int((attr("timestamp") or time.time()) * 1000),
                "side": normalized_side, "raw_side": side,
                "price": number(attr("price")), "amount": number(attr("quantity")),
                "notional": (number(attr("price")) or 0) * (number(attr("quantity")) or 0),
                "id": attr("id"), "status": attr("status"),
                "source": f"cryptofeed:{self.exchange}",
            })
        else:
            payload["data"] = str(data)
        return payload

    def _version(self) -> str:
        try:
            from importlib.metadata import version
            return version("cryptofeed")
        except Exception:  # noqa: BLE001
            return "unknown"

    async def _run_async_handler(self, handler) -> None:
        """Cryptofeed >=3: run_async owns the loop and async callbacks."""
        self._loop = asyncio.get_running_loop()
        self.stats.connected = True
        await handler.run_async(install_signal_handlers=False)

    def _run(self) -> None:
        # NixOS images often have no system CA bundle.  Cryptofeed creates its
        # own websockets TLS contexts, so point Python's default context at
        # certifi before the handler is constructed.
        try:
            import certifi
            os.environ.setdefault("SSL_CERT_FILE", certifi.where())
        except Exception:  # noqa: BLE001
            pass
        try:
            from cryptofeed import FeedHandler  # type: ignore
            from cryptofeed.defines import CANDLES, FUNDING, LIQUIDATIONS, OPEN_INTEREST, TICKER, TRADES, L2_BOOK  # type: ignore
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
                       "funding": FUNDING, "l2_book": L2_BOOK,
                       "liquidations": LIQUIDATIONS, "ticker": TICKER,
                       "open_interest": OPEN_INTEREST}
        kind_map = {"trades": "trade", "candles": "candle",
                    "funding": "funding", "l2_book": "l2_book",
                    "liquidations": "liquidation", "ticker": "ticker",
                    "open_interest": "open_interest"}
        prepared = [self.cryptofeed_symbol(self.exchange, symbol)
                    for symbol in self.symbols]
        subs = {}
        callbacks = {}
        async_mode = hasattr(FeedHandler, "run_async")
        for channel in self.channels:
            if channel not in channel_map:
                continue
            subs[channel_map[channel]] = prepared
            if async_mode:
                async def async_cb(*args, kind=kind_map[channel]):
                    self._emit(self._normalise(kind, args[0] if args else None))
                callbacks[channel_map[channel]] = async_cb
            else:
                callbacks[channel_map[channel]] = (
                    lambda *args, kind=kind_map[channel]: self._emit(
                        self._normalise(kind, args[0] if args else None))
                )
        if not subs:
            self.stats.detail = "no supported channels"
            return
        try:
            handler = FeedHandler()
            handler.add_feed(factory(subscription=subs, callbacks=callbacks))
            self._handler = handler
            self.stats.detail = f"subscribed {sum(len(v) for v in subs.values())} streams (cf {self._version()})"
            if async_mode:
                asyncio.run(self._run_async_handler(handler))
            else:
                # Cryptofeed 2.x: start feeds, then run our own loop.
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                self.stats.connected = True
                handler.run(start_loop=False, install_signal_handlers=False)
                loop.run_forever()
        except Exception as exc:  # noqa: BLE001
            self.stats.errors += 1
            self.stats.detail = f"{type(exc).__name__}: {exc}"
            if "451" in str(exc) or "restricted location" in str(exc).lower():
                # 地域限制不是可重试异常，不打印整页 traceback，避免日志被刷爆。
                log.warning("cryptofeed %s 被地域限制 (451)，等待恢复探测", self.exchange)
            else:
                log.exception("cryptofeed %s 失败: %s", self.exchange, exc)
        finally:
            self.stats.connected = False
            if not async_mode:
                try:
                    if self._handler is not None and self._loop is not None:
                        self._handler.stop(loop=self._loop)
                        self._handler.close(loop=self._loop)
                except Exception:  # noqa: BLE001
                    pass
            self._loop = None

    async def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"cryptofeed-{self.exchange}",
                                        daemon=True)
        self._thread.start()
        self.stats.detail = "starting"

    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    async def stop(self) -> None:
        self._stop.set()
        loop = self._loop
        if loop is not None and loop.is_running():
            handler = self._handler
            if handler is not None and hasattr(handler, "request_stop"):
                loop.call_soon_threadsafe(handler.request_stop)
            else:
                loop.call_soon_threadsafe(loop.stop)
        thread = self._thread
        if thread is not None:
            await asyncio.to_thread(thread.join, 10)
        self._thread = None
        self._loop = None
        self.stats.connected = False
        self.stats.detail = "stopped"
