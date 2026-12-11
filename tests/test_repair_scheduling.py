"""修复任务的调度纪律：合并、去重、优先级、积压不齐发。

用户第 6 条要求：
- 合并重叠区间、优先本地归档、避免重复请求
- 优先级：当前可见标的/自选 > 后台巡检
第 5 条要求：
- 解禁后禁止积压任务瞬间集中释放（会二次封禁）
"""
from __future__ import annotations

import pytest

from app.kline_db import KlineStore
from app.market_data.gate import RECOVERING, RequestGate


class _Registry:
    """闸门只需要一个能回答 active_kind 的对象。"""

    def __init__(self, kind=None):
        self.kind = kind

    def active_kind(self, scope="futures"):
        return self.kind

    def snapshot(self):
        return {"bans": {}}


class _Clock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.now = t

    def __call__(self):
        return self.now

    def advance(self, s):
        self.now += s


@pytest.fixture()
def store(tmp_path):
    db = KlineStore(tmp_path / "kline.db")
    yield db
    db.close()


def test_overlapping_windows_merge_into_one_task(store):
    assert store.enqueue_repair("BTC", "3m", 1_000, 2_000, "gap") is True
    assert store.enqueue_repair("BTC", "3m", 1_500, 3_000, "gap") is False, "重叠应合并而非新增"
    stats = store.repair_stats()
    assert stats["pending"] == 1
    task = store.next_repair()
    assert (task["start_ts"], task["end_ts"]) == (1_000, 3_000), "区间应扩大到并集"


def test_same_symbol_different_market_not_merged(store):
    """Spot 与 Futures 是两条独立序列，同名也不能合并。"""
    store.enqueue_repair("BTC", "3m", 1_000, 2_000, "gap", market="futures")
    store.enqueue_repair("BTC", "3m", 1_000, 2_000, "gap", market="spot")
    assert store.repair_stats()["pending"] == 2


def test_priority_wins_over_insertion_order(store):
    store.enqueue_repair("LOWUSDT", "1h", 1_000, 2_000, "background", priority=0)
    store.enqueue_repair("CHARTUSDT", "3m", 1_000, 2_000, "visible", priority=9)
    first = store.next_repair()
    assert first["symbol"] == "CHARTUSDT", "当前可见标的必须先修"


def test_merge_raises_priority_but_keeps_backoff(store):
    """合并只扩大区间/抬优先级，不能重置退避 —— 否则 404 空转会复燃。"""
    store.enqueue_repair("BTC", "3m", 1_000, 2_000, "gap", priority=0)
    task = store.next_repair()
    store.finish_repair(task["id"], ok=False,
                        next_ts=int(9_999_999_999_000), detail="退避中")

    store.enqueue_repair("BTC", "3m", 1_000, 5_000, "gap", priority=5)
    later = [r for r in store._conn.execute(
        "SELECT priority, next_ts FROM repair_tasks WHERE symbol='BTC'")]
    assert later and later[0][0] == 5, "优先级应抬高"
    assert later[0][1] >= 9_999_999_999_000, "退避时间不能被合并清零"


def test_backlog_is_throttled_after_unban():
    """RECOVERING 阶段按比例放行：不能 100% 放行，也不能全拒。"""
    clock = _Clock()
    registry = _Registry(kind="rate_limit")
    gate = RequestGate(registry, clock=clock)
    assert gate.update() == "RATE_LIMITED"

    registry.kind = None               # 解禁
    clock.advance(11)
    assert gate.update() == RECOVERING

    allowed = 0
    total = 200
    for _ in range(total):
        clock.advance(0.1)             # 时间片抽样：0.1s 一档，覆盖 100 个槽位两轮
        if gate.allow("futures"):
            allowed += 1

    ratio = allowed / total
    assert allowed > 0, "完全不放行等于永远恢复不了"
    assert ratio < 0.6, f"解禁瞬间放行比例过高（{ratio:.0%}），会把封禁打回来"
    assert gate.release_factor() > 0.2, "观察窗内放量比例应逐步上升"


def test_release_factor_reaches_full_after_ramp():
    clock = _Clock()
    registry = _Registry(kind="rate_limit")
    gate = RequestGate(registry, clock=clock, ramp_s=90.0)
    gate.update()
    registry.kind = None
    clock.advance(11)
    gate.update()
    clock.advance(91)
    assert gate.release_factor() == 1.0
