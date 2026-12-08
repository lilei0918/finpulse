from __future__ import annotations

import pytest

from app.market_data.freqtrade_adapter import FreqtradeHistoryAdapter


def test_disabled_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("FINPULSE_FREQTRADE_ENABLED", raising=False)
    adapter = FreqtradeHistoryAdapter(tmp_path, executable="/bin/true")
    assert adapter.enabled is False


def test_command_does_not_enable_fill_up(tmp_path):
    adapter = FreqtradeHistoryAdapter(tmp_path, executable="/opt/freqtrade")
    cmd = adapter.download_command(exchange="binance", pair="BTC/USDT:USDT",
                                   timeframe="5m", timerange="20261201-20261208")
    assert "--data-format-ohlcv" in cmd
    assert "feather" in cmd
    assert not any("fill" in part or "erase" in part for part in cmd)


def test_find_history_file(tmp_path):
    adapter = FreqtradeHistoryAdapter(tmp_path)
    target = tmp_path / "BTC_USDT_USDT-5m.feather"
    target.write_bytes(b"")
    assert adapter.find_history_file(pair="BTC/USDT:USDT", timeframe="5m") == target


def test_import_feather_to_kline_store(tmp_path):
    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    from app.kline_db import KlineStore
    datadir = tmp_path / "data"
    futures = datadir / "futures"
    futures.mkdir(parents=True)
    frame = pd.DataFrame({
        "date": pd.to_datetime(["2026-12-01T00:00:00Z", "2026-12-01T00:05:00Z"]),
        "open": [1.0, 1.1], "high": [2.0, 2.2], "low": [0.5, 0.6],
        "close": [1.5, 1.6], "volume": [10.0, 11.0],
    })
    frame.to_feather(futures / "BTC_USDT_USDT-5m-futures.feather")
    adapter = FreqtradeHistoryAdapter(datadir, executable="/bin/true")
    db = KlineStore(tmp_path / "kline.db")
    result = adapter.import_to_kline_store(db, pair="BTC/USDT:USDT", timeframe="5m")
    assert result["ok"] is True
    assert result["bars"] == 2
    assert len(db.load_recent("BTCUSDT", "5m", 10, market="futures")) == 2
    db.close()
