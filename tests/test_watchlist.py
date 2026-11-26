from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import watchlist
from app.config import _load_user_watchlist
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
    assert watchlist.load() == {"binance": [], "futu": []}
    watchlist.add("binance", {"ticker": "ACN", "name": "埃森哲"})
    watchlist.add("binance", {"ticker": "ACN", "name": "重复"})
    watchlist.add("futu", {"code": "US.ABNB", "name": "爱彼迎"})
    data = watchlist.load()
    assert len(data["binance"]) == 1
    assert data["binance"][0]["name"] == "埃森哲"
    assert data["futu"][0]["code"] == "US.ABNB"
    assert _isolated_watchlist.exists()
    assert oct(_isolated_watchlist.stat().st_mode & 0o777) == "0o600"
    assert watchlist.remove("binance", "ACN") is True
    assert watchlist.remove("binance", "ACN") is False
    assert watchlist.has("futu", "US.ABNB")


def test_config_merges_user_watchlist(_isolated_watchlist: Path):
    watchlist.add("binance", {"ticker": "ACN", "name": "埃森哲"})
    watchlist.add("futu", {"code": "US.ABNB", "name": "爱彼迎"})
    items, group = _load_user_watchlist()
    assert group.id == "user:watchlist"
    assert group.keys == ["ACNUSDT.WATCH", "US.ABNB.WATCH"]
    assert items["ACNUSDT.WATCH"].source == "binance_tradifi"
    assert items["ACNUSDT.WATCH"].symbol == "ACNUSDT"
    assert items["US.ABNB.WATCH"].source == "futu"
    assert items["US.ABNB.WATCH"].market == "us"


def test_news_symbols_include_user_watchlist(_isolated_watchlist: Path):
    watchlist.add("futu", {"code": "US.ABNB", "name": "爱彼迎"})
    news_symbols.symbol_aliases.cache_clear()
    news_symbols._matchers.cache_clear()
    assert news_symbols.normalize_symbol("US.ABNB") == "ABNB"
    assert "ABNB" in news_symbols.match("Airbnb raises guidance; 爱彼迎预订创新高")
    news_symbols.register_alias("ABNB", "爱彼迎", "Airbnb")
    assert news_symbols.normalize_symbol("ABNB") == "ABNB"
