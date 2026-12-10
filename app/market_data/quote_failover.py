"""报价主备切换：V2 报价（cryptofeed）失效 → 原生 Binance WS，恢复后切回。

## 为什么需要这个模块

`build_sources()` 里是 `futures = v2_quotes or BinanceFuturesSource(...)`：
V2 报价存在时，**原生源根本不创建**。而 `main.py` 又把 `CryptoFailover`
置空（"V2 quote source 活跃，OKX 自动切换已停用"）。两者叠加的结果是：

    cryptofeed 一挂 → 没有任何替代路径

实测 cryptofeed 在 DNS 故障时会连续失败（24h 内 15 次
`unhandled errors in a TaskGroup`），所以这不是理论风险。

## 为什么不直接用 OKX

OKX 源目前只有 REST tickers（2s 轮询）、`manual_only=True`，且缺少标的覆盖
映射。跨交易所切换会引入"同一 symbol 不同合约"的错配风险，必须先做品种映射。
本模块只做**同交易所内的降级**（cryptofeed → 原生 WS），零错配风险；
跨交易所留到品种映射矩阵完成后再接。

## 判定口径

- 主源健康 = `source.health()` 返回 True（内部看 connected + 末条消息新鲜度）
- 连续 `down_after` 秒不健康才切（避免网络抖动导致来回切）
- 主源恢复后观察 `up_after` 秒才切回（避免恢复瞬间又断）
- 切回前先停备用，避免两条路径同时写同一个 key
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)

#: 连续不健康多久才切换到备用（秒）。cryptofeed 断线通常 15s 内自愈，
#: 20s 能滤掉抖动，又不会让报价停太久。
DEFAULT_DOWN_AFTER_S = 20.0
#: 主源恢复后观察多久才切回（秒）。
DEFAULT_UP_AFTER_S = 90.0
#: 巡检间隔（秒）。
DEFAULT_TICK_S = 5.0


class QuoteFailover:
    """同交易所内的报价降级控制器（cryptofeed ↔ 原生 WS）。"""

    def __init__(
        self,
        primary: Any,
        standby: Any,
        *,
        store: Any = None,
        down_after: float = DEFAULT_DOWN_AFTER_S,
        up_after: float = DEFAULT_UP_AFTER_S,
        tick: float = DEFAULT_TICK_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.primary = primary
        self.standby = standby
        self.store = store
        self._down_after = float(down_after)
        self._up_after = float(up_after)
        self._tick = float(tick)
        self._clock = clock

        self.active = "primary"          # primary | standby | none
        self.reason = "启动中"
        self._down_since: Optional[float] = None
        self._up_since: Optional[float] = None
        self._standby_running = False
        self._switches = 0
        self._history: list[dict] = []
        self._task: Optional[asyncio.Task] = None
        self._stop = False

    # ---------------- 生命周期 ----------------

    async def start(self, *, spawn: bool = True) -> None:
        if spawn:
            self._stop = False
            self._task = asyncio.create_task(self._run(), name="quote-failover")
            log.info("报价主备切换已启用：cryptofeed → 原生 WS（%.0fs 判定，%.0fs 观察）",
                     self._down_after, self._up_after)

    async def stop(self) -> None:
        self._stop = True
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self._standby_running:
            await self._stop_standby("shutdown")

    async def _run(self) -> None:
        while not self._stop:
            try:
                await self.step()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 巡检失败不能拖垮行情
                log.warning("报价切换巡检失败: %r", exc)
            await asyncio.sleep(self._tick)

    # ---------------- 对外状态 ----------------

    def state(self) -> dict:
        return {
            "active": self.active,
            "reason": self.reason,
            "switches": self._switches,
            "standby_running": self._standby_running,
        }

    def history(self) -> list[dict]:
        return list(self._history)

    # ---------------- 决策 ----------------

    def _healthy(self, source: Any) -> tuple[bool, str]:
        if source is None:
            return False, "no-source"
        probe = getattr(source, "health", None)
        if probe is None:
            return True, "no-health"
        try:
            ok, detail = probe()
            return bool(ok), str(detail)
        except Exception as exc:  # noqa: BLE001
            return False, f"health-error: {exc}"

    async def step(self) -> str:
        """一次评估。返回动作：none / activate / deactivate。"""
        now = self._clock()
        primary_ok, primary_detail = self._healthy(self.primary)

        if primary_ok:
            self._down_since = None
            if self._up_since is None:
                self._up_since = now
            if self.active == "standby" and now - self._up_since >= self._up_after:
                await self._deactivate(now, f"主源恢复并稳定 {self._up_after:.0f}s")
                return "deactivate"
            if self.active != "standby":
                self.active = "primary"
                self.reason = f"主源正常（{primary_detail}）"
            return "none"

        # 主源不健康
        self._up_since = None
        if self._down_since is None:
            self._down_since = now
            self.reason = f"主源异常（{primary_detail}），观察中"
            return "none"
        if now - self._down_since < self._down_after:
            return "none"
        if self.active == "standby":
            standby_ok, standby_detail = self._healthy(self.standby)
            self.reason = (f"备用供数中（{standby_detail}）" if standby_ok
                           else f"备用也异常（{standby_detail}）")
            return "none"
        await self._activate(now, f"主源连续 {self._down_after:.0f}s 异常：{primary_detail}")
        return "activate"

    # ---------------- 执行 ----------------

    async def _activate(self, now: float, reason: str) -> None:
        standby_ok, detail = self._healthy(self.standby)
        if not standby_ok:
            # 备用起不来就不要假装切换成功：保持 primary 状态但把原因说清楚，
            # 由上层（健康面板/告警）呈现"无可用报价源"。
            self.reason = f"需要切换但备用不可用（{detail}）"
            self.active = "none"
            self._publish()
            log.warning("报价降级失败：%s", self.reason)
            return
        await self._start_standby()
        previous = self.active
        self.active = "standby"
        self.reason = reason
        self._switches += 1
        self._record(previous, "standby", reason, now)
        self._publish()
        log.warning("报价已降级到原生 Binance WS：%s", reason)

    async def _deactivate(self, now: float, reason: str) -> None:
        await self._stop_standby(reason)
        previous = self.active
        self.active = "primary"
        self.reason = reason
        self._switches += 1
        self._record(previous, "primary", reason, now)
        self._publish()
        log.info("报价已切回 cryptofeed：%s", reason)

    async def _start_standby(self) -> None:
        if self._standby_running or self.standby is None:
            return
        starter = getattr(self.standby, "start", None)
        if starter is None:
            return
        await starter(self._emit_standby)
        self._standby_running = True

    async def _stop_standby(self, reason: str) -> None:
        if not self._standby_running or self.standby is None:
            self._standby_running = False
            return
        stopper = getattr(self.standby, "stop", None)
        if stopper is not None:
            try:
                await stopper()
            except Exception as exc:  # noqa: BLE001
                log.warning("停止原生备用源失败（%s）: %r", reason, exc)
        self._standby_running = False

    def _emit_standby(self, tick: Any) -> None:
        """备用源的 tick 出口：交给主流程同一个 store。"""
        emit = getattr(self.store, "update_tick", None)
        if emit is not None:
            emit(tick)

    def _publish(self) -> None:
        setter = getattr(self.store, "set_crypto_mode", None) if self.store else None
        if setter is None:
            return
        try:
            setter(mode="auto", active="binance" if self.active == "primary" else self.active,
                   reason=self.reason, since=int(time.time() * 1000))
        except Exception:  # noqa: BLE001 - 状态展示失败不影响行情
            pass

    def _record(self, previous: str, current: str, reason: str, now: float) -> None:
        self._history.append({
            "ts": int(time.time() * 1000),
            "from": previous, "to": current, "reason": reason,
        })
        del self._history[:-100]
