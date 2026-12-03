import json
import time
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.config import DisplayItem
from app.kline_cache import KlineCache
from app.main import app, api_klines
from app.sources.binance_futures import BinanceUsPerpsSource
from app.sources.futures_klines import ContractFeed, archive_parts


@pytest.mark.asyncio
async def test_crypto_ban_uses_binance_archive_not_okx(monkeypatch):
    """币安标的（含加密永续）只用币安数据，禁止 OKX 自动替代。"""
    item = DisplayItem("BTCUSDT.PERP", "BTC", "crypto", "binance_futures", "BTCUSDT")
    store = SimpleNamespace(config=SimpleNamespace(items={item.key: item}))
    upstream = AsyncMock()
    feed = AsyncMock()
    bar = [1000, 10, 11, 9, 10.5, 200]
    feed.bars.return_value = ([bar], True)
    for name, value in dict(store=store, http=upstream, kline_cache=KlineCache(),
                            contract_retry_at=time.time() + 100,
                            binance_ban_until=0, contract_klines=feed).items():
        monkeypatch.setattr(app.state, name, value, raising=False)

    response = await api_klines(item.symbol, "15m", 24)
    assert response.status_code == 200
    assert json.loads(response.body) == [bar]
    assert response.headers["X-Tboard-Kline-Source"] == "binance-contract-stream"
    feed.bars.assert_awaited_once()


@pytest.mark.asyncio
async def test_okx_quote_mode_never_serves_binance_klines(monkeypatch):
    """切到 OKX 报价模式也只影响 ticker，币安 K 线仍走币安归档。"""
    item = DisplayItem("BTCUSDT.PERP", "BTC", "crypto", "binance_futures", "BTCUSDT")
    store = SimpleNamespace(config=SimpleNamespace(items={item.key: item}))
    feed = AsyncMock()
    bar = [1000, 10, 11, 9, 10.5, 200]
    feed.bars.return_value = ([bar], True)
    for name, value in dict(store=store, http=AsyncMock(), kline_cache=KlineCache(),
                            contract_retry_at=time.time() + 100,
                            binance_ban_until=0, contract_klines=feed,
                            kline_db=None, failover=SimpleNamespace(active="okx")).items():
        monkeypatch.setattr(app.state, name, value, raising=False)
    response = await api_klines(item.symbol, "15m", 24)
    assert response.status_code == 200
    assert response.headers["X-Tboard-Kline-Source"] == "binance-contract-stream"
    feed.bars.assert_awaited_once()


@pytest.mark.asyncio
async def test_restricted_contract_returns_archive_and_skips_repeated_rest(monkeypatch):
    item = DisplayItem("NVDAUSDT.PERP", "NVDA", "us_perp", "binance_tradifi", "NVDAUSDT")
    store = SimpleNamespace(config=SimpleNamespace(items={item.key: item}))
    upstream = AsyncMock()
    upstream.get.return_value = httpx.Response(451, request=httpx.Request("GET", "https://example.test"))
    feed = AsyncMock()
    bar = [1000, 10, 11, 9, 10.5, 200]
    feed.bars.return_value = ([bar], True)
    for name, value in dict(store=store, http=upstream, kline_cache=KlineCache(), contract_retry_at=0,
                            binance_ban_until=0, contract_klines=feed).items():
        monkeypatch.setattr(app.state, name, value, raising=False)
    for limit in (5000, 24):
        response = await api_klines(item.symbol, "15m", limit)
        assert response.status_code == 200
        assert json.loads(response.body) == [bar]
        assert response.headers["X-Tboard-Kline-Cache"] == "stream"
    upstream.get.assert_awaited_once()


def test_intraday_archive_uses_requested_interval_for_current_month():
    parts = archive_parts("15m", date(2026, 11, 29))
    assert parts
    assert {part[0] for part in parts} == {"15m"}
    # 当前月日文件也必须是 15m，不能退化成 1d。
    assert parts[0][1] == "daily"
    assert parts[0][0] == "15m"


@pytest.mark.asyncio
async def test_same_contract_live_kline_replaces_open_archived_volume():
    feed = ContractFeed(None, "NVDAUSDT", "15m")
    feed.history = {1000: [1000, 10, 11, 9, 10, 20]}
    # 当前根尚未收盘：实时流允许覆盖 REST 写入的临时值。
    feed.cache.meta[1000] = ("rest", False, 20)
    await feed.on_kline({"s": "NVDAUSDT", "k": dict(t=1000, o="10", h="13", l="9", c="12", v="35")})
    bars = feed.bars(24)
    # 保留币安 12 列，避免成交额/主动成交量在最新一根上缺失（CVD 等依赖）。
    assert bars[0][:6] == [1000, 10, 13, 9, 12, 35]


@pytest.mark.asyncio
async def test_closed_archive_bar_is_not_overwritten_by_live_stream():
    feed = ContractFeed(None, "NVDAUSDT", "15m")
    feed.history = {1000: [1000, 10, 11, 9, 10, 20]}
    feed.cache.meta[1000] = ("archive", True, 30)
    await feed.on_kline({"s": "NVDAUSDT", "k": dict(t=1000, o="10", h="13", l="9", c="12", v="35", x=True)})
    bars = feed.bars(24)
    # 已收盘归档根优先级高于 WS；WS 只能更新未收盘根。
    assert bars[0][:6] == [1000, 10, 11, 9, 10, 20]
    assert len(bars[0]) == 12


@pytest.mark.asyncio
@pytest.mark.parametrize("percent", ["0.000", "-1.275", "2.200"])
async def test_ws_ticker_updates_builtin_and_watchlist(percent):
    items = [DisplayItem(key, "NVDA", "us_perp", "binance_tradifi", "NVDAUSDT")
             for key in ("NVDAUSDT.PERP", "NVDAUSDT.WATCH")]
    source = BinanceUsPerpsSource(items, lambda _: None)
    ticks = []
    source._emit = ticks.append
    await source._on_market(dict(e="24hrTicker", s="NVDAUSDT", c="120", P=percent, q="5000", E=1500))
    assert [(t.key, t.change_pct, t.price, t.ts_exchange) for t in ticks] == [
        (item.key, float(percent), 120, 1500) for item in items]
