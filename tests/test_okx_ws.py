"""OKX 温备用行情源测试（固定 payload，不联网）。

要点：
- 温备用期间**不写主行情**（active=False 时 emit 不触发）
- 激活后才供数，且价格/来源/时间正确
- 静默超时要被判定为不健康（不能只看 connected）
- 只有能映射到 OKX 合约的核心标的才订阅
"""
from __future__ import annotations

import time

from app.market_data.instruments_map import InstrumentMap
from app.sources.okx_ws import OkxSwapSource


class _Item:
    def __init__(self, symbol: str, key: str, market: str = "crypto"):
        self.symbol = symbol
        self.key = key
        self.market = market


def _source(active: bool = False) -> tuple[OkxSwapSource, list]:
    emitted: list = []
    src = OkxSwapSource([], lambda status: None, InstrumentMap.from_snapshot(),
                        core_bases=("BTC", "ETH", "SOL", "HYPE"))
    src.sync_items([
        _Item("BTCUSDT.PERP", "btc"),
        _Item("ETHUSDT.PERP", "eth"),
        _Item("DOGEUSDT.PERP", "doge"),      # 不在核心集合
        _Item("NVDAUSDT.PERP", "nvda"),      # 不在核心集合
    ])
    src._emit = emitted.append
    src.active = active
    return src, emitted


def _tickers(inst: str, price: str, ts: str = "1796900000000") -> dict:
    return {"arg": {"channel": "tickers", "instId": inst},
            "data": [{"instId": inst, "last": price, "ts": ts,
                      "bidPx": price, "askPx": price}]}


def test_only_core_mapped_symbols_subscribe():
    src, _ = _source()
    assert sorted(src.inst_ids) == ["BTC", "ETH"]
    args = src.streams()
    assert {a["instId"] for a in args} == {"BTC-USDT-SWAP", "ETH-USDT-SWAP"}


def test_warm_standby_does_not_emit():
    """温备用必须闭嘴：否则会和 Binance 抢同一个展示位。"""
    src, emitted = _source(active=False)
    src.handle_message(_tickers("BTC-USDT-SWAP", "48000.5"))
    assert emitted == []
    assert src._prices["BTC"] == 48000.5, "内部仍要更新，供路由判断"


def test_active_source_emits_okx_tick():
    src, emitted = _source(active=True)
    src.handle_message(_tickers("BTC-USDT-SWAP", "48000.5", ts="1796900000123"))
    assert len(emitted) == 1
    tick = emitted[0]
    assert tick.source == "okx"
    assert tick.price == 48000.5
    assert tick.ts_exchange == 1796900000123
    assert tick.extra["okx_inst"] == "BTC-USDT-SWAP"
    assert tick.extra["price_type"] == "trade"


def test_mark_price_is_labelled_not_mixed_with_trade():
    """标记价与成交价不能混用，必须在 extra 里标出来。"""
    src, emitted = _source(active=True)
    src.handle_message({"arg": {"channel": "mark-price", "instId": "ETH-USDT-SWAP"},
                        "data": [{"instId": "ETH-USDT-SWAP", "markPx": "3012.5",
                                  "ts": "1796900000999"}]})
    assert emitted[0].extra["price_type"] == "mark"


def test_unknown_channel_and_bad_price_are_ignored():
    src, emitted = _source(active=True)
    src.handle_message({"arg": {"channel": "books", "instId": "BTC-USDT-SWAP"},
                        "data": [{"instId": "BTC-USDT-SWAP"}]})
    src.handle_message(_tickers("BTC-USDT-SWAP", "abc"))
    assert emitted == []


def test_silence_makes_health_false_even_if_connected():
    src, _ = _source()
    src._connected = True
    src._last_msg = int((time.time() - 30) * 1000)   # 30 秒前
    ok, detail = src.health()
    assert ok is False and "stale" in detail

    src._last_msg = int(time.time() * 1000)
    ok, detail = src.health()
    assert ok is True and "ok" in detail


def test_set_active_toggles_emission():
    src, emitted = _source(active=False)
    src.set_active(True)
    src.handle_message(_tickers("BTC-USDT-SWAP", "48100"))
    assert len(emitted) == 1
    src.set_active(False)
    src.handle_message(_tickers("BTC-USDT-SWAP", "48200"))
    assert len(emitted) == 1
