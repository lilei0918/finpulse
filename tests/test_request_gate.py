"""请求闸门状态机测试（全离线，不碰真实交易所）。

覆盖用户要求的场景：429/418 分类、解禁探测、探测失败退避、
渐进放量、积压任务不瞬间释放。
"""
from __future__ import annotations

from app.market_data.ban_registry import BanRegistry
from app.market_data.gate import BANNED, NORMAL, RATE_LIMITED, RECOVERING, RequestGate


class _Clock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.now = t

    def __call__(self) -> float:
        return self.now

    def advance(self, s: float) -> None:
        self.now += s


def _gate(**kw):
    clock = _Clock()
    registry = BanRegistry(path=None, clock=clock)
    return RequestGate(registry, clock=clock, **kw), registry, clock


def test_starts_normal_and_allows():
    gate, _, _ = _gate()
    assert gate.state == NORMAL
    assert gate.allow() is True


def test_418_turns_banned_and_blocks():
    gate, registry, _ = _gate()
    registry.record(418, "futures", text="banned until 1800009000000")
    assert gate.update() == BANNED
    assert gate.allow() is False
    assert gate.allow(is_probe=True) is False, "封禁中连探测也不许"


def test_429_turns_rate_limited():
    gate, registry, _ = _gate()
    registry.record(429, "futures", headers={"Retry-After": "30"})
    assert gate.update() == RATE_LIMITED
    assert gate.allow() is False


def test_expiry_enters_recovering_not_normal():
    """解禁后不能直接放量，必须经过探测。"""
    gate, registry, clock = _gate(probe_interval_s=30)
    registry.record(429, "futures", headers={"Retry-After": "10"})
    assert gate.update() == RATE_LIMITED

    clock.advance(11)          # 冷却结束
    assert gate.update() == RECOVERING
    # 解禁后不立刻探：先等一个探测间隔，给交易所侧结算留余量
    assert gate.allow(is_probe=True) is False, "解禁瞬间不应马上探测"
    clock.advance(31)
    assert gate.allow(is_probe=True) is True, "间隔到了放行一次"
    assert gate.allow(is_probe=True) is False, "同周期内第二次探测应拒绝"


def test_two_successful_probes_restore_normal():
    gate, registry, clock = _gate(probe_interval_s=30, probes_to_recover=2)
    registry.record(429, "futures", headers={"Retry-After": "5"})
    gate.update()
    clock.advance(6)
    assert gate.update() == RECOVERING

    gate.report_result(True)
    assert gate.update() == RECOVERING, "一次成功还不够"
    gate.report_result(True)
    assert gate.update() == NORMAL


def test_failed_probe_backs_off_exponentially():
    gate, registry, clock = _gate(probe_interval_s=30)
    registry.record(429, "futures", headers={"Retry-After": "5"})
    gate.update()
    clock.advance(6)
    gate.update()
    assert gate.state == RECOVERING

    gate.report_result(False)
    assert gate.state == BANNED
    assert gate.probe_interval_s == 60, "失败后退避翻倍"
    gate.report_result(False)
    assert gate.probe_interval_s == 60, "非 RECOVERING 状态的回报应被忽略"


def test_backoff_capped_at_300s():
    gate, registry, clock = _gate(probe_interval_s=200)
    registry.record(429, "futures", headers={"Retry-After": "1"})
    gate.update()
    clock.advance(2)
    gate.update()
    gate.report_result(False)
    assert gate.probe_interval_s == 300


def test_release_factor_ramps_up():
    """积压任务不能瞬间释放：RECOVERING 阶段按比例慢慢放。"""
    gate, registry, clock = _gate(probe_interval_s=30, ramp_s=100)
    registry.record(429, "futures", headers={"Retry-After": "5"})
    gate.update()
    clock.advance(6)
    gate.update()
    start = gate.release_factor()
    assert 0.19 <= start <= 0.21, f"起点应约 0.2，实际 {start}"

    clock.advance(50)
    mid = gate.release_factor()
    assert mid > start

    clock.advance(60)
    assert gate.release_factor() == 1.0


def test_snapshot_exposes_recovery_progress():
    gate, registry, clock = _gate(probe_interval_s=30)
    registry.record(429, "futures", headers={"Retry-After": "5"})
    gate.update()
    clock.advance(6)
    snap = gate.snapshot()
    assert snap["state"] == RECOVERING
    assert snap["recovering"]["probe_ok"] == 0
    assert snap["recovering"]["release_factor"] <= 0.3
    assert snap["transitions"], "状态切换要留痕"


def test_ban_beats_rate_limit():
    """同时有 429 和 418 时应报 BANNED，不是 RATE_LIMITED。"""
    gate, registry, _ = _gate()
    registry.record(429, "futures", headers={"Retry-After": "5"})
    registry.record(418, "spot", text="banned until 1800009000000")
    assert gate.update() == BANNED
