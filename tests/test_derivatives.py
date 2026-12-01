"""衍生品存储与强平解析。"""

from __future__ import annotations

import time

import pytest

from app.derivatives import DerivativeStore, parse_force_order


@pytest.fixture()
def store(tmp_path):
    s = DerivativeStore(tmp_path / "deriv.db")
    yield s
    s.close()


def test_oi_roundtrip_and_order(store):
    base = 1_796_000_000_000
    store.record_oi("BTCUSDT", [(base, 100.0, 1_000_000.0), (base + 300_000, 110.0, None)])
    rows = store.oi_series("BTCUSDT", base)
    assert [r["oi"] for r in rows] == [100.0, 110.0]
    assert rows[1]["oi_value"] is None, "缺失值必须是 None，不能是 0"
    assert store.oi_latest("BTCUSDT")["oi"] == 110.0


def test_oi_upsert_is_idempotent(store):
    base = 1_796_000_000_000
    store.record_oi("BTCUSDT", [(base, 100.0, None)])
    store.record_oi("BTCUSDT", [(base, 120.0, None)])
    rows = store.oi_series("BTCUSDT")
    assert len(rows) == 1 and rows[0]["oi"] == 120.0


def test_funding_roundtrip(store):
    base = 1_796_000_000_000
    store.record_funding("BTCUSDT", [(base, 0.0001, 60000.0), (base + 28_800_000, -0.0002, None)])
    rows = store.funding_series("BTCUSDT")
    assert len(rows) == 2
    assert rows[1]["rate"] == pytest.approx(-0.0002)
    assert rows[1]["mark_price"] is None


def test_liquidation_stats_split_sides(store):
    now = int(time.time() * 1000)
    store.record_liquidations([
        {"id": "a", "symbol": "BTCUSDT", "ts": now - 60_000, "side": "long",
         "price": 60000.0, "qty": 0.01, "notional": 600.0},
        {"id": "b", "symbol": "BTCUSDT", "ts": now - 30_000, "side": "short",
         "price": 60100.0, "qty": 0.02, "notional": 1202.0},
    ])
    stats = store.liquidation_stats("BTCUSDT", now - 3_600_000, 60_000)
    assert stats["long_notional"] == pytest.approx(600.0)
    assert stats["short_notional"] == pytest.approx(1202.0)
    assert stats["total_notional"] == pytest.approx(1802.0)
    assert stats["largest_single"] == pytest.approx(1202.0)
    assert stats["event_count"] == 2
    assert stats["coverage_start"] is not None
    assert "不等于全市场" in stats["note"]


def test_liquidation_dedup(store):
    now = int(time.time() * 1000)
    event = {"id": "dup", "symbol": "ETHUSDT", "ts": now, "side": "long",
             "price": 3000.0, "qty": 1.0, "notional": 3000.0}
    store.record_liquidations([event])
    store.record_liquidations([event])
    assert len(store.liquidations("ETHUSDT", 0)) == 1


def test_coverage_start_set_once(store):
    store.ensure_coverage_start(1000)
    store.ensure_coverage_start(2000)
    assert store.coverage_start() == 1000


def test_prune_respects_retention(store):
    now = int(time.time() * 1000)
    old = now - 400 * 86_400_000
    store.record_oi("BTCUSDT", [(old, 1.0, None), (now, 2.0, None)])
    store.record_liquidations([
        {"id": "old", "symbol": "BTCUSDT", "ts": old, "side": "long",
         "price": 1.0, "qty": 1.0, "notional": 1.0},
    ])
    result = store.prune(now)
    assert result["oi_deleted"] == 1
    assert result["liquidations_deleted"] == 1
    assert len(store.oi_series("BTCUSDT")) == 1


def test_parse_force_order_maps_sides():
    long_event = parse_force_order({
        "e": "forceOrder",
        "E": 1_796_000_000_000,
        "o": {"s": "BTCUSDT", "S": "SELL", "p": "60000", "q": "0.5", "T": 1_796_000_000_000},
    })
    short_event = parse_force_order({
        "e": "forceOrder",
        "E": 1_796_000_000_100,
        "o": {"s": "BTCUSDT", "S": "BUY", "p": "60100", "q": "0.2", "T": 1_796_000_000_100},
    })
    assert long_event["side"] == "long", "SELL 表示多单被强平"
    assert short_event["side"] == "short", "BUY 表示空单被强平"
    assert long_event["notional"] == pytest.approx(30_000.0)
    assert parse_force_order({"e": "aggTrade"}) is None


def test_stats_shape(store):
    stats = store.stats()
    assert stats["oi_rows"] == 0
    assert "size_mb" in stats
    assert stats["coverage_start"] is None
