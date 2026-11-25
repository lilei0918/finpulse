"""Binance USDⓈ-M 期货数据源基类 + 加密永续实现。

WS：
  /market : <sym>@markPrice@1s（标记价+资金费率+结算时间）、<sym>@aggTrade（最新成交）、
            !forceOrder@arr（爆仓流）
  /public : <sym>@bookTicker（买一卖一）
REST（免签名，见 FINDINGS §1.4）：
  /fapi/v1/premiumIndex、/fapi/v1/openInterest、/futures/data/*、/fapi/v1/ticker/24hr
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

import httpx

from ..models import SESSION_247, Liquidation, SourceStatus, Tick
from .base import DataSource, EmitFn, now_ms
from .binance_ws import BinanceWSConnection, StatusAggregator

log = logging.getLogger(__name__)

REST_BASE = "https://fapi.binance.com"
WS_MARKET = "wss://fstream.binance.com/market/stream"
WS_PUBLIC = "wss://fstream.binance.com/public/stream"

# 需要轮询持仓量/多空比的加密永续
PERP_SYMBOLS = {"BTCUSDT", "ETHUSDT"}


class BinanceFapiSource(DataSource):
    """fapi 上的通用行情源。子类通过 name/source_kinds/perp_symbols 区分用途。"""

    def __init__(self, items, status_cb, *, name: str, source_kinds: tuple[str, ...],
                 perp_symbols: set[str]):
        self.name = name
        self.source_kinds = source_kinds
        self.perp_symbols = perp_symbols
        self.items = [it for it in items if it.source in source_kinds]
        self.by_symbol = {it.symbol: it for it in self.items}
        self.status_cb = status_cb
        self.agg = StatusAggregator(self.name, status_cb)
        self._emit: Optional[EmitFn] = None
        self._tasks: list[asyncio.Task] = []
        self._conns: list[BinanceWSConnection] = []
        self._client: Optional[httpx.AsyncClient] = None
        self._liq_cb = None

    def set_liquidation_cb(self, cb) -> None:
        self._liq_cb = cb

    # ---------------- 生命周期 ----------------

    async def start(self, emit: EmitFn) -> None:
        self._emit = emit
        self._client = httpx.AsyncClient(timeout=15)
        self.agg.push_status(force=True)
        symbols = list(self.by_symbol.keys())
        if not symbols:
            log.info("[%s] 无展示项，跳过启动", self.name)
            return

        market_streams = [f"{s.lower()}@markPrice@1s" for s in symbols]
        market_streams += [f"{s.lower()}@aggTrade" for s in symbols if s in self.perp_symbols]
        if self.perp_symbols:
            market_streams.append("!forceOrder@arr")
        public_streams = [f"{s.lower()}@bookTicker" for s in symbols if s in self.perp_symbols]

        market_state = self.agg.add_conn("market")
        self._conns.append(BinanceWSConnection(
            "market", WS_MARKET, market_streams, self._on_market, market_state,
            on_state_change=self.agg.push_status,
        ))
        if public_streams:
            public_state = self.agg.add_conn("public")
            self._conns.append(BinanceWSConnection(
                "public", WS_PUBLIC, public_streams, self._on_public, public_state,
                on_state_change=self.agg.push_status,
            ))
        for c in self._conns:
            await c.start()

        self._tasks.append(asyncio.create_task(self._poll_premium_and_ticker()))
        if self.perp_symbols:
            self._tasks.append(asyncio.create_task(self._poll_oi_and_ratios()))
        log.info("[%s] 启动：%d 个品种", self.name, len(symbols))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        for c in self._conns:
            await c.stop()
        self._conns.clear()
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

    # ---------------- WS 处理 ----------------

    async def _on_market(self, data: dict) -> None:
        etype = data.get("e")
        if etype == "markPriceUpdate":
            await self._on_mark_price(data)
        elif etype == "aggTrade":
            await self._on_agg_trade(data)
        elif etype == "forceOrder":
            await self._on_force_order(data)

    async def _on_public(self, data: dict) -> None:
        if data.get("e") == "bookTicker":
            await self._on_book_ticker(data)

    async def _on_mark_price(self, data: dict) -> None:
        symbol = data.get("s")
        item = self.by_symbol.get(symbol)
        if item is None or self._emit is None:
            return
        try:
            mark = float(data["p"])
            extra = {
                "mark_price": mark,
                "index_price": float(data.get("i", 0)) or None,
                "funding_rate": float(data.get("r", 0)),
                "next_funding_ts": int(data.get("T", 0)) or None,
                "mark_ts": int(data.get("E", now_ms())),
            }
        except (KeyError, ValueError):
            return
        tick = Tick(
            key=item.key, source=self.name, symbol=symbol, market=item.market,
            quality=item.quality, session=SESSION_247, extra=extra,
        )
        # 代理品种没有独立"最后成交"展示需求，直接用标记价；加密永续用 aggTrade。
        if item.market == "macro":
            tick.price = mark
            tick.ts_exchange = int(data.get("E", now_ms()))
        self._emit(tick)

    async def _on_agg_trade(self, data: dict) -> None:
        symbol = data.get("s")
        item = self.by_symbol.get(symbol)
        if item is None or item.market != "crypto" or self._emit is None:
            return
        try:
            price = float(data["p"])
        except (KeyError, ValueError):
            return
        self._emit(Tick(
            key=item.key, source=self.name, symbol=symbol, market=item.market,
            price=price, quality=item.quality, session=SESSION_247,
            ts_exchange=int(data.get("E", now_ms())),
        ))

    async def _on_book_ticker(self, data: dict) -> None:
        symbol = data.get("s")
        item = self.by_symbol.get(symbol)
        if item is None or item.market != "crypto" or self._emit is None:
            return
        try:
            bid = float(data["b"])
            ask = float(data["a"])
        except (KeyError, ValueError):
            return
        self._emit(Tick(
            key=item.key, source=self.name, symbol=symbol, market=item.market,
            bid=bid, ask=ask, quality=item.quality, session=SESSION_247,
        ))

    async def _on_force_order(self, data: dict) -> None:
        o = data.get("o", {})
        try:
            liq = Liquidation(
                symbol=o.get("s", "?"),
                side=o.get("S", "?"),
                price=float(o.get("p", 0)),
                qty=float(o.get("q", 0)),
                ts=int(o.get("T", now_ms())),
            )
        except (ValueError, TypeError):
            return
        if liq.symbol in self.perp_symbols and self._liq_cb:
            self._liq_cb(liq)

    # ---------------- REST 轮询 ----------------

    async def _get(self, path: str):
        assert self._client is not None
        r = await self._client.get(REST_BASE + path)
        r.raise_for_status()
        return r.json()

    async def _poll_premium_and_ticker(self) -> None:
        symbols = list(self.by_symbol.keys())
        while True:
            try:
                for sym in symbols:
                    item = self.by_symbol[sym]
                    try:
                        d = await self._get(f"/fapi/v1/ticker/24hr?symbol={sym}")
                        self._emit_price_meta(item, d)
                    except Exception as e:  # noqa: BLE001
                        log.debug("[%s] 24hr %s 失败: %s", self.name, sym, e)
                    if item.market == "crypto":
                        try:
                            p = await self._get(f"/fapi/v1/premiumIndex?symbol={sym}")
                            self._emit(Tick(
                                key=item.key, source=self.name, symbol=sym, market=item.market,
                                session=SESSION_247, quality=item.quality,
                                extra={
                                    "mark_price": float(p.get("markPrice", 0)) or None,
                                    "index_price": float(p.get("indexPrice", 0)) or None,
                                    "funding_rate": float(p.get("lastFundingRate", 0)),
                                    "next_funding_ts": int(p.get("nextFundingTime", 0)) or None,
                                    "mark_ts": int(p.get("time", now_ms())),
                                },
                            ))
                        except Exception as e:  # noqa: BLE001
                            log.debug("[%s] premiumIndex %s 失败: %s", self.name, sym, e)
                    await asyncio.sleep(0.15)  # 温和限频
                self.agg.set_poll(True)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.agg.set_poll(False, f"ticker:{type(e).__name__}")
                log.warning("[%s] ticker 轮询异常: %s", self.name, e)
            await asyncio.sleep(20)

    async def _poll_oi_and_ratios(self) -> None:
        while True:
            try:
                for sym in self.perp_symbols:
                    item = self.by_symbol.get(sym)
                    if item is None:
                        continue
                    extra: dict = {}
                    ts = now_ms()
                    try:
                        oi = await self._get(f"/fapi/v1/openInterest?symbol={sym}")
                        extra["open_interest"] = float(oi.get("openInterest", 0))
                        extra["oi_ts"] = ts
                    except Exception as e:  # noqa: BLE001
                        log.debug("[%s] openInterest %s 失败: %s", self.name, sym, e)
                    for path, fld in (
                        ("globalLongShortAccountRatio", "long_short_ratio"),
                        ("topLongShortPositionRatio", "top_position_ratio"),
                        ("takerlongshortRatio", "taker_ratio"),
                    ):
                        try:
                            arr = await self._get(
                                f"/futures/data/{path}?symbol={sym}&period=5m&limit=1"
                            )
                            if arr:
                                key = "longShortRatio" if "longShortRatio" in arr[0] else "buySellRatio"
                                extra[fld] = float(arr[0].get(key, 0))
                                extra["ratio_ts"] = ts
                        except Exception as e:  # noqa: BLE001
                            log.debug("[%s] %s %s 失败: %s", self.name, path, sym, e)
                    if extra and self._emit:
                        self._emit(Tick(
                            key=item.key, source=self.name, symbol=sym, market=item.market,
                            session=SESSION_247, quality=item.quality, extra=extra,
                        ))
                    await asyncio.sleep(0.2)
                self.agg.set_poll(True)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.agg.set_poll(False, f"oi:{type(e).__name__}")
                log.warning("[%s] OI/多空比轮询异常: %s", self.name, e)
            await asyncio.sleep(30)

    def _emit_price_meta(self, item, d: dict) -> None:
        if self._emit is None:
            return
        try:
            change = d.get("priceChangePercent")
            vol = d.get("volume")
            self._emit(Tick(
                key=item.key, source=self.name, symbol=item.symbol, market=item.market,
                change_pct=float(change) if change is not None else None,
                volume=float(vol) if vol is not None else None,
                session=SESSION_247, quality=item.quality,
            ))
        except (ValueError, TypeError):
            pass


class BinanceFuturesSource(BinanceFapiSource):
    """加密永续（BTC/ETH）：含成交、盘口、爆仓、持仓量、多空比。"""

    def __init__(self, items, status_cb):
        super().__init__(
            items, status_cb,
            name="binance_futures",
            source_kinds=("binance_futures",),
            perp_symbols=PERP_SYMBOLS,
        )
