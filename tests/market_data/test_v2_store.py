from __future__ import annotations

import pytest

from app.market_data.model import OpenInterestPoint
from app.market_data.store import MarketDataV2Store


def test_oi_idempotent_upsert_and_order(tmp_path):
    store = MarketDataV2Store(tmp_path / "v2.db")
    points = [OpenInterestPoint(ts=1000, amount=10, value=100, source="s"),
              OpenInterestPoint(ts=2000, amount=20, value=200, source="s")]
    assert store.write_oi("binance", "usdm_perp", "BTCUSDT", "5m", points) == 2
    assert store.write_oi("binance", "usdm_perp", "BTCUSDT", "5m", points) == 2
    rows = store.oi_series("binance", "usdm_perp", "BTCUSDT", "5m")
    assert [r["ts"] for r in rows] == [1000, 2000]
    assert rows[0]["amount_unit"] == "contracts"
    assert rows[0]["native_sampling"] is True
    store.close()


def test_oi_series_isolated_by_market(tmp_path):
    store = MarketDataV2Store(tmp_path / "v2.db")
    store.write_oi("binance", "usdm_perp", "BTCUSDT", "5m",
                   [OpenInterestPoint(ts=1000, amount=10)])
    store.write_oi("okx", "okx_swap", "BTCUSDT", "5m",
                   [OpenInterestPoint(ts=1000, amount=20)])
    assert store.oi_series("binance", "usdm_perp", "BTCUSDT", "5m")[0]["amount"] == 10
    assert store.oi_series("okx", "okx_swap", "BTCUSDT", "5m")[0]["amount"] == 20
    store.close()


def test_liquidation_store_idempotent_and_stats(tmp_path):
    from app.market_data.model import LiquidationEvent
    store = MarketDataV2Store(tmp_path / "v2.db")
    event = LiquidationEvent(ts=1000, side="long", price=2, quantity=3,
                             notional=6, source="cf", exchange_event_id="e1")
    assert store.write_liquidations("binance", "usdm_perp", "BTCUSDT", [event]) == 1
    assert store.write_liquidations("binance", "usdm_perp", "BTCUSDT", [event]) == 1
    stats = store.liquidation_stats("binance", "usdm_perp", "BTCUSDT", 0, 60_000)
    assert stats["event_count"] == 1
    assert stats["long_notional"] == 6
    store.close()


def test_shadow_quote_stats_upsert(tmp_path):
    store = MarketDataV2Store(tmp_path / "v2.db")
    import time
    hour = int(time.time() * 1000) // 3_600_000 * 3_600_000
    store.record_shadow_quotes("BTCUSDT", hour_ts=hour, compared=10,
                               mismatched=0, sum_bps=2.0, max_bps=0.5,
                               last_v1=100, last_cryptofeed=100.01, last_ts=hour)
    store.record_shadow_quotes("BTCUSDT", hour_ts=hour, compared=5,
                               mismatched=1, sum_bps=1.0, max_bps=0.6,
                               last_v1=101, last_cryptofeed=101.01, last_ts=hour)
    rows = store.shadow_quote_series(hours=24 * 30)
    assert len(rows) == 1
    assert rows[0]["compared"] == 15
    assert rows[0]["mismatched"] == 1
    assert rows[0]["avg_bps"] == 0.2
    store.close()
