"""路由事件 → 告警：切换/全挂都要通知，且带冷却去重。"""
from __future__ import annotations

import asyncio

from app.market_data.source_router import SourceRouter, Tier


class _Src:
    def __init__(self, healthy=True):
        self.healthy = healthy

    def health(self):
        return self.healthy, "ok"


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def advance(self, s):
        self.now += s


def _run(coro):
    return asyncio.run(coro)


def test_demote_emits_event():
    events = []
    clock = _Clock()
    p, n = _Src(False), _Src(True)
    r = SourceRouter([Tier("binance_primary", p), Tier("binance_native", n)],
                     clock=clock, down_after=20, up_after=90,
                     on_event=events.append)
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert len(events) == 1
    assert events[0]["from"] == "binance_primary"
    assert events[0]["to"] == "binance_native"
    assert events[0]["state"] == "FAILOVER"


def test_promote_emits_recovery_event():
    events = []
    clock = _Clock()
    p, n = _Src(False), _Src(True)
    r = SourceRouter([Tier("binance_primary", p), Tier("binance_native", n)],
                     clock=clock, down_after=20, up_after=90,
                     on_event=events.append)
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    p.healthy = True
    _run(r.step())
    clock.advance(91)
    _run(r.step())
    assert len(events) == 2
    assert events[1]["to"] == "binance_primary"


def test_all_down_emits_unavailable():
    events = []
    clock = _Clock()
    p, n = _Src(False), _Src(False)
    r = SourceRouter([Tier("a", p), Tier("b", n)], clock=clock,
                     down_after=20, up_after=90, on_event=events.append)
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert events and events[-1]["state"] == "UNAVAILABLE"


def test_event_callback_failure_does_not_break_router():
    clock = _Clock()
    p, n = _Src(False), _Src(True)

    def boom(_event):
        raise RuntimeError("callback broken")

    r = SourceRouter([Tier("a", p), Tier("b", n)], clock=clock,
                     down_after=20, up_after=90, on_event=boom)
    _run(r.step())
    clock.advance(21)
    _run(r.step())
    assert r.tier == 1, "回调抛异常不能影响路由本身"
