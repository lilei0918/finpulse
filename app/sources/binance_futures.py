"""Binance USDⓈ-M 期货数据源基类 + 加密永续实现。

WS：
  /market : <sym>@markPrice@1s（标记价+资金费率+结算时间）、<sym>@aggTrade（最新成交）
  /public : <sym>@bookTicker（买一卖一）—— 默认不订阅，见 BOOK_TICKER_ENV
REST（免签名，见 FINDINGS §1.4）：
  /fapi/v1/premiumIndex、/fapi/v1/openInterest、/futures/data/*、/fapi/v1/ticker/24hr

关于 bookTicker：前端从不渲染 bid/ask（全仓 `web/src` 无任何 bid/ask 读取），
但 BTC/ETH 的 bookTicker 实测约 1000 条/秒，占全部 WS 消息量的七成以上，
每条都要走一遍解压 → JSON → Tick → update_tick。因此默认关闭订阅，
只有显式设置 `FINPULSE_BOOK_TICKER=1` 才恢复盘口推送。
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Optional

import httpx

from ..models import SESSION_247, SourceStatus, Tick
from ..paths import env
from .base import DataSource, EmitFn, now_ms
from .binance_ws import BinanceWSConnection, StatusAggregator

log = logging.getLogger(__name__)

REST_BASE = "https://fapi.binance.com"
WS_MARKET = "wss://fstream.binance.com/market/stream"
WS_PUBLIC = "wss://fstream.binance.com/public/stream"

# 需要轮询持仓量/多空比的加密永续
PERP_SYMBOLS = {"BTCUSDT", "ETHUSDT"}

# markPrice@1s 每秒至少一条；静默超过这个时长即视为行情已断（半开连接也能发现）。
HEALTH_SILENCE_MS = 10_000

# bookTicker（买一卖一）订阅开关：默认关闭，原因见模块 docstring。
BOOK_TICKER_ENV = "BOOK_TICKER"


def book_ticker_enabled() -> bool:
    return env(BOOK_TICKER_ENV, "0").strip().lower() not in ("0", "false", "no", "off", "")


class BinanceFapiSource(DataSource):
    """fapi 上的通用行情源。子类通过 name/source_kinds/perp_symbols 区分用途。"""

    def __init__(self, items, status_cb, *, name: str, source_kinds: tuple[str, ...],
                 perp_symbols: set[str], trade_symbols: set[str] | None = None,
                 book_symbols: set[str] | None = None, with_ratios: bool = True,
                 batch_ticker: bool = False, gateway=None):
        self.name = name
        self.gateway = gateway
        self.source_kinds = source_kinds
        self.perp_symbols = perp_symbols
        self.trade_symbols = perp_symbols if trade_symbols is None else trade_symbols
        # 必须拷贝：传进来的可能是模块级常量集合，add_item/remove_item 会原地修改它。
        self.book_enabled = book_ticker_enabled()
        if not self.book_enabled:
            self.book_symbols: set[str] = set()
        else:
            self.book_symbols = set(perp_symbols if book_symbols is None else book_symbols)
        self.with_ratios = with_ratios
        self.batch_ticker = batch_ticker
        self.items = [it for it in items if it.source in source_kinds]
        # 同一合约可能被多个展示项引用（自选 *.WATCH 与内置 *.PERP），
        # 因此 symbol → 展示项列表，行情要分发给所有 key。
        self.by_symbol: dict[str, list] = {}
        for it in self.items:
            self.by_symbol.setdefault(it.symbol, []).append(it)
        self.status_cb = status_cb
        self.agg = StatusAggregator(self.name, status_cb)
        self._emit: Optional[EmitFn] = None
        self._tasks: list[asyncio.Task] = []
        self._conns: list[BinanceWSConnection] = []
        self._client: Optional[httpx.AsyncClient] = None
        self._ban_until_ms = 0

    # ---------------- 订阅流构造 ----------------

    def _market_streams(self, symbols: list[str]) -> list[str]:
        streams = [f"{s.lower()}@markPrice@1s" for s in symbols]
        streams += [f"{s.lower()}@aggTrade" for s in symbols if s in self.trade_symbols]
        # 24h 涨跌幅/成交额走 ticker WS；REST /ticker/24hr 在部分网络下会 451。
        streams += [f"{s.lower()}@ticker" for s in symbols]
        return streams

    def _public_streams(self, symbols: list[str]) -> list[str]:
        # 默认为空（bookTicker 未启用）：不建 /public 连接。
        return [f"{s.lower()}@bookTicker" for s in symbols if s in self.book_symbols]

    # ---------------- 生命周期 ----------------

    async def start(self, emit: EmitFn) -> None:
        self._emit = emit
        self._client = httpx.AsyncClient(timeout=15)
        self.agg.push_status(force=True)
        symbols = list(self.by_symbol.keys())
        if not symbols:
            log.info("[%s] 无展示项，跳过启动", self.name)
            return

        market_streams = self._market_streams(symbols)
        public_streams = self._public_streams(symbols)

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
        if self.with_ratios and self.perp_symbols:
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

    # ---------------- 动态自选 ----------------

    async def add_item(self, item) -> bool:
        if item.key in {it.key for it in self.items}:
            return False
        self.items.append(item)
        self.by_symbol.setdefault(item.symbol, []).append(item)
        self.trade_symbols.add(item.symbol)
        if item.market != "crypto":
            self.book_symbols.discard(item.symbol)
        await self._resubscribe()
        await self.refresh_symbol(item.symbol)
        return True

    async def remove_item(self, key: str) -> bool:
        item = next((it for it in self.items if it.key == key), None)
        if item is None:
            return False
        self.items.remove(item)
        group = self.by_symbol.get(item.symbol) or []
        group = [it for it in group if it.key != key]
        if group:
            self.by_symbol[item.symbol] = group
        else:
            self.by_symbol.pop(item.symbol, None)
            self.trade_symbols.discard(item.symbol)
            self.book_symbols.discard(item.symbol)
        await self._resubscribe()
        return True

    async def _resubscribe(self) -> None:
        if not self._conns:
            return
        symbols = list(self.by_symbol)
        market_streams = self._market_streams(symbols)
        public_streams = self._public_streams(symbols)
        for conn in self._conns:
            if conn.label == "market":
                await conn.update_streams(market_streams)
            elif conn.label == "public":
                await conn.update_streams(public_streams)

    async def refresh_symbol(self, symbol: str) -> None:
        """新增自选后立即拉一次 24h，避免等下一轮批量 ticker。"""
        items = self.by_symbol.get(symbol)
        if not items or self._ban_until_ms > now_ms():
            return
        try:
            d = await self._get(f"/fapi/v1/ticker/24hr?symbol={symbol}")
            self._emit_price_meta(items, d)
        except Exception as exc:  # noqa: BLE001
            log.debug("[%s] 新增自选即时报价失败 %s: %s", self.name, symbol, exc)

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

    def health(self) -> tuple[bool, str]:
        """加密行情是否可用：/market 连接已建立且最近仍有推送。

        只看 /market（价格与 24h 都在这条流上）；/public 的盘口短暂抖动
        不应触发切换，否则会出现无意义的来回跳。
        """
        market = self.agg.conns.get("market")
        if market is None:
            return False, "no-market-conn"
        if not market.connected:
            return False, "market-down"
        if not market.last_msg_ts:
            return False, "market-silent"
        age = now_ms() - market.last_msg_ts
        if age > HEALTH_SILENCE_MS:
            return False, f"market-silent-{age // 1000}s"
        return True, "ok"

    # ---------------- WS 处理 ----------------

    async def _on_market(self, data: dict) -> None:
        etype = data.get("e")
        if etype == "markPriceUpdate":
            await self._on_mark_price(data)
        elif etype == "24hrTicker":
            items = self.by_symbol.get(data.get("s"), [])
            self._emit_price_meta(items, {"priceChangePercent": data.get("P"), "quoteVolume": data.get("q"),
                                          "volume": data.get("v"), "lastPrice": data.get("c"),
                                          "closeTime": data.get("E")})
        elif etype == "aggTrade":
            await self._on_agg_trade(data)

    async def _on_public(self, data: dict) -> None:
        if data.get("e") == "bookTicker":
            await self._on_book_ticker(data)

    async def _on_mark_price(self, data: dict) -> None:
        symbol = data.get("s")
        items = self.by_symbol.get(symbol)
        if not items or self._emit is None:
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
        for item in items:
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
        items = self.by_symbol.get(symbol)
        if not items or self._emit is None:
            return
        try:
            price = float(data["p"])
        except (KeyError, ValueError):
            return
        for item in items:
            self._emit(Tick(
                key=item.key, source=self.name, symbol=symbol, market=item.market,
                price=price, quality=item.quality, session=SESSION_247,
                ts_exchange=int(data.get("E", now_ms())),
            ))

    async def _on_book_ticker(self, data: dict) -> None:
        symbol = data.get("s")
        items = self.by_symbol.get(symbol)
        if not items or self._emit is None:
            return
        try:
            bid = float(data["b"])
            ask = float(data["a"])
        except (KeyError, ValueError):
            return
        for item in items:
            self._emit(Tick(
                key=item.key, source=self.name, symbol=symbol, market=item.market,
                bid=bid, ask=ask, quality=item.quality, session=SESSION_247,
            ))

    # ---------------- REST 轮询 ----------------

    async def _get(self, path: str):
        if self.gateway is not None:
            return await self.gateway.json(REST_BASE + path, scope="futures",
                                           weight=5 if "/futures/data/" in path else 1)
        assert self._client is not None
        r = await self._client.get(REST_BASE + path)
        if r.status_code in (418, 429, 451):
            match = re.search(r"banned until (\d{10,})", r.text or "", re.IGNORECASE)
            if match:
                self._ban_until_ms = int(match.group(1))
        r.raise_for_status()
        return r.json()

    async def _wait_for_ban(self) -> bool:
        remaining = self._ban_until_ms - now_ms()
        if remaining <= 0:
            return False
        self.agg.set_poll(False, "banned")
        await asyncio.sleep(min(30.0, remaining / 1000.0))
        return True

    async def _poll_premium_and_ticker(self) -> None:
        symbols = list(self.by_symbol.keys())
        while True:
            if await self._wait_for_ban():
                continue
            try:
                if self.batch_ticker:
                    # 一次拉全市场 24hr，过滤本源的符号（适合几十个美股永续）
                    data = await self._get("/fapi/v1/ticker/24hr")
                    if isinstance(data, list):
                        for row in data:
                            items = self.by_symbol.get(row.get("symbol", ""))
                            if items:
                                self._emit_price_meta(items, row)
                else:
                    for sym in symbols:
                        items = self.by_symbol[sym]
                        try:
                            d = await self._get(f"/fapi/v1/ticker/24hr?symbol={sym}")
                            self._emit_price_meta(items, d)
                        except Exception as e:  # noqa: BLE001
                            log.debug("[%s] 24hr %s 失败: %s", self.name, sym, e)
                        await asyncio.sleep(0.15)  # 温和限频

                # 加密永续：资金费率兜底（markPrice 流已是主来源）
                for sym in symbols:
                    for item in self.by_symbol[sym]:
                        if item.market != "crypto":
                            continue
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
                        await asyncio.sleep(0.15)
                self.agg.set_poll(True)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.agg.set_poll(False, f"ticker:{type(e).__name__}")
                log.warning("[%s] ticker 轮询异常: %s", self.name, e)
            await asyncio.sleep(20)

    async def _poll_oi_and_ratios(self) -> None:
        while True:
            if await self._wait_for_ban():
                continue
            try:
                for sym in self.perp_symbols:
                    items = self.by_symbol.get(sym)
                    if not items:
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
                        for item in items:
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

    def _emit_price_meta(self, items: list, d: dict) -> None:
        if self._emit is None:
            return
        try:
            change = d.get("priceChangePercent")
            vol = d.get("volume")
            qvol = d.get("quoteVolume")
            last = d.get("lastPrice")
            price = float(last) if last not in (None, "") else None
            if price is not None and price <= 0:
                price = None
            extra = {}
            if qvol not in (None, ""):
                extra["turnover"] = float(qvol)
            for item in items:
                self._emit(Tick(
                    key=item.key, source=self.name, symbol=item.symbol, market=item.market,
                    price=price,
                    change_pct=float(change) if change is not None else None,
                    ts_exchange=int(d["closeTime"]) if d.get("closeTime") else None,
                    volume=float(vol) if vol is not None else None,
                    session=SESSION_247, quality=item.quality, extra=extra,
                ))
        except (ValueError, TypeError):
            pass


class BinanceFuturesSource(BinanceFapiSource):
    """加密永续（BTC/ETH）：含成交、盘口、持仓量、多空比。"""

    def __init__(self, items, status_cb, gateway=None):
        super().__init__(
            items, status_cb,
            name="binance_futures",
            gateway=gateway,
            source_kinds=("binance_futures",),
            perp_symbols=PERP_SYMBOLS,
            trade_symbols={it.symbol for it in items if it.source == "binance_futures"},
        )


class BinanceUsPerpsSource(BinanceFapiSource):
    """Binance 知名美股永续（TradFi）聚合行情。

    只订阅 markPrice + aggTrade，24h 涨跌用一次批量 ticker；不轮询持仓量/多空比。
    """

    def __init__(self, items, status_cb, gateway=None):
        us_items = [it for it in items if it.source == "binance_tradifi"]
        symbols = {it.symbol for it in us_items}
        super().__init__(
            items, status_cb,
            name="binance_us_perps",
            source_kinds=("binance_tradifi",),
            perp_symbols=set(),
            trade_symbols=symbols,
            book_symbols=set(),
            with_ratios=False,
            batch_ticker=True,
            gateway=gateway,
        )
