"""数据源订阅流构造：bookTicker 默认关闭，且不污染模块级常量。"""
from __future__ import annotations

import pytest

from app.config import DisplayItem
from app.sources.binance_futures import PERP_SYMBOLS, BinanceFuturesSource


def make_source() -> BinanceFuturesSource:
    items = [
        DisplayItem("BTCUSDT.PERP", "BTC 永续", "crypto", "binance_futures", "BTCUSDT"),
        DisplayItem("ETHUSDT.PERP", "ETH 永续", "crypto", "binance_futures", "ETHUSDT"),
    ]
    return BinanceFuturesSource(items, lambda status: None)


def test_book_ticker_is_off_by_default(monkeypatch):
    monkeypatch.delenv("FINPULSE_BOOK_TICKER", raising=False)
    monkeypatch.delenv("TBOARD_BOOK_TICKER", raising=False)
    src = make_source()
    # 前端不渲染 bid/ask，默认不订阅：/public 连接根本不会建立。
    assert src.book_symbols == set()
    assert src._public_streams(["BTCUSDT", "ETHUSDT"]) == []
    # markPrice / aggTrade / ticker 仍然订阅。
    market = src._market_streams(["BTCUSDT"])
    assert "btcusdt@markPrice@1s" in market
    assert "btcusdt@aggTrade" in market
    assert "btcusdt@ticker" in market


@pytest.mark.parametrize("value", ["1", "true", "yes", "on"])
def test_book_ticker_can_be_reenabled(monkeypatch, value):
    monkeypatch.setenv("FINPULSE_BOOK_TICKER", value)
    src = make_source()
    assert src._public_streams(["BTCUSDT", "ETHUSDT"]) == [
        "btcusdt@bookTicker",
        "ethusdt@bookTicker",
    ]


def test_book_symbols_do_not_alias_module_constant(monkeypatch):
    """add_item/remove_item 会原地修改 book_symbols，不能改到模块级 PERP_SYMBOLS。"""
    monkeypatch.setenv("FINPULSE_BOOK_TICKER", "1")
    before = set(PERP_SYMBOLS)
    src = make_source()
    src.book_symbols.discard("BTCUSDT")
    assert set(PERP_SYMBOLS) == before
    assert "BTCUSDT" in PERP_SYMBOLS
