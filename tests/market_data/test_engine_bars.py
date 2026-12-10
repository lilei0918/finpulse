from __future__ import annotations

import time

import pytest

from app.kline_db import KlineStore
from app.market_data.engine import MarketDataEngine
from app.market_data.instruments import binance_instrument
from app.market_data.model import Bar
from app.market_data.store import MarketDataV2Store


class NoNetworkAdapter:
    async def fetch_bars(self, *args, **kwargs):
        raise AssertionError("local cache should have been used")

    async def close(self):
        pass


@pytest.mark.asyncio
async def test_engine_uses_local_kline_window(tmp_path):
    db = KlineStore(tmp_path / "kline.db")
    now = int(time.time() * 1000) // 300_000 * 300_000
    rows = [[now - i * 300_000, 1.0, 2.0, 0.5, 1.5, 10, now - i * 300_000 + 299_999,
             20, 3, 4, 6, None] for i in range(4, -1, -1)]
    db.stage_bars("BTCUSDT", "5m", rows, source="archive", closed=True)
    db.flush()
    engine = MarketDataEngine(adapter=NoNetworkAdapter(),
                              store=MarketDataV2Store(tmp_path / "v2.db"),
                              kline_db=db)
    out = await engine.bars(binance_instrument("BTCUSDT"), "5m", limit=5)
    assert len(out) == 5
    assert out[-1].ts == now
    # DQ-02：来源必须来自库（这里写入时是 archive），不能再统一写死 kline-local
    assert out[0].source == "archive"
    engine.store.close()
    db.close()


@pytest.mark.asyncio
async def test_engine_returns_empty_when_local_missing(tmp_path):
    """本地缺失时返回空，交给 V1 管线（REST + 归档 + 限频器）去取。

    历史上这里会用 CCXT 现拉现写，形成第二条生产路径：绕过限频器（418 诱因），
    且写进来的行缺少 quote_volume/trades 等列，与同一条 K 线不等价。
    """
    class Adapter:
        async def fetch_bars(self, instrument, interval, limit):
            now = int(time.time() * 1000) // 300_000 * 300_000
            return [Bar(ts=now, open=1, high=2, low=0.5, close=1.5, volume=3,
                        quote_volume=6, closed=True, source="ccxt")]

        async def close(self):
            pass

    db = KlineStore(tmp_path / "kline.db")
    engine = MarketDataEngine(adapter=Adapter(),
                              store=MarketDataV2Store(tmp_path / "v2.db"),
                              kline_db=db)
    out = await engine.bars(binance_instrument("BTCUSDT"), "5m", limit=5)
    assert out == []
    # 也不许悄悄写库（库的写入者只能是 V1 管线）
    assert db.load_recent("BTCUSDT", "5m", 10) == {}
    engine.store.close()
    db.close()
