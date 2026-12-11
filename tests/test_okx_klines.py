"""OKX K 线解析与落库测试。

两个容易出错的点：
1. 单位：`vol` 是张数（BTC 1 张=0.01），必须用 `volCcy` 当成交量
2. 收盘：`confirm != "1"` 的根必须 closed=False，否则后续更新会被拒
3. 命名空间：只能写 market="okx_swap"，绝不能进 market="futures"
"""
from __future__ import annotations

from app.market_data import okx_klines as ok


def _row(ts: int, close: float, confirm: str = "1") -> list:
    # [ts, o, h, l, c, vol(张), volCcy(币), volCcyQuote(额), confirm]
    return [str(ts), "100", "110", "90", str(close), "150", "1.5", "150.0", confirm]


def test_bar_mapping_uses_uppercase_hours():
    assert ok.bar_param("1h") == "1H"
    assert ok.bar_param("4h") == "4H"
    assert ok.bar_param("1d") == "1D"
    assert ok.bar_param("3m") == "3m"
    assert ok.bar_param("7m") is None, "不支持的周期必须返回 None，不能猜"


def test_volume_uses_coin_quantity_not_contracts():
    parsed = ok.parse_rows([_row(1000, 105)])
    bar = parsed[0]
    assert bar["v"] == 1.5, "成交量必须是 volCcy（币），不是 vol（张=150）"
    assert bar["quote_volume"] == 150.0
    assert bar["closed"] is True


def test_unclosed_bar_marked_false():
    parsed = ok.parse_rows([_row(1000, 105, confirm="0")])
    assert parsed[0]["closed"] is False


def test_rows_sorted_and_bad_rows_skipped():
    parsed = ok.parse_rows([_row(3000, 1), _row(1000, 1), ["bad"], _row(2000, 1)])
    assert [r["ts"] for r in parsed] == [1000, 2000, 3000]


def test_stage_rows_shape():
    rows = ok.to_stage_rows(ok.parse_rows([_row(1000, 105)]))
    assert len(rows) == 1 and len(rows[0]) == 10
    assert rows[0][0] == 1000 and rows[0][4] == 105.0 and rows[0][5] == 1.5


class _FakeStore:
    def __init__(self):
        self.calls = []

    def stage_bars(self, symbol, interval, rows, *, source, closed, market):
        rows = list(rows)
        self.calls.append({"symbol": symbol, "interval": interval,
                           "n": len(rows), "source": source,
                           "closed": closed, "market": market})
        return len(rows)


def test_persist_uses_okx_namespace_and_splits_by_closed():
    store = _FakeStore()
    svc = ok.OkxKlineService(store, mapping=None)
    bars = ok.parse_rows([_row(1000, 1, "1"), _row(2000, 2, "0")])
    written = svc._persist("BTC", "3m", bars)
    assert written == 2
    markets = {c["market"] for c in store.calls}
    assert markets == {"okx_swap"}, "绝不能写进 futures 命名空间"
    closed_flags = {c["closed"] for c in store.calls}
    assert closed_flags == {True, False}, "收盘/未收盘必须分开写"
    assert all(c["source"] == "okx" for c in store.calls)


# ---------------- WS 流 ----------------

def _stream():
    from app.market_data.okx_klines import OkxKlineStream
    store = _FakeStore()
    svc = ok.OkxKlineService(store, mapping=None)
    st = OkxKlineStream(svc, [("BTC-USDT-SWAP", "3m")])
    return st, store


def test_stream_channels_use_okx_bar_names():
    st, _ = _stream()
    assert st.channels() == [{"channel": "candle3m", "instId": "BTC-USDT-SWAP"}]


def test_stream_message_persists_unclosed_bar():
    st, store = _stream()
    st.handle_message({
        "arg": {"channel": "candle3m", "instId": "BTC-USDT-SWAP"},
        "data": [_row(1796960880000, 46549.2, confirm="0")],
    })
    assert store.calls and store.calls[-1]["closed"] is False
    assert store.calls[-1]["market"] == "okx_swap"
    assert store.calls[-1]["symbol"] == "BTC-USDT-SWAP"
    assert st._bars == 1


def test_stream_ignores_other_channels():
    st, store = _stream()
    st.handle_message({"arg": {"channel": "tickers", "instId": "BTC-USDT-SWAP"},
                       "data": [_row(1, 1)]})
    st.handle_message({"arg": {}, "data": []})
    assert store.calls == []


def test_interval_reverse_mapping():
    assert ok._interval_of("candle1H") == "1h"
    assert ok._interval_of("candle3m") == "3m"
    assert ok._interval_of("candle7m") is None


# ---------------- 缺口 ----------------

def test_missing_slots_detects_hole():
    step = 180_000
    ts = [0, step, step * 3, step * 4]      # 缺 step*2
    assert ok.missing_slots(ts, "3m") == [step * 2]


def test_missing_slots_ignores_leading_gap():
    """序列从哪开始是覆盖范围问题，不算缺口（否则永远补不完）。"""
    step = 180_000
    assert ok.missing_slots([step * 10, step * 11], "3m") == []


def test_missing_slots_unknown_interval_returns_empty():
    assert ok.missing_slots([0, 1000], "7m") == []


def test_missing_slots_empty_or_single():
    assert ok.missing_slots([], "3m") == []
    assert ok.missing_slots([0], "3m") == []
