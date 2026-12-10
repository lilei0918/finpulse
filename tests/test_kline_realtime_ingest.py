"""DQ-02 方案 A：v2 权威 K 线库必须有实时写入。

背景（实测）：v2 的实时通道 `realtime_shadow` 自述 shadow 且默认关闭，因此权威库
只有「Engine.bars() 请求时 REST 补一次」这一条写入路径。没人请求时库就停在原地，
`/api/kline-health` 于是把「没人请求的那几分钟」报成尾部缺口，`quality` 长期 partial。

方案 A：`Engine.bars()` 在读取前确保该序列有 WS 写入（复用 V1 `FuturesKlines`
的 feed，带订阅上限与断线回补，不重复实现第二套 WS 客户端）。
"""
from __future__ import annotations

import pytest

from app.market_data.engine import MarketDataEngine
from app.market_data.model import Instrument


class FakeKlineDb:
    def __init__(self, rows=None):
        self.rows = rows or {}
        self.loads = 0

    def load_recent(self, symbol, interval, limit, market="futures", *,
                    with_meta: bool = False):
        self.loads += 1
        if with_meta:
            # 与真实实现一致：返回 (rows, meta)。
            meta = {ts: {"source": "kline-local", "rank": 0, "closed": True,
                         "updated_at": None, "event_ts": None}
                    for ts in self.rows}
            return dict(self.rows), meta
        return dict(self.rows)


class FakeFeeds:
    def __init__(self, fail: bool = False):
        self.calls: list[tuple[str, str]] = []
        self.fail = fail

    async def ensure_feed(self, symbol, interval):
        self.calls.append((symbol, interval))
        if self.fail:
            raise RuntimeError("ws down")
        return object()


class FakeAdapter:
    def __init__(self):
        self.fetched = 0

    async def fetch_bars(self, instrument, interval, limit=500, since=None):
        self.fetched += 1
        return []


def _instrument():
    return Instrument(exchange="binance", market_type="usdm_perp",
                      native_symbol="BTCUSDT", canonical_symbol="BTCUSDT",
                      base="BTC", quote="USDT", settle="USDT",
                      ccxt_symbol="BTC/USDT:USDT", ccxt_exchange="binanceusdm")


@pytest.mark.asyncio
async def test_bars_ensures_realtime_feed_before_reading_local():
    db = FakeKlineDb()
    feeds = FakeFeeds()
    engine = MarketDataEngine(adapter=FakeAdapter(), kline_db=db, feeds=feeds)
    await engine.bars(_instrument(), "5m", limit=10)
    assert feeds.calls == [("BTCUSDT", "5m")], "读取前必须先挂上实时写入"
    assert db.loads == 1


@pytest.mark.asyncio
async def test_feed_failure_does_not_break_reads():
    db = FakeKlineDb()
    engine = MarketDataEngine(adapter=FakeAdapter(), kline_db=db,
                              feeds=FakeFeeds(fail=True))
    # 实时流挂了也必须能继续读：V2 返回空，由调用方回退到 V1 管线（REST/归档）。
    # V2 自己不再用 CCXT 拉取——那条路径绕过限频器，是 418 的另一半来源。
    assert await engine.bars(_instrument(), "5m", limit=10) == []
    assert engine.adapter.fetched == 0


@pytest.mark.asyncio
async def test_spot_and_1y_skip_realtime_feed():
    db = FakeKlineDb()
    feeds = FakeFeeds()
    engine = MarketDataEngine(adapter=FakeAdapter(), kline_db=db, feeds=feeds)
    spot = Instrument(exchange="binance", market_type="spot",
                      native_symbol="BTCUSDT", canonical_symbol="BTCUSDT",
                      base="BTC", quote="USDT", settle=None,
                      ccxt_symbol="BTC/USDT", ccxt_exchange="binance")
    await engine.bars(spot, "5m", limit=10)
    await engine.bars(_instrument(), "1y", limit=10)
    assert feeds.calls == [], "现货与 1y 不走合约 K 线流"
