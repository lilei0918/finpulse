"""Binance 请求闸门：把"封禁登记"变成可判定的状态机。

## 为什么要单独一层

`BanRegistry` 只回答"现在某域封没封"。真正要控的是**能不能发请求**，
而且解禁瞬间不能所有积压任务一起冲出去（会把封禁再打回来）。

## 状态

```
NORMAL ──429──▶ RATE_LIMITED ──冷却结束──▶ RECOVERING ──探测成功──▶ NORMAL
   │                  │                          │
   └────418───────────┴──────────▶ BANNED ──解禁──▶ RECOVERING
```

- `FAILOVER` 不是闸门状态，是路由状态；`snapshot()` 里一起给，避免前端拼两处
- `RECOVERING` 期间**只放行单一探测**（每 `probe_interval_s` 一次），
  连续 `probes_to_recover` 次成功才回 `NORMAL`；探测失败退避翻倍
- `BANNED` 期间一律 `allow()=False`：任务保留在队列里，不丢不空转

## 渐进恢复

`release_factor()` 在 RECOVERING 阶段从 0.2 爬到 1.0（观察窗 `ramp_s`），
调用方按这个比例放行积压任务，避免"解禁即洪峰"。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional

from .ban_registry import SCOPES

NORMAL = "NORMAL"
RATE_LIMITED = "RATE_LIMITED"
BANNED = "BANNED"
RECOVERING = "RECOVERING"

#: 探测节奏：解禁后第一次探测前先等这么久（给交易所侧结算留余量）。
DEFAULT_PROBE_INTERVAL_S = 30.0
#: 连续多少次探测成功才认为真的恢复。
DEFAULT_PROBES_TO_RECOVER = 2
#: 渐进放量窗口：这段时间内 release_factor 从 0.2 线性升到 1.0。
DEFAULT_RAMP_S = 90.0


@dataclass
class RequestGate:
    registry: Any
    clock: Any = field(default=time.time)
    probe_interval_s: float = DEFAULT_PROBE_INTERVAL_S
    probes_to_recover: int = DEFAULT_PROBES_TO_RECOVER
    ramp_s: float = DEFAULT_RAMP_S

    state: str = NORMAL
    _probe_ok: int = 0
    _probe_fail: int = 0
    _next_probe_at: float = 0.0
    _entered_at: float = 0.0
    _recover_started_at: float = 0.0
    _transitions: list[dict] = field(default_factory=list)

    # ---------------- 状态推进 ----------------

    def update(self) -> str:
        """按登记表刷新状态。返回当前状态。"""
        now = self.clock()
        kinds = {self.registry.active_kind(scope) for scope in SCOPES} \
            if self.registry is not None else set()
        banned = bool(kinds & {"ip_ban", "forbidden"})
        limited = "rate_limit" in kinds

        if banned:
            return self._to(BANNED, now, self._ban_reason())
        if limited:
            return self._to(RATE_LIMITED, now, "429 限频中")
        if self.state in (BANNED, RATE_LIMITED):
            # 解禁/冷却结束：进入探测模式，不直接放量
            self._recover_started_at = now
            self._next_probe_at = now + self.probe_interval_s
            self._probe_ok = 0
            return self._to(RECOVERING, now, "冷却结束，等待探测")
        if self.state == RECOVERING:
            if self._probe_ok >= self.probes_to_recover:
                return self._to(NORMAL, now, "探测通过，恢复正常")
            return self.state
        return self.state

    def _ban_reason(self) -> str:
        if self.registry is None:
            return "封禁中"
        try:
            rec = self.registry.snapshot()["bans"].get("binance:futures")
        except Exception:  # noqa: BLE001
            return "封禁中"
        if not rec:
            return "封禁中"
        return f"{rec['kind']} 剩余 {rec['remaining_s']:.0f}s"

    def _to(self, state: str, now: float, reason: str) -> str:
        if state == self.state:
            return state
        self._transitions.append({
            "ts": int(now * 1000), "from": self.state, "to": state, "reason": reason,
        })
        del self._transitions[:-50]
        self.state = state
        self._entered_at = now
        return state

    # ---------------- 放行判定 ----------------

    def allow(self, scope: str = "futures", *, is_probe: bool = False) -> bool:
        """能不能发请求。BANNED/RATE_LIMITED 一律 False。"""
        state = self.update()
        if state in (BANNED, RATE_LIMITED):
            return False
        if state == NORMAL:
            return True

        now = self.clock()
        if is_probe:
            if now >= self._next_probe_at:
                self._next_probe_at = now + self.probe_interval_s
                return True
            return False
        # RECOVERING 非探测请求：按放量比例随机放行，避免整齐的洪峰
        factor = self.release_factor()
        if factor >= 1.0:
            return True
        # 用时间片做确定性抽样（可测，不用随机数）
        slot = int(now * 10) % 100
        return slot < int(factor * 100)

    def report_result(self, ok: bool) -> None:
        """探测结果回报。失败则退避翻倍并回到 BANNED/RATE_LIMITED。"""
        now = self.clock()
        if self.state != RECOVERING:
            return
        if ok:
            self._probe_ok += 1
            self._probe_fail = 0
            if self._probe_ok >= self.probes_to_recover:
                self._to(NORMAL, now, "探测通过")
            return
        self._probe_fail += 1
        self._probe_ok = 0
        # 指数退避：30 → 60 → 120 → 240（上限 300）
        self.probe_interval_s = min(300.0, max(30.0, self.probe_interval_s * 2))
        self._next_probe_at = now + self.probe_interval_s
        self._to(BANNED, now, f"探测失败第 {self._probe_fail} 次，退避 {self.probe_interval_s:.0f}s")

    def release_factor(self) -> float:
        """RECOVERING 阶段的渐进放量比例（0.2 → 1.0）。"""
        if self.state != RECOVERING:
            return 1.0
        elapsed = max(0.0, self.clock() - self._recover_started_at)
        return min(1.0, 0.2 + 0.8 * (elapsed / max(1.0, self.ramp_s)))

    # ---------------- 观测 ----------------

    def snapshot(self, *, failover: bool = False) -> dict:
        now = self.clock()
        return {
            "state": self.update(),
            "failover": bool(failover),
            "reason": self._ban_reason() if self.state == BANNED else "",
            "recovering": {
                "probe_ok": self._probe_ok,
                "probe_fail": self._probe_fail,
                "next_probe_in_s": max(0.0, round(self._next_probe_at - now, 1)),
                "release_factor": round(self.release_factor(), 2),
            } if self.state == RECOVERING else None,
            "transitions": list(self._transitions[-5:]),
        }
