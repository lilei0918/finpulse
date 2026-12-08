from __future__ import annotations

import time

from app.market_data.cutover import evaluate_quote_cutover
from app.market_data.store import MarketDataV2Store


def make_store(tmp_path):
    store = MarketDataV2Store(tmp_path / "v2.db")
    now_hour = int(time.time() * 1000) // 3_600_000 * 3_600_000
    for i in range(168):
        store.record_shadow_quotes(
            "BTCUSDT", hour_ts=now_hour - i * 3_600_000, compared=100,
            mismatched=0, sum_bps=40.0, max_bps=1.0,
            last_v1=100, last_cryptofeed=100, last_ts=now_hour - i * 3_600_000,
        )
    return store


def test_cutover_gate_ready_with_7d_clean_evidence(tmp_path):
    store = make_store(tmp_path)
    report = evaluate_quote_cutover(store, hours=168, min_compared=10_000)
    assert report["ready"] is True
    assert report["mismatch_rate"] == 0
    assert report["compared"] == 16800
    assert report["shadow_hours"] == 168
    store.close()


def test_cutover_gate_reports_blockers(tmp_path):
    store = MarketDataV2Store(tmp_path / "v2.db")
    now = int(time.time() * 1000) // 3_600_000 * 3_600_000
    store.record_shadow_quotes("BTCUSDT", hour_ts=now, compared=100,
                               mismatched=2, sum_bps=50, max_bps=10,
                               last_v1=100, last_cryptofeed=101, last_ts=now)
    report = evaluate_quote_cutover(store, hours=168, min_compared=10_000)
    assert report["ready"] is False
    assert len(report["blockers"]) >= 2
    store.close()
