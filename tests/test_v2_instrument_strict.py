"""DQ-03：V2 标的分辨必须严格按来源，不得放宽到其他市场。

旧实现在首选来源缺失时退到 spot/okx：请求 spot=false 却拿到现货（或 OKX
native_symbol）的序列，价格与合约差 0.04% 级别却完全不同的标的，前端无从察觉。
"""
from __future__ import annotations

from types import SimpleNamespace

from app.main import _v2_instrument, app


def _store(*items):
    return SimpleNamespace(config=SimpleNamespace(items={i.key: i for i in items}))


def _item(symbol: str, source: str):
    return SimpleNamespace(key=f"{source}:{symbol}", symbol=symbol, source=source,
                           market="spot" if source == "binance_spot" else "futures")


def test_prefers_exact_source(monkeypatch):
    monkeypatch.setattr(app.state, "store", _store(
        _item("BTCUSDT", "binance_futures"), _item("BTCUSDT", "binance_spot")), raising=False)
    inst = _v2_instrument("BTCUSDT", spot=False)
    assert inst is not None
    # Instrument 的 market_type 是 usdm_perp（USDⓈ-M 永续），不是文档里的 "futures"
    assert inst.market_type in ("futures", "usdm_perp")


def test_missing_preferred_returns_none_not_other_market(monkeypatch):
    """只有现货条目时，spot=false 必须返回 None，不能"借"现货充当合约。"""
    monkeypatch.setattr(app.state, "store",
                        _store(_item("BTCUSDT", "binance_spot")), raising=False)
    assert _v2_instrument("BTCUSDT", spot=False) is None


def test_spot_request_does_not_borrow_futures(monkeypatch):
    monkeypatch.setattr(app.state, "store",
                        _store(_item("BTCUSDT", "binance_futures")), raising=False)
    assert _v2_instrument("BTCUSDT", spot=True) is None


def test_okx_item_is_not_used_for_futures_request(monkeypatch):
    monkeypatch.setattr(app.state, "store",
                        _store(_item("BTCUSDT", "okx")), raising=False)
    assert _v2_instrument("BTCUSDT", spot=False) is None
