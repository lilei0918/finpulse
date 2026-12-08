from __future__ import annotations

from app.derivatives import DerivativeStore
from app.market_data.migrate import migrate_legacy_derivatives
from app.market_data.store import MarketDataV2Store


def test_migration_is_idempotent_and_unit_explicit(tmp_path):
    legacy = DerivativeStore(tmp_path / "derivatives.db")
    legacy.record_oi("BTCUSDT", [(1000, 10.0, 100.0), (2000, 11.0, 110.0)])
    legacy.record_funding("BTCUSDT", [(1000, 0.0001, 100.0)])
    legacy.record_liquidations([{
        "id": "e1", "symbol": "BTCUSDT", "ts": 1000, "side": "long",
        "price": 100.0, "qty": 2.0, "notional": 200.0,
    }])
    legacy.close()
    v2 = MarketDataV2Store(tmp_path / "v2.db")
    dry = migrate_legacy_derivatives(legacy.path, v2, dry_run=True)
    assert dry["totals"]["oi"] == 2 and dry["totals"]["oi_written"] == 0
    first = migrate_legacy_derivatives(legacy.path, v2, dry_run=False)
    second = migrate_legacy_derivatives(legacy.path, v2, dry_run=False)
    assert first["totals"]["oi_written"] == 2
    assert second["totals"]["oi_written"] == 2  # upsert, no duplicate rows
    rows = v2.oi_series("binance", "usdm_perp", "BTCUSDT", "5m")
    assert len(rows) == 2
    assert rows[0]["amount_unit"] == "contracts"
    assert rows[0]["source"] == "v1-migrated"
    assert rows[0]["native_sampling"] is True
    v2.close()
