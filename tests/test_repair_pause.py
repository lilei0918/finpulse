"""封禁期间修复队列必须"暂停但不丢任务"。

用户要求（第 3 条）：封禁期间暂停历史修复，任务不得丢失、不得持续空转、
不得重复入队；未受影响的 WS / 本地归档 / OKX 容灾应继续工作。
"""
from __future__ import annotations

import asyncio

from app.kline_repair import KlineRepairQueue


class _FakeDB:
    def __init__(self, tasks):
        self.tasks = list(tasks)
        self.consumed = 0
        self.finished = []

    def next_repair(self):
        if not self.tasks:
            return None
        self.consumed += 1
        return self.tasks.pop(0)

    def finish_repair(self, task_id, ok, next_ts=None, detail=""):
        self.finished.append((task_id, ok, detail))

    def repair_stats(self):
        return {"pending": len(self.tasks), "running": 0, "done": 0}


class _Limiter:
    def is_banned(self):
        return False


class _Gate:
    def __init__(self, allow_state=True):
        self.allow_state = allow_state
        self.calls = 0

    def allow(self, scope="futures"):
        self.calls += 1
        return self.allow_state

    state = "BANNED"


async def _tick_once(queue, sleeps):
    """驱动几次循环后取消。

    注意 fake_sleep 必须 `await asyncio.sleep(0)` 让出控制权：
    如果替身直接 return，封禁分支的 `while True` 就变成一个没有 await
    的紧循环，事件循环被独占、task 连取消点都没有 —— 整个测试会挂死
    （实测被 SIGKILL）。真实 asyncio.sleep 天然挂起，所以这是测试替身
    的语义问题，不是生产缺陷。
    """
    task = asyncio.create_task(queue._run())
    for _ in range(3):
        await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def test_blocked_gate_pauses_without_consuming_tasks():
    db = _FakeDB([{"id": 1, "symbol": "BTCUSDT", "interval": "3m",
                   "start_ts": 0, "end_ts": 1, "market": "futures"}])
    gate = _Gate(allow_state=False)
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        await asyncio.sleep(0)      # 必须挂起：模拟真实 sleep 的让出行为

    queue = KlineRepairQueue(db, _Limiter(), gate=gate, sleep=fake_sleep,
                             poll_interval=5.0)
    asyncio.run(_tick_once(queue, sleeps))

    assert db.consumed == 0, "封禁期间不得取任务（取了就会发请求）"
    assert db.tasks, "任务必须留在队列里"
    assert queue.stats.get("paused_banned", 0) >= 1
    assert sleeps and sleeps[0] <= 5.0, "暂停时应低频轮询，不能空转"


def test_allowed_gate_consumes_task():
    db = _FakeDB([{"id": 1, "symbol": "BTCUSDT", "interval": "3m",
                   "start_ts": 0, "end_ts": 1, "market": "futures"}])
    gate = _Gate(allow_state=True)
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        await asyncio.sleep(0)

    queue = KlineRepairQueue(db, _Limiter(), gate=gate, sleep=fake_sleep,
                             poll_interval=5.0)
    asyncio.run(_tick_once(queue, sleeps))
    assert db.consumed == 1, "放行时应正常取任务"


def test_health_reports_paused_state():
    db = _FakeDB([])
    queue = KlineRepairQueue(db, _Limiter(), gate=_Gate(allow_state=False))
    payload = queue.health()
    assert payload["gate_state"] == "BANNED"
    assert payload["paused"] is True


def test_no_gate_keeps_old_behaviour():
    """没接闸门时行为不变（兼容既有一条一测试）。"""
    db = _FakeDB([])
    queue = KlineRepairQueue(db, _Limiter())
    assert "paused" not in queue.health()
