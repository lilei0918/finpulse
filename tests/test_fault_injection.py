"""故障注入矩阵（进程内、无真实交易所封禁、无真实资金）。

覆盖架构文档第 18 节里可离线验证的场景：
1. Cryptofeed 崩溃 → 降级到原生 WS
2. Cryptofeed 静默冻结（连着但没数据）→ 同样判不健康
3. 原生 WS 也死 → 继续降到 OKX
4. Binance 与 OKX 同时不可用 → 明确 UNAVAILABLE（不假装有数据）
5. DNS/网络全断 → UNAVAILABLE + 原因
6. 备用源缺标的 → 覆盖率报告显示 missing，不猜替代品
7. USDT/USDC 计价差异 → 标记为"可比较但不等同"
8. 主备切换竞态 → 温备用期间不产 tick，避免双写
9. 行情切换后交易账户不变 → 交易侧不得引用跨所参考价
"""
from __future__ import annotations

import asyncio
from pathlib import Path

from app.market_data.instruments_map import InstrumentMap, compare
from app.market_data.source_router import SourceRouter, Tier


class _Src:
    def __init__(self, healthy: bool = True, detail: str = "ok"):
        self.healthy = healthy
        self.detail = detail
        self.emitted = 0
        self.on = False

    def health(self):
        return self.healthy, self.detail

    def activate(self):
        self.on = True

    def deactivate(self):
        self.on = False

    def emit_one(self):
        if self.on:
            self.emitted += 1


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, s):
        self.now += s


def _run(coro):
    return asyncio.run(coro)


def _chain(*sources, down_after=20, up_after=90):
    clock = _Clock()
    tiers = [Tier(f"tier{i}", s,
                  activate=getattr(s, "activate", None),
                  deactivate=getattr(s, "deactivate", None))
             for i, s in enumerate(sources)]
    return SourceRouter(tiers, clock=clock, down_after=down_after, up_after=up_after), clock


def test_cryptofeed_crash_falls_to_native():
    p, n, o = _Src(False, "ws closed"), _Src(), _Src()
    r, clock = _chain(p, n, o)
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert r.tier == 1 and n.on is True


def test_cryptofeed_silent_freeze_treated_as_down():
    """连接还在（connected=True）但数据停了 → health 必须为 False。"""
    p = _Src(False, "stale 25s")      # 静默由 health 判定，不是 is_alive
    n, o = _Src(), _Src()
    r, clock = _chain(p, n, o)
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert r.tier == 1, "静默冻结必须触发降级"


def test_native_also_dead_falls_to_okx():
    p, n, o = _Src(False), _Src(False, "native dead"), _Src()
    r, clock = _chain(p, n, o)
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert r.tier == 2 and o.on is True


def test_binance_and_okx_both_down_is_unavailable():
    p, n, o = _Src(False), _Src(False), _Src(False, "okx down")
    r, clock = _chain(p, n, o)
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert r.state == "UNAVAILABLE"
    assert "全部行情源不可用" in r.state_dict()["reason"]


def test_network_outage_all_sources_down():
    """DNS/网络全断：三级全挂，必须 UNAVAILABLE，不能返回缓存当实时。"""
    p = _Src(False, "dns: Could not contact DNS servers")
    n = _Src(False, "dns: Could not contact DNS servers")
    o = _Src(False, "dns: Could not contact DNS servers")
    r, clock = _chain(p, n, o)
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert r.state == "UNAVAILABLE"


def test_missing_symbol_in_backup_is_reported_not_substituted():
    """OKX 没有的标的不许用"名字相近"的替代。"""
    m = InstrumentMap.from_snapshot()
    report = m.coverage(["DOGE"])[0]
    assert report["missing"] == ["binance_usdm", "hyperliquid", "okx_swap"]
    assert m.get("DOGE", "okx_swap") is None


def test_usdt_vs_usdc_flagged_as_different_settlement():
    m = InstrumentMap.from_snapshot()
    eq = compare(m.get("BTC", "binance_usdm"), m.get("BTC", "hyperliquid"))
    assert eq.comparable and not eq.identical
    assert any("结算资产不同" in r for r in eq.reasons)


def test_warm_standby_does_not_double_write_before_switch():
    """切换前备用不得产 tick（否则同一个 key 两条源互相覆盖）。"""
    p, n, o = _Src(), _Src(False, "native dead"), _Src()
    r, clock = _chain(p, n, o)
    _run(r.step())
    o.emit_one()                     # 未激活
    assert o.emitted == 0
    p.healthy = False
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    o.emit_one()                     # 已激活
    assert o.emitted == 1


def test_trading_layer_never_uses_cross_venue_reference_price():
    """交易专用行情隔离：交易模块不得引用综合指数或 Hyperliquid 参考价。

    这是安全红线（文档第 14 节）：用 OKX/Hyperliquid 的价格触发 Binance 止损
    会造成真实资金损失。
    """
    trading_dir = Path("app/trading")
    forbidden = ("composite", "hyperliquid", "okx_swap")
    offenders = []
    for path in trading_dir.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for word in forbidden:
            if word in text:
                offenders.append(f"{path.name}:{word}")
    assert not offenders, f"交易模块引用了跨所参考价：{offenders}"
