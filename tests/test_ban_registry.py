"""限频/封禁分域登记：分类正确、域隔离、418 全域、451 不冷却、重启不丢。"""
from __future__ import annotations

import json

from app.market_data.ban_registry import BanRegistry


class _Clock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.now = t

    def __call__(self) -> float:
        return self.now


def _registry(tmp_path=None, clock=None):
    path = (tmp_path / "ban.json") if tmp_path is not None else None
    return BanRegistry(path=path, clock=clock or _Clock())


def test_429_is_rate_limit_with_retry_after():
    clock = _Clock()
    registry = _registry(clock=clock)
    rec = registry.record(429, "futures", headers={"Retry-After": "30"})
    assert rec.kind == "rate_limit"
    assert rec.until_ms == int(clock() * 1000) + 30_000
    assert registry.blocked("futures") is True


def test_418_is_ip_wide():
    """IP 封禁必须把 REST 各域一起标，不能只封当前域。"""
    registry = _registry()
    registry.record(418, "futures", text='{"msg":"banned until 1800000900000"}')
    for scope in ("futures", "spot", "coinm"):
        assert registry.blocked(scope) is True, f"{scope} 应同时被封"


def test_429_only_blocks_its_own_scope():
    registry = _registry()
    registry.record(429, "futures", headers={"Retry-After": "60"})
    assert registry.blocked("futures") is True
    assert registry.blocked("spot") is False, "现货域不该被合约限频连坐"


def test_451_recorded_but_not_cooling():
    """451 是地域限制：等没用，不该做时间冷却。"""
    registry = _registry()
    rec = registry.record(451, "futures", text="restricted location")
    assert rec is not None and rec.kind == "legal"
    assert registry.blocked("futures") is False


def test_server_error_short_cooldown():
    registry = _registry()
    rec = registry.record(503, "futures")
    assert rec.kind == "server" and registry.remaining_s("futures") <= 15


def test_unknown_status_ignored():
    assert _registry().record(404, "futures") is None


def test_first_seen_preserved_on_repeat(tmp_path):
    clock = _Clock()
    registry = _registry(tmp_path, clock)
    registry.record(429, "futures", headers={"Retry-After": "10"})
    first = registry.snapshot()["bans"]["binance:futures"]["first_seen_ms"]
    clock.now += 100
    registry.record(429, "futures", headers={"Retry-After": "10"})
    snap = registry.snapshot()["bans"]["binance:futures"]
    assert snap["first_seen_ms"] == first, "重复命中不应刷新首次时间"
    assert snap["last_seen_ms"] > first


def test_persists_across_restart(tmp_path):
    clock = _Clock()
    registry = _registry(tmp_path, clock)
    registry.record(418, "futures", text="banned until 1800000900000")

    revived = _registry(tmp_path, clock)      # 模拟后端重启
    assert revived.blocked("spot") is True
    assert revived.until_ms("futures") == 1_800_000_900_000


def test_legacy_format_migrates(tmp_path):
    path = tmp_path / "ban.json"
    path.write_text(json.dumps({"ban_until_ms": 1_800_000_500_000}), encoding="utf-8")
    registry = _registry(tmp_path, _Clock())
    assert registry.blocked("futures") and registry.blocked("spot")


def test_atomic_write_leaves_no_tmp(tmp_path):
    registry = _registry(tmp_path, _Clock())
    registry.record(429, "futures", headers={"Retry-After": "5"})
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.startswith(".ban-")]
    assert leftovers == []
    assert json.loads((tmp_path / "ban.json").read_text())["version"] == 2


def test_corrupt_file_does_not_crash(tmp_path):
    (tmp_path / "ban.json").write_text("{not json", encoding="utf-8")
    registry = _registry(tmp_path, _Clock())        # 不应抛异常
    assert registry.blocked("futures") is False
