"""K 线兜底纪律：只在 Binance 完全没有数据时才给 OKX，且必须标注来源。

三条硬约束：
1. 不拼接（OKX 只给自己连续序列）
2. 不进缓存（避免下次被当成 Binance 命中）
3. source 必须是 okx-swap（前端据此显示「OKX」）
"""
from __future__ import annotations

import re
from pathlib import Path

MAIN = Path("app/main.py").read_text(encoding="utf-8")


def test_fallback_marks_source_as_okx_swap():
    assert '"okx-swap"' in MAIN, "兜底必须标注 okx-swap，否则 UI 会说谎"


def test_fallback_never_writes_cache():
    """兜底路径里不得出现 cache.put(...okx...)。"""
    assert not re.search(r'cache\.put\([^)]*"okx', MAIN), \
        "OKX 兜底不能写缓存，否则下次会被当成 Binance 命中"


def test_fallback_only_after_stale_check():
    """顺序必须是：无数据 → 陈旧缓存 → OKX，避免几秒抖动就跳源。"""
    stale = MAIN.index('return _kline_response(hit[1], hit[2], "stale")')
    okx = MAIN.index("_okx_swap_bars(symbol, interval, limit)")
    assert stale < okx, "OKX 兜底必须排在陈旧缓存之后"


def test_symbol_base_only_strips_quote_suffix():
    from app.main import _symbol_base
    assert _symbol_base("BTCUSDT") == "BTC"
    assert _symbol_base("1000PEPEUSDT") == "1000PEPE"
    assert _symbol_base("ETHUSDC") == "ETH"
    assert _symbol_base("NVDAUSDT") == "NVDA", "不做模糊映射，映射不到就返回 None"


def test_okx_swap_bars_builds_rows(monkeypatch):
    """helper 本身能返回 K 线行（12 列格式，时间/收盘时间正确）。"""
    import asyncio
    import app.main as m

    class _Map:
        def get(self, base, venue):
            return type("R", (), {"native_symbol": "BTC-USDT-SWAP",
                                  "tradable": True})() if base == "BTC" else None

    class _Svc:
        def inst_id(self, base):
            return "BTC-USDT-SWAP" if base == "BTC" else None

        async def refresh(self, *a, **k):
            return 0

    class _DB:
        def load_bars(self, inst, interval, market=None):
            return {1_000: [1_000, 10.0, 12.0, 9.0, 11.0, 5.0, 50.0]}

    class _State:
        kline_db = _DB()
        http = None
        okx_klines = _Svc()

    monkeypatch.setattr(m, "_instrument_map", lambda: _Map(), raising=False)
    monkeypatch.setattr(m.app, "state", _State(), raising=False)
    rows = asyncio.run(m._okx_swap_bars("BTCUSDT", "3m", 10))
    assert rows and len(rows[0]) == 12
    assert rows[0][:6] == [1_000, 10.0, 12.0, 9.0, 11.0, 5.0]
    assert rows[0][6] == 1_000 + 180_000 - 1, "收盘时间 = ts + 周期 - 1"


def test_okx_swap_bars_returns_none_for_unmapped(monkeypatch):
    import asyncio
    import app.main as m

    class _Map:
        def get(self, base, venue):
            return None

    class _Svc:
        def inst_id(self, base):
            return None

    class _State:
        kline_db = None
        http = None
        okx_klines = _Svc()

    monkeypatch.setattr(m, "_instrument_map", lambda: _Map(), raising=False)
    monkeypatch.setattr(m.app, "state", _State(), raising=False)
    assert asyncio.run(m._okx_swap_bars("DOGEUSDT", "3m", 10)) is None
