from __future__ import annotations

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
