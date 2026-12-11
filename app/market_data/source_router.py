"""行情源路由：多级降级链 + 状态机。

## 链路

```
binance_primary (cryptofeed) → binance_native (原生 WS) → okx (温备用) → 无
```

每一级都要满足「健康」才配得上接管。降级按级走，**不跳级**：

- 主源连续 `down_after` 秒不健康 → 尝试下一级；下一级也不健康就继续往下
- 恢复后从当前级逐级回退，每级都要观察 `up_after` 秒（默认 90s）
- 全部不可用 → `UNAVAILABLE`，保留最后有效数据并让上层显示过期时间

## 为什么不按 symbol 粒度做全局切换

OKX 只覆盖 BTC/ETH/SOL/HYPE 四个 base（其余没有映射，切过去也是空的）。
所以：

- **交易所级故障**（连接断了、被封）→ 整链降级，OKX 只对它有映射的标的自带数据
- **单标的异常** → 不改全局路由，由健康面板按标的显示 stale，
  避免"一个冷门标的没成交"就把全市场切走

这与文档里「不得因为单个品种异常而无条件切换全部行情」一致。

## 状态

`HEALTHY / SUSPECT / FAILOVER / UNAVAILABLE` 四个对外可见态；
中间态（第几级、为什么降级）放在 `tier` 和 `reason` 里，避免状态爆炸。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)

DEFAULT_DOWN_AFTER_S = 20.0
DEFAULT_UP_AFTER_S = 30.0
DEFAULT_TICK_S = 5.0
#: 启动宽限期：进程刚起来时各源还在建连，不能立刻判"异常"。
#: 没有这段宽限，每次重启都会先降级到 OKX，再等 90 秒观察窗切回来
#: （实测重启后 router 直接进 FAILOVER，属于假故障）。
DEFAULT_STARTUP_GRACE_S = 30.0


@dataclass
class Tier:
    """降级链上的一级。"""

    name: str
    source: Any
    activate: Optional[Callable[[], Any]] = None     # 接管时调用（如 OKX set_active(True)）
    deactivate: Optional[Callable[[], Any]] = None   # 让出时调用


class SourceRouter:
    def __init__(
        self,
        tiers: list[Tier],
        *,
        store: Any = None,
        down_after: float = DEFAULT_DOWN_AFTER_S,
        up_after: float = DEFAULT_UP_AFTER_S,
        tick: float = DEFAULT_TICK_S,
        startup_grace: float = DEFAULT_STARTUP_GRACE_S,
        clock: Callable[[], float] = time.monotonic,
        on_event: Optional[Callable[[dict], Any]] = None,
    ) -> None:
        if not tiers:
            raise ValueError("路由至少需要一级")
        self.tiers = tiers
        self.store = store
        self._down_after = float(down_after)
        self._up_after = float(up_after)
        self._tick = float(tick)
        self._startup_grace = float(startup_grace)
        self._armed_at = 0.0
        self._clock = clock

        self.tier = 0
        self.state = "HEALTHY"
        self.reason = "启动中"
        self._down_since: Optional[float] = None
        self._up_since: Optional[float] = None
        self._switches = 0
        self._history: list[dict] = []
        self._task: Optional[asyncio.Task] = None
        self._stop = False
        self._on_event = on_event

    # ---------------- 生命周期 ----------------

    async def start(self, *, spawn: bool = True) -> None:
        self._armed_at = self._clock() + self._startup_grace
        if spawn:
            self._stop = False
            self._task = asyncio.create_task(self._run(), name="source-router")
            log.info("行情路由已启用：%s（%.0fs 判定 / %.0fs 观察）",
                     " → ".join(t.name for t in self.tiers), self._down_after, self._up_after)

    async def stop(self) -> None:
        self._stop = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self.tier != 0:
            await self._deactivate(self.tiers[self.tier])

    async def _run(self) -> None:
        while not self._stop:
            try:
                await self.step()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 巡检失败不能拖垮行情
                log.warning("行情路由巡检失败: %r", exc)
            await asyncio.sleep(self._tick)

    # ---------------- 状态 ----------------

    def state_dict(self) -> dict:
        return {
            "state": self.state,
            "tier": self.tiers[self.tier].name if self.tier < len(self.tiers) else "none",
            "tier_index": self.tier,
            "chain": [t.name for t in self.tiers],
            "reason": self.reason,
            "switches": self._switches,
        }

    def history(self) -> list[dict]:
        return list(self._history)

    # ---------------- 判定 ----------------

    def _health(self, tier: Tier) -> tuple[bool, str]:
        if tier.source is None:
            return False, "no-source"
        probe = getattr(tier.source, "health", None)
        if probe is None:
            return True, "no-health"
        try:
            ok, detail = probe()
            return bool(ok), str(detail)
        except Exception as exc:  # noqa: BLE001
            return False, f"health-error: {exc}"

    async def step(self) -> str:
        """一次评估。返回动作：none / demote / promote。"""
        now = self._clock()
        current = self.tiers[self.tier]
        cur_ok, cur_detail = self._health(current)

        # 启动宽限期内只观察不切换：各源还在建连，此时判故障一定是假阳性。
        if now < self._armed_at:
            if self.tier == 0:
                self.state = "HEALTHY"
                self.reason = f"启动中（{self._armed_at - now:.0f}s 宽限）"
            return "none"

        # 已在降级态：回退看的是**上一级**是否恢复，而不是当前级。
        # （当前级本来就是健康的，否则不会在这里。）
        if self.tier > 0:
            # 回退目标 = 优先级最高且健康的那一级（降级时也会跳过死掉的中间级，
            # 回退同理：中间级还死着就直接回主源，不能卡在半路）。
            target_index = None
            for index in range(0, self.tier):
                if self._health(self.tiers[index])[0]:
                    target_index = index
                    break
            if target_index is not None:
                if self._up_since is None:
                    self._up_since = now
                if now - self._up_since >= self._up_after:
                    await self._promote(
                        now, f"{self.tiers[target_index].name} 恢复并稳定 "
                             f"{self._up_after:.0f}s", target_index)
                    return "promote"
            else:
                self._up_since = None

        if cur_ok:
            self._down_since = None
            if self.tier == 0:
                self.state = "HEALTHY"
                self.reason = f"{current.name} 正常（{cur_detail}）"
            else:
                self.state = "FAILOVER"
                self.reason = f"降级到 {current.name}（{cur_detail}），主源恢复观察中"
            return "none"

        # 当前级不健康
        if self._down_since is None:
            self._down_since = now
            self.state = "SUSPECT"
            self.reason = f"{current.name} 异常（{cur_detail}），观察中"
            return "none"
        if now - self._down_since < self._down_after:
            return "none"
        return await self._demote(
            now, f"{current.name} 连续 {self._down_after:.0f}s 异常：{cur_detail}")

    # ---------------- 迁移 ----------------

    async def _demote(self, now: float, reason: str) -> str:
        """往下找第一个健康的级别。"""
        for index in range(self.tier + 1, len(self.tiers)):
            candidate = self.tiers[index]
            ok, detail = self._health(candidate)
            if not ok:
                log.warning("降级跳过 %s（%s）", candidate.name, detail)
                continue
            previous = self.tiers[self.tier]
            if index != self.tier:
                await self._deactivate(previous)
            self.tier = index
            await self._activate(candidate)
            self.state = "FAILOVER"
            self.reason = reason
            self._down_since = None
            self._switches += 1
            self._record(previous.name, candidate.name, reason)
            self._publish()
            log.warning("行情已降级：%s → %s（%s）", previous.name, candidate.name, reason)
            return "demote"
        # 一级都不健康
        previous = self.tiers[self.tier]
        self.state = "UNAVAILABLE"
        self.reason = f"全部行情源不可用（{reason}）"
        self._record(previous.name, "none", self.reason)
        self._publish()
        log.error("行情全部不可用：%s", self.reason)
        return "none"

    async def _promote(self, now: float, reason: str, target_index: int) -> None:
        """回退到指定级别（通常是主源）。"""
        previous = self.tiers[self.tier]
        target = self.tiers[target_index]
        await self._deactivate(previous)
        self.tier = target_index
        await self._activate(target)
        self.state = "HEALTHY" if target_index == 0 else "FAILOVER"
        self.reason = reason
        self._up_since = None
        self._switches += 1
        self._record(previous.name, target.name, reason)
        self._publish()
        log.info("行情回退：%s → %s（%s）", previous.name, target.name, reason)

    async def _activate(self, tier: Tier) -> None:
        if tier.activate is None:
            return
        try:
            result = tier.activate()
            if asyncio.iscoroutine(result):
                await result
        except Exception as exc:  # noqa: BLE001
            log.warning("激活 %s 失败: %r", tier.name, exc)

    async def _deactivate(self, tier: Tier) -> None:
        if tier.deactivate is None:
            return
        try:
            result = tier.deactivate()
            if asyncio.iscoroutine(result):
                await result
        except Exception as exc:  # noqa: BLE001
            log.warning("停用 %s 失败: %r", tier.name, exc)

    def _publish(self) -> None:
        setter = getattr(self.store, "set_crypto_mode", None) if self.store else None
        if setter is None:
            return
        try:
            setter(mode="auto", active=self.tiers[self.tier].name,
                   reason=self.reason, since=int(time.time() * 1000))
        except Exception:  # noqa: BLE001
            pass

    def _record(self, previous: str, current: str, reason: str) -> None:
        event = {"ts": int(time.time() * 1000), "from": previous,
                 "to": current, "reason": reason, "state": self.state,
                 "switches": self._switches}
        self._history.append(event)
        del self._history[:-100]
        if self._on_event is not None:
            try:
                result = self._on_event(dict(event))
                if asyncio.iscoroutine(result):
                    asyncio.create_task(result)   # 告警不能阻塞路由
            except Exception as exc:  # noqa: BLE001
                log.warning("路由事件回调失败: %r", exc)
