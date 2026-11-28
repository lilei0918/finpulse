"""store 合并 / 新鲜度 / 基差 / 配置 单元测试。"""
from __future__ import annotations

import time

import pytest

from app.config import AppConfig, DisplayItem, load_config
from app.models import Tick
from app.store import SnapshotStore


def make_config() -> AppConfig:
    items = {
        "BTCUSDT.PERP": DisplayItem("BTCUSDT.PERP", "BTC 永续", "crypto", "binance_futures", "BTCUSDT"),
        "BTCUSDT.SPOT": DisplayItem("BTCUSDT.SPOT", "BTC 现货", "crypto", "binance_spot", "BTCUSDT", hidden=True),
        "SPYUSDT.PROXY": DisplayItem("SPYUSDT.PROXY", "标普500", "macro", "binance_tradifi", "SPYUSDT",
                                     quality="proxy", proxy_of="标普500指数"),
    }
    return AppConfig(items=items)


def test_merge_metrics_do_not_overwrite_price():
    store = SnapshotStore(make_config())
    store.update_tick(Tick(key="BTCUSDT.PERP", source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=60000.0, ts_exchange=1))
    price_ts = store._ticks["BTCUSDT.PERP"].ts_recv
    store.update_tick(Tick(key="BTCUSDT.PERP", source="binance_futures", symbol="BTCUSDT",
                           market="crypto", extra={"funding_rate": 0.0001}))
    t = store._ticks["BTCUSDT.PERP"]
    assert t.price == 60000.0
    assert t.extra["funding_rate"] == 0.0001
    # 指标更新不应刷新价格时间戳
    assert t.ts_recv == price_ts


def test_five_minute_change_from_backend_history(monkeypatch):
    now = [1_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())
    store.update_tick(Tick(key="BTCUSDT.PERP", source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=100.0))
    now[0] += 300_000
    store.update_tick(Tick(key="BTCUSDT.PERP", source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=110.0))
    tick = store._ticks["BTCUSDT.PERP"]
    assert tick.extra["change_5m"] == pytest.approx(10.0)
    assert store.snapshot()["ticks"]["BTCUSDT.PERP"]["extra"]["change_5m"] == pytest.approx(10.0)


def test_stale_when_old():
    store = SnapshotStore(make_config())
    store.update_tick(Tick(key="BTCUSDT.PERP", source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=60000.0))
    store._ticks["BTCUSDT.PERP"].ts_recv = int(time.time() * 1000) - 5000  # 5s 前
    snap = store.snapshot()
    t = snap["ticks"]["BTCUSDT.PERP"]
    assert t["stale"] is True
    assert t["data_status"] == "delayed"
    assert t["quality"] == "stale"
    assert t["stale_secs"] >= 4.5


def test_closed_is_not_stale():
    store = SnapshotStore(make_config())
    store.update_tick(Tick(key="BTCUSDT.PERP", source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=60000.0, session="closed"))
    store._ticks["BTCUSDT.PERP"].ts_recv = int(time.time() * 1000) - 600_000
    snap = store.snapshot()
    t = snap["ticks"]["BTCUSDT.PERP"]
    assert t["stale"] is False
    assert t["data_status"] == "closed"
    assert t["session"] == "closed"


def test_basis_computed():
    store = SnapshotStore(make_config())
    store.update_tick(Tick(key="BTCUSDT.PERP", source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=60000.0,
                           extra={"mark_price": 60010.0, "mark_ts": int(time.time() * 1000)}))
    store.update_tick(Tick(key="BTCUSDT.SPOT", source="binance_spot", symbol="BTCUSDT",
                           market="crypto", price=60000.0))
    t = store.snapshot()["ticks"]["BTCUSDT.PERP"]
    assert t["extra"]["basis"] == pytest.approx(10.0, abs=1e-6)
    assert t["extra"]["basis_pct"] == pytest.approx(10.0 / 60000.0 * 100, abs=1e-6)


def test_proxy_quality_preserved():
    store = SnapshotStore(make_config())
    store.update_tick(Tick(key="SPYUSDT.PROXY", source="proxy", symbol="SPYUSDT",
                           market="macro", price=500.0, quality="proxy"))
    t = store.snapshot()["ticks"]["SPYUSDT.PROXY"]
    assert t["quality"] == "proxy"
    assert t["proxy_of"] == "标普500指数"
    assert t["stale"] is False


def test_us_perps_config():
    cfg = load_config()
    assert "NVDAUSDT.PERP" in cfg.items
    it = cfg.items["NVDAUSDT.PERP"]
    assert it.market == "us_perp"
    assert it.source == "binance_tradifi"
    assert it.symbol == "NVDAUSDT"
    assert any(g.id == "us_perp:all" and g.market == "us_perp" for g in cfg.groups)
