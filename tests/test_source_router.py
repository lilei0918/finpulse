"""三级行情路由测试：cryptofeed → 原生 WS → OKX。

要求（来自架构文档）：
- 按级降级，不跳级；下一级不健康就继续往下
- 恢复后逐级回退，每级都要观察窗
- 全部不可用要明确 UNAVAILABLE，不能假装正常
- 间歇故障不得来回切换
"""
from __future__ import annotations

import asyncio

from app.market_data.source_router import SourceRouter, Tier


class _Src:
    def __init__(self, healthy: bool = True, detail: str = "ok"):
        self.healthy = healthy
        self.detail = detail
        self.on = False
        self.starts = 0
        self.stops = 0

    def health(self):
        return self.healthy, self.detail

    def activate(self):
        self.on = True
        self.starts += 1

    def deactivate(self):
        self.on = False
        self.stops += 1


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, s):
        self.now += s


def _run(coro):
    return asyncio.run(coro)


def _router(primary, native, okx, **kw):
    clock = _Clock()
    tiers = [
        Tier("binance_primary", primary),
        Tier("binance_native", native, activate=native.activate,
             deactivate=native.deactivate),
        Tier("okx", okx, activate=okx.activate, deactivate=okx.deactivate),
    ]
    return SourceRouter(tiers, clock=clock, **kw), clock


def test_healthy_stays_on_primary():
    p, n, o = _Src(), _Src(), _Src()
    r, clock = _router(p, n, o, down_after=20, up_after=90)
    _run(r.step())
    assert r.state == "HEALTHY" and r.tier == 0
    assert n.starts == 0 and o.starts == 0


def test_demotes_to_native_first():
    p, n, o = _Src(), _Src(), _Src()
    r, clock = _router(p, n, o, down_after=20, up_after=90)
    p.healthy = False
    _run(r.step())
    assert r.state == "SUSPECT"
    clock.advance(21)
    _run(r.step())
    assert r.state == "FAILOVER"
    assert r.state_dict()["tier"] == "binance_native"
    assert n.starts == 1 and o.starts == 0, "不跳级：先走原生 WS"


def test_skips_unhealthy_tier_to_okx():
    """原生 WS 也不可用时直接落到 OKX，而不是卡在中间。"""
    p, n, o = _Src(), _Src(healthy=False, detail="native dead"), _Src()
    r, clock = _router(p, n, o, down_after=20, up_after=90)
    p.healthy = False
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert r.state_dict()["tier"] == "okx"
    assert o.starts == 1 and n.starts == 0


def test_all_down_is_unavailable():
    p, n, o = _Src(), _Src(healthy=False), _Src(healthy=False)
    r, clock = _router(p, n, o, down_after=20, up_after=90)
    p.healthy = False
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert r.state == "UNAVAILABLE"
    assert "全部行情源不可用" in r.state_dict()["reason"]


def test_recovery_promotes_one_tier_at_a_time():
    p, n, o = _Src(), _Src(), _Src()
    r, clock = _router(p, n, o, down_after=20, up_after=90)
    p.healthy = False
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert r.state_dict()["tier"] == "binance_native"

    p.healthy = True
    _run(r.step())          # 路由首次观察到主源健康 → 开始计时
    clock.advance(91)       # 满 90s 观察窗
    _run(r.step())
    assert r.tier == 0, "观察期满回退到主源"
    assert n.stops == 1


def test_no_flapping_on_intermittent_primary():
    p, n, o = _Src(), _Src(), _Src()
    r, clock = _router(p, n, o, down_after=20, up_after=90)
    for _ in range(6):
        p.healthy = False
        _run(r.step())
        clock.advance(8)
        p.healthy = True
        _run(r.step())
        clock.advance(8)
    assert r.state_dict()["switches"] == 0


def test_okx_deactivated_when_primary_returns():
    """回退时必须把 OKX 关掉，否则两条路径同时供数。"""
    p, n, o = _Src(), _Src(healthy=False), _Src()
    r, clock = _router(p, n, o, down_after=20, up_after=90)
    p.healthy = False
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert o.on is True

    p.healthy = True
    _run(r.step())
    clock.advance(91)
    _run(r.step())
    assert o.on is False, "OKX 必须让出"


def test_startup_grace_prevents_false_failover():
    """进程刚起时各源还在建连，不能立刻降级（实测重启后直接进 FAILOVER）。"""
    p, n = _Src(False, "connecting"), _Src()
    clock = _Clock()
    r = SourceRouter([Tier("binance_primary", p), Tier("binance_native", n)],
                     clock=clock, down_after=20, up_after=90, startup_grace=30)
    _run(r.start(spawn=False))
    for _ in range(5):          # 30 秒内反复巡检
        _run(r.step())
        clock.advance(6)
    assert r.tier == 0, "宽限期内不得降级"
    assert n.starts == 0

    clock.advance(31)           # 过宽限期后仍然异常 → 正常降级
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert r.tier == 1
