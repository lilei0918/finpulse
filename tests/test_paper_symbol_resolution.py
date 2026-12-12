"""模拟盘标的解析门禁。

线上问题：用户在配置里加了 Anthropic 合约，下单却被拒「无可用行情」。
真实代码是 ANTUSDT、ticker 是 ANT、显示名是 Anthropic —— 模拟盘只按 symbol
精确查价，名字永远查不到。这组用例把"名字/代码/带计价后缀"三种写法都钉住。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import DisplayItem  # noqa: E402
from app.paper_trading import PaperTradingEngine  # noqa: E402


class _Cfg:
    def __init__(self, items):
        self.items = {it.key: it for it in items}


class _Store:
    """最小替身：只要 prices() 与 config.items（解析器只用这两个）。"""

    def __init__(self, tick_keys, items):
        self._keys = tick_keys
        self.config = _Cfg(items)

    def prices(self):
        return {key: (100.0, False, True) for key in self._keys}


def _engine(tick_keys, items):
    engine = PaperTradingEngine.__new__(PaperTradingEngine)  # 跳过 __init__ 的落盘
    engine.store = _Store(tick_keys, items)
    return engine


ITEM = DisplayItem(
    key="ANTUSDT.PERP", label="Anthropic", market="us_perp",
    source="binance_tradifi", symbol="ANTUSDT",
)


def test_resolves_chinese_label_and_ticker():
    engine = _engine(["ANTUSDT.PERP"], [ITEM])
    for raw in ("Anthropic", "ANTHROPIC", "anthropic", "ANT", "ant"):
        assert engine.resolve_symbol(raw) == "ANTUSDT", raw


def test_resolves_symbol_with_quote_suffix():
    """ANTHROPICUSDT 这种"名字+计价单位"的写法也要能落到真实代码。"""
    engine = _engine(["ANTUSDT.PERP"], [ITEM])
    assert engine.resolve_symbol("ANTHROPICUSDT") == "ANTUSDT"
    assert engine.resolve_symbol("ANT-USD") == "ANTUSDT"


def test_exact_symbol_wins_over_other_tick_keys():
    """同时存在 ANT 与 ANTUSDT 行情键时，必须收敛到注册表代码，避免持仓被拆成两个品种。"""
    engine = _engine(["ANTUSDT.PERP", "ANT"], [ITEM])
    assert engine.resolve_symbol("ANT") == "ANTUSDT"
    assert engine.resolve_symbol("ANTHROPIC") == "ANTUSDT"


def test_unknown_symbol_passes_through():
    """解析不出来时原样返回，交给上层给出"无可用行情"，不要瞎猜。"""
    engine = _engine(["BTCUSDT.PERP"], [ITEM])
    assert engine.resolve_symbol("NOSUCHCOIN") == "NOSUCHCOIN"
    assert engine.resolve_symbol("") == ""


def test_short_prefix_does_not_match_everything():
    """单字符/双字符前缀不能全量命中（否则 'A' 会解析成任意以 A 开头的标的）。"""
    items = [
        DisplayItem(key="AAPLUSDT.PERP", label="苹果", market="us_perp", source="binance_tradifi", symbol="AAPLUSDT"),
        DisplayItem(key="AMZNUSDT.PERP", label="亚马逊", market="us_perp", source="binance_tradifi", symbol="AMZNUSDT"),
    ]
    engine = _engine(["AAPLUSDT.PERP", "AMZNUSDT.PERP"], items)
    assert engine.resolve_symbol("A") == "A"
