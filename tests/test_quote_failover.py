"""报价主备切换的状态机测试。

线上事实：cryptofeed 24h 内失败 15 次（DNS 故障时连续失败），而 V2 报价存在时
原生源根本不创建、OKX 切换被显式停用 —— 报价是硬单点。这个状态机负责在
主源连续不健康时切到原生 WS，并在恢复后稳定观察再切回。
"""
from __future__ import annotations

import asyncio

from app.market_data.quote_failover import QuoteFailover


class _FakeSource:
    def __init__(self, healthy: bool = True, detail: str = "ok"):
        self.healthy = healthy
        self.detail = detail
        self.started = 0
        self.stopped = 0
        self.emitted: list = []

    def health(self):
        return self.healthy, self.detail

    async def start(self, emit):
        self.started += 1
        self.emit = emit

    async def stop(self):
        self.stopped += 1


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _run(coro):
    return asyncio.run(coro)


def _make(primary, standby, **kw):
    clock = _Clock()
    fo = QuoteFailover(primary, standby, clock=clock, **kw)
    return fo, clock


def test_short_blip_does_not_switch():
    """抖动 5 秒不切（cryptofeed 自愈通常 <15s）。"""
    primary, standby = _FakeSource(), _FakeSource()
    fo, clock = _make(primary, standby, down_after=20, up_after=90)

    primary.healthy = False
    _run(fo.step())
    clock.advance(5)
    _run(fo.step())
    assert fo.active == "primary"
    assert standby.started == 0


def test_switches_after_down_grace():
    primary, standby = _FakeSource(), _FakeSource()
    fo, clock = _make(primary, standby, down_after=20, up_after=90)

    primary.healthy = False
    _run(fo.step())
    clock.advance(21)
    action = _run(fo.step())
    assert action == "activate"
    assert fo.active == "standby"
    assert standby.started == 1
    assert fo.state()["switches"] == 1


def test_recovery_requires_observation_window():
    """主源恢复后必须观察 90 秒才切回，避免恢复瞬间又断。"""
    primary, standby = _FakeSource(), _FakeSource()
    fo, clock = _make(primary, standby, down_after=20, up_after=90)

    primary.healthy = False
    _run(fo.step())
    clock.advance(21)
    _run(fo.step())
    assert fo.active == "standby"

    primary.healthy = True
    clock.advance(30)
    _run(fo.step())
    assert fo.active == "standby", "观察期内不得切回"

    clock.advance(91)          # 从"恢复那一刻"起满 90 秒观察窗
    action = _run(fo.step())
    assert action == "deactivate"
    assert fo.active == "primary"
    assert standby.stopped == 1


def test_no_flapping_on_intermittent_primary():
    """主源反复好坏：不应连续来回切。"""
    primary, standby = _FakeSource(), _FakeSource()
    fo, clock = _make(primary, standby, down_after=20, up_after=90)

    for _ in range(6):
        primary.healthy = False
        _run(fo.step())
        clock.advance(8)          # 不到 20s
        primary.healthy = True
        _run(fo.step())
        clock.advance(8)
    assert fo.state()["switches"] == 0


def test_standby_unavailable_is_reported_not_faked():
    """备用也起不来时，不能假装切换成功。"""
    primary, standby = _FakeSource(), _FakeSource(healthy=False, detail="dns down")
    fo, clock = _make(primary, standby, down_after=20, up_after=90)

    primary.healthy = False
    _run(fo.step())
    clock.advance(21)
    _run(fo.step())
    assert fo.active == "none"
    assert "备用不可用" in fo.state()["reason"]
    assert standby.started == 0


def test_standby_emit_routes_to_store():
    """备用源的 tick 必须交给主流程的 store，否则切过去也没有数据落地。"""
    class _Store:
        def __init__(self):
            self.ticks = []
            self.modes = []

        def update_tick(self, tick):
            self.ticks.append(tick)

        def set_crypto_mode(self, **kw):
            self.modes.append(kw)

    store = _Store()
    primary, standby = _FakeSource(), _FakeSource()
    clock = _Clock()
    fo = QuoteFailover(primary, standby, store=store, clock=clock,
                       down_after=20, up_after=90)

    primary.healthy = False
    _run(fo.step())
    clock.advance(21)
    _run(fo.step())

    standby.emit("tick-1")
    assert store.ticks == ["tick-1"]
    assert store.modes and store.modes[-1]["active"] == "standby"
