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
    assert tick.extra["change_5m_valid"] is True
    assert store.snapshot()["ticks"]["BTCUSDT.PERP"]["extra"]["change_5m"] == pytest.approx(10.0)


def test_five_minute_same_millisecond_uses_last_base(monkeypatch):
    now = [2_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())
    key = "BTCUSDT.PERP"

    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=100.0))
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=105.0))
    now[0] += 300_000
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=110.0))

    # 同一毫秒的最后一笔才是五分钟基准，不能让前面 100 的样本抢先。
    assert store._ticks[key].extra["change_5m"] == pytest.approx((110.0 / 105.0 - 1) * 100)


@pytest.mark.parametrize("delta,expected", [
    (300_000, 10.0),
    (330_000, 10.0),
    (330_001, None),
])
def test_five_minute_exact_window_boundaries(monkeypatch, delta, expected):
    now = [3_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())
    key = "BTCUSDT.PERP"
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=100.0))
    now[0] += delta
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=110.0))
    value = store._ticks[key].extra.get("change_5m")
    if expected is None:
        assert value is None
    else:
        assert value == pytest.approx(expected)


def test_five_minute_gap_and_metric_only_update(monkeypatch):
    now = [4_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())
    key = "BTCUSDT.PERP"
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=100.0))

    # 只有指标、没有价格：不应推进 5m 历史。
    now[0] += 300_000
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", extra={"funding_rate": 0.0001}))
    assert "change_5m" not in store._ticks[key].extra

    now[0] += 1_000
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=110.0))
    assert store._ticks[key].extra["change_5m"] == pytest.approx(10.0)
    assert store._ticks[key].extra["change_5m_valid"] is True

    # 断流超过 6 分钟：旧样本已被淘汰，不产生新的 5m 值。
    # 与旧实现一致，上一笔有效值保留到下一次有效更新，不主动删除。
    now[0] += 400_000
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=120.0))
    assert store._ticks[key].extra["change_5m"] == pytest.approx(10.0)
    assert store._ticks[key].extra["change_5m_valid"] is False


def test_five_minute_valid_flag_tracks_current_baseline(monkeypatch):
    now = [7_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())
    key = "BTCUSDT.PERP"
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT", market="crypto", price=100.0))
    assert store._ticks[key].extra["change_5m_valid"] is False
    now[0] += 300_000
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT", market="crypto", price=110.0))
    assert store._ticks[key].extra["change_5m"] == pytest.approx(10.0)
    assert store._ticks[key].extra["change_5m_valid"] is True
    now[0] += 660_000
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT", market="crypto", price=120.0))
    # 旧值保留给旧调用方，但本次没有五分钟基准，valid 必须变 false。
    assert store._ticks[key].extra["change_5m"] == pytest.approx(10.0)
    assert store._ticks[key].extra["change_5m_valid"] is False


def test_remove_and_readd_keeps_five_minute_history(monkeypatch):
    now = [5_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())
    key = "BTCUSDT.PERP"
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=100.0))
    store.remove_item(key)
    now[0] += 300_000
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=110.0))
    assert store._ticks[key].extra["change_5m"] == pytest.approx(10.0)


def test_low_frequency_history_is_compacted(monkeypatch):
    now = [6_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())
    key = "BTCUSDT.PERP"
    for i in range(1_000):
        now[0] += 1_000
        store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                               market="crypto", price=100.0 + i * 0.01))
    # 6 分钟窗口约 360 个样本；压缩允许在 1–2 倍窗口之间摆动。
    assert len(store._price_history[key]) <= 720


def test_high_frequency_ticks_are_sampled_not_appended(monkeypatch):
    """同一秒内数百笔成交只保留一个样本；5m 涨跌幅仍按最新价与基准价计算。"""
    now = [7_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())
    key = "BTCUSDT.PERP"

    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=100.0))
    for i in range(400):
        now[0] += 2  # 400 笔 / 0.8 秒
        store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                               market="crypto", price=100.0 + i * 0.001))
    # 不到 1 秒：只刷新最新样本，历史长度保持 1。
    assert len(store._price_history[key]) == 1

    now[0] += 1_000
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=101.0))
    assert len(store._price_history[key]) == 2

    now[0] += 300_000
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=110.0))
    assert store._ticks[key].extra["change_5m"] == pytest.approx((110.0 / 101.0 - 1) * 100)


def test_clock_rollback_matches_legacy_scan(monkeypatch):
    """回拨后下一笔顺时更新不能跳过队首本应终止扫描的样本。"""
    now = [1_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())
    key = "BTCUSDT.PERP"
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=100.0))
    now[0] = 900_000
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=105.0))
    now[0] = 1_200_000
    store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                           market="crypto", price=110.0))
    # 旧实现从队首 1,000,000 起第一个样本已 > five_ago(900,000)，因此无基准。
    assert "change_5m" not in store._ticks[key].extra
    assert store.snapshot()["ticks"][key]["extra"].get("change_5m") is None


def test_clock_rollback_keeps_legacy_behavior_for_later_ticks(monkeypatch):
    """回拨造成的乱序会一直保留，后续更新仍按旧实现的队首扫描。"""
    now = [2_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())
    key = "BTCUSDT.PERP"
    expected = None
    for ts, price, want in (
        (2_000_000, 100.0, None),
        (1_900_000, 101.0, None),
        (2_300_000, 102.0, None),
        (2_600_000, 103.0, pytest.approx((103.0 / 102.0 - 1) * 100)),
        (2_900_000, 104.0, pytest.approx((104.0 / 103.0 - 1) * 100)),
    ):
        now[0] = ts
        store.update_tick(Tick(key=key, source="binance_futures", symbol="BTCUSDT",
                               market="crypto", price=price))
        if want is not None:
            expected = want
        value = store._ticks[key].extra.get("change_5m")
        if expected is None:
            assert value is None
        else:
            assert value == expected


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
