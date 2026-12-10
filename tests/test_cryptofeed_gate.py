"""cryptofeed 可完全关闭：AGPL 合规兜底。

cryptofeed 是 AGPL-3.0（+§7(b) 附加署名），对"对外提供服务/分发"有传染性。
关闭它只影响**报价**，K 线走自有 Binance WS，本来就不经 cryptofeed。
"""
from __future__ import annotations

from pathlib import Path

from app.main import resolve_quotes_mode


def test_v2_without_cryptofeed_degrades_to_off():
    assert resolve_quotes_mode("v2", cryptofeed_enabled=False) == ("off", True)


def test_v2_with_cryptofeed_keeps_mode():
    assert resolve_quotes_mode("v2", cryptofeed_enabled=True) == ("v2", False)


def test_v1_unaffected_by_switch():
    assert resolve_quotes_mode("v1", cryptofeed_enabled=False) == ("v1", False)
    assert resolve_quotes_mode("", cryptofeed_enabled=False) == ("", False)


def test_lifespan_uses_the_helper():
    src = Path("app/main.py").read_text(encoding="utf-8")
    assert "resolve_quotes_mode(" in src
    # env() 自带 FINPULSE_ 前缀，写成 env("FINPULSE_CRYPTOFEED") 会读不到
    assert 'env("CRYPTOFEED", "1")' in src
    # 只看"带默认值的调用形式"，注释里提到变量名是允许的
    assert 'env("FINPULSE_CRYPTOFEED", "1")' not in src


def test_realtime_shadow_is_gated_too():
    """实时影子流（RealtimeShadow）也基于 cryptofeed，必须一起受开关控制。"""
    src = Path("app/main.py").read_text(encoding="utf-8")
    assert 'and cryptofeed_enabled):' in src, "RealtimeShadow 启动条件必须包含开关"


def test_kline_path_does_not_import_cryptofeed():
    """K 线链路（futures_klines / kline_*）不得依赖 cryptofeed。"""
    for name in ("futures_klines.py",):
        text = (Path("app/sources") / name).read_text(encoding="utf-8")
        assert "cryptofeed" not in text, f"{name} 不应依赖 cryptofeed"
    for name in ("kline_db.py", "kline_archive.py", "kline_repair.py",
                 "kline_consistency.py", "kline_integrity.py"):
        text = (Path("app") / name).read_text(encoding="utf-8")
        assert "cryptofeed" not in text, f"{name} 不应依赖 cryptofeed"
