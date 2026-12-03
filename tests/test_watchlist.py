from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import watchlist
from app.config import DisplayItem, _load_user_watchlist
from app.news import symbols as news_symbols


@pytest.fixture(autouse=True)
def _isolated_watchlist(tmp_path: Path, monkeypatch):
    p = tmp_path / "watchlist.json"
    monkeypatch.setenv("TBOARD_WATCHLIST_PATH", str(p))
    news_symbols.symbol_aliases.cache_clear()
    news_symbols._matchers.cache_clear()
    yield p
    news_symbols.symbol_aliases.cache_clear()
    news_symbols._matchers.cache_clear()


def test_watchlist_add_remove(_isolated_watchlist: Path):
    assert watchlist.load() == {"binance": [], "refs": [], "order": [], "stocks": []}
    watchlist.add("binance", {"ticker": "ACN", "name": "埃森哲"})
    watchlist.add("binance", {"ticker": "ACN", "name": "重复"})
    watchlist.add_ref("NVDAUSDT.PERP")
    data = watchlist.load()
    assert len(data["binance"]) == 1
    assert data["binance"][0]["name"] == "埃森哲"
    assert data["refs"] == ["NVDAUSDT.PERP"]
    assert data["order"] == ["ACNUSDT.WATCH", "NVDAUSDT.PERP"]
    assert _isolated_watchlist.exists()
    assert oct(_isolated_watchlist.stat().st_mode & 0o777) == "0o600"
    assert watchlist.remove("binance", "ACN") is True
    assert watchlist.remove("binance", "ACN") is False
    assert watchlist.has("binance", "ACN") is False
    assert watchlist.remove_ref("NVDAUSDT.PERP") is True
    assert watchlist.load()["order"] == []


def test_config_merges_user_watchlist(_isolated_watchlist: Path):
    watchlist.add("binance", {"ticker": "ACN", "name": "埃森哲"})
    items, group = _load_user_watchlist()
    assert group.id == "user:watchlist"
    assert group.keys == ["ACNUSDT.WATCH"]
    assert items["ACNUSDT.WATCH"].source == "binance_tradifi"
    assert items["ACNUSDT.WATCH"].symbol == "ACNUSDT"


def test_config_merges_builtin_refs(_isolated_watchlist: Path):
    builtin = DisplayItem(
        key="NVDAUSDT.PERP", label="英伟达", market="us_perp",
        source="binance_tradifi", symbol="NVDAUSDT",
    )
    watchlist.add_ref("NVDAUSDT.PERP")
    watchlist.add("binance", {"ticker": "SOL", "name": "Solana", "source": "crypto"})
    items, group = _load_user_watchlist({"NVDAUSDT.PERP": builtin})
    assert group.keys == ["NVDAUSDT.PERP", "SOLUSDT.WATCH"]
    assert "NVDAUSDT.PERP" not in items  # 内置项不重复创建
    assert items["SOLUSDT.WATCH"].source == "binance_futures"
    assert items["SOLUSDT.WATCH"].market == "crypto"


def test_dynamic_stock_add_remove_and_config_merge(_isolated_watchlist: Path):
    row = watchlist.add_stock({
        "key": "NFLX.US", "source": "global_stock", "symbol": "NFLX",
        "market": "us", "label": "奈飞",
    })
    assert row["key"] == "NFLX.US"
    assert watchlist.has_stock("NFLX.US") is True
    assert watchlist.load()["order"] == ["NFLX.US"]
    items, group = _load_user_watchlist()
    assert group.keys == ["NFLX.US"]
    assert items["NFLX.US"].source == "global_stock"
    assert items["NFLX.US"].symbol == "NFLX"
    assert watchlist.remove_stock("NFLX.US") is True
    assert watchlist.remove_stock("NFLX.US") is False
    assert watchlist.load()["stocks"] == []


def test_seed_default_favorites(_isolated_watchlist: Path):
    watchlist.seed_defaults()
    assert watchlist.load()["refs"] == list(watchlist.DEFAULT_FAVORITES)
    # 二次调用不会重复写入
    watchlist.seed_defaults()
    assert watchlist.load()["refs"] == list(watchlist.DEFAULT_FAVORITES)


def test_set_order_preserves_entries(_isolated_watchlist: Path):
    watchlist.add("binance", {"ticker": "ACN", "name": "埃森哲"})
    watchlist.add("binance", {"ticker": "SOL", "name": "Solana", "source": "crypto"})
    watchlist.add_ref("NVDAUSDT.PERP")
    order = ["SOLUSDT.WATCH", "NVDAUSDT.PERP", "ACNUSDT.WATCH"]
    saved = watchlist.set_order(order)
    assert saved == order
    assert watchlist.load()["order"] == order


def test_news_symbols_include_user_watchlist(_isolated_watchlist: Path):
    watchlist.add("binance", {"ticker": "ABNB", "name": "爱彼迎", "source": "tradifi"})
    news_symbols.symbol_aliases.cache_clear()
    news_symbols._matchers.cache_clear()
    assert news_symbols.normalize_symbol("ABNBUSDT") == "ABNB"
    assert "ABNB" in news_symbols.match("Airbnb raises guidance; 爱彼迎预订创新高")
    news_symbols.register_alias("ABNB", "爱彼迎", "Airbnb")
    assert news_symbols.normalize_symbol("ABNB") == "ABNB"
