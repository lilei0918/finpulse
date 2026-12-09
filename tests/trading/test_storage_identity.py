"""存储身份与交易库持久化强度。

这两条都是「看起来一切正常、出事才发现账不对」的类型：

1. 便携目录（外置盘）未挂载时数据目录会静默回退，交易库换了一本账；
2. WAL + synchronous=NORMAL 在掉电时会丢掉刚提交的订单记录。
"""
from __future__ import annotations

import sqlite3

import pytest

from app.paths import portable_missing, portable_root
from app.trading.repository import TradingRepository
from app.trading.service import TradingService, TradingServiceError


def test_trading_db_uses_full_synchronous_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("FINPULSE_TRADING_DB_SYNCHRONOUS", raising=False)
    monkeypatch.delenv("TBOARD_TRADING_DB_SYNCHRONOUS", raising=False)
    repo = TradingRepository(tmp_path / "trading.db")
    mode = repo._conn.execute("PRAGMA synchronous").fetchone()[0]
    assert mode == 2, "交易台账默认必须是 FULL（2），不能是 NORMAL（1）"
    repo.close()


def test_trading_db_synchronous_can_be_relaxed_explicitly(tmp_path, monkeypatch):
    monkeypatch.setenv("FINPULSE_TRADING_DB_SYNCHRONOUS", "NORMAL")
    repo = TradingRepository(tmp_path / "trading.db")
    assert repo._conn.execute("PRAGMA synchronous").fetchone()[0] == 1
    repo.close()


def test_trading_db_synchronous_rejects_unknown_value(tmp_path, monkeypatch):
    monkeypatch.setenv("FINPULSE_TRADING_DB_SYNCHRONOUS", "whatever")
    repo = TradingRepository(tmp_path / "trading.db")
    assert repo._conn.execute("PRAGMA synchronous").fetchone()[0] == 2
    repo.close()


def test_portable_dir_configured_but_missing_is_detected(tmp_path, monkeypatch):
    missing = tmp_path / "not-mounted" / "FinPulse"
    monkeypatch.setenv("FINPULSE_PORTABLE_DIR", str(missing))
    assert portable_root() is None
    assert portable_missing() is True

    # 真正的数据盘：有 portable.json + 用户数据，才算可用
    real = tmp_path / "FinPulse"
    real.mkdir()
    (real / "portable.json").write_text("{}", encoding="utf-8")
    (real / "watchlist.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("FINPULSE_PORTABLE_DIR", str(real))
    assert portable_root() == real
    assert portable_missing() is False


def test_unconfigured_portable_dir_is_not_degraded(tmp_path, monkeypatch):
    monkeypatch.delenv("FINPULSE_PORTABLE_DIR", raising=False)
    monkeypatch.delenv("TBOARD_PORTABLE_DIR", raising=False)
    assert portable_missing() is False
    repo = TradingRepository(tmp_path / "trading.db")
    svc = TradingService(repo=repo)
    assert svc.storage["degraded"] is False
    assert svc.storage["portable_expected"] is None
    repo.close()


@pytest.mark.asyncio
async def test_missing_portable_dir_blocks_new_orders_but_allows_reduce_only(tmp_path, monkeypatch):
    monkeypatch.setenv("FINPULSE_PORTABLE_DIR", str(tmp_path / "unmounted" / "FinPulse"))
    repo = TradingRepository(tmp_path / "trading.db")
    price = 100.0
    now_ms = 1_700_000_000_000
    svc = TradingService(repo=repo, price_provider=lambda symbol: (price, now_ms))
    from app.trading.adapters.paper import PaperAdapter
    svc.register_adapter(PaperAdapter(repo, lambda symbol: (price, now_ms)))

    assert svc.storage["degraded"] is True
    assert "便携数据目录" in svc.storage["reason"]

    # 开仓被拦，且原因可读（不是笼统的"交易未启用"）
    with pytest.raises(TradingServiceError) as excinfo:
        svc._require_trading("paper")
    assert "storage degraded" in str(excinfo.value)

    # 平仓不受影响：盘没挂上时用户仍然必须能把自己的仓位关掉
    svc._require_trading("paper", reduce_only=True)

    status = svc.status()
    assert status["storage"]["degraded"] is True
    assert status["storage"]["db_path"].endswith("trading.db")
    repo.close()
