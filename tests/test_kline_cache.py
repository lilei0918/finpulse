"""有界 K 线缓存与轻量价格读取。"""
from __future__ import annotations

import pytest

from app.config import AppConfig, DisplayItem
from app.kline_cache import KlineCache
from app.models import QUALITY_REALTIME, SESSION_247, Tick
from app.store import SnapshotStore


def _entry(ts: float, bars: int, source: str = "binance"):
    return (ts, [[0, 1, 1, 1, 1, 1]] * bars, source)


def test_evicts_by_entry_count_lru():
    cache = KlineCache(max_entries=2, max_bars=10_000)
    cache.put(("A", "15m"), _entry(1.0, 10))
    cache.put(("B", "15m"), _entry(2.0, 10))
    cache.get(("A", "15m"))            # A 变成最近使用
    cache.put(("C", "15m"), _entry(3.0, 10))
    assert cache.get(("A", "15m")) is not None
    assert cache.get(("B", "15m")) is None, "最久未用的 B 应被淘汰"
    assert len(cache) == 2


def test_evicts_by_total_bars():
    cache = KlineCache(max_entries=100, max_bars=100)
    cache.put(("A", "15m"), _entry(1.0, 60))
    cache.put(("B", "15m"), _entry(2.0, 60))
    assert len(cache) == 1
    assert cache.bars == 60
    assert cache.get(("A", "15m")) is None


def test_replacing_same_key_does_not_double_count_bars():
    cache = KlineCache(max_entries=10, max_bars=10_000)
    cache.put(("A", "15m"), _entry(1.0, 100))
    cache.put(("A", "15m"), _entry(2.0, 50))
    assert cache.bars == 50
    assert len(cache) == 1


def test_drop_stale_reclaims_expired_entries():
    cache = KlineCache()
    cache.put(("A", "15m"), _entry(100.0, 10))
    cache.put(("B", "15m"), _entry(1_000.0, 20))
    assert cache.drop_stale(now=1_050.0, ttl=900) == 1
    assert cache.get(("A", "15m")) is None
    assert cache.get(("B", "15m")) is not None
    assert cache.bars == 20


def make_config() -> AppConfig:
    items = {
        "BTCUSDT.PERP": DisplayItem("BTCUSDT.PERP", "BTC 永续", "crypto", "binance_futures", "BTCUSDT"),
    }
    return AppConfig(items=items)


def test_prices_returns_price_and_freshness(monkeypatch):
    now = [1_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())
    store.update_tick(Tick(key="BTCUSDT.PERP", source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=100.0, quality=QUALITY_REALTIME,
                           session=SESSION_247))

    price, stale, online = store.prices()["BTCUSDT.PERP"]
    assert price == 100.0
    assert stale is False
    assert online is True

    # 超过 crypto 的 3s 新鲜度阈值
    now[0] += 5_000
    price, stale, _ = store.prices()["BTCUSDT.PERP"]
    assert price == 100.0
    assert stale is True


def test_prices_marks_source_offline_and_skips_empty():
    from app.models import SourceStatus

    store = SnapshotStore(make_config())
    store.update_tick(Tick(key="BTCUSDT.PERP", source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=100.0))
    store.update_status(SourceStatus(name="binance_futures", connected=False))
    price, stale, online = store.prices()["BTCUSDT.PERP"]
    assert online is False
    assert stale is False, "源离线时交给 online 判定，不再重复标 stale"

    # 纯指标更新不产生价格，不应出现在结果里
    store2 = SnapshotStore(make_config())
    store2.update_tick(Tick(key="BTCUSDT.PERP", source="binance_futures", symbol="BTCUSDT",
                            market="crypto", extra={"funding_rate": 0.0001}))
    assert store2.prices() == {}


@pytest.mark.asyncio
async def test_alert_engine_does_not_use_full_snapshot(monkeypatch):
    """提醒巡检不应再走 snapshot()（会深拷贝全部标的）。"""
    from app import alerts as alert_mod

    store = SnapshotStore(make_config())
    store.update_tick(Tick(key="BTCUSDT.PERP", source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=100.0))

    def boom():
        raise AssertionError("不应调用 snapshot()")

    monkeypatch.setattr(store, "snapshot", boom)
    engine = alert_mod.AlertEngine(store, lambda _payload: None)
    await engine._tick()
