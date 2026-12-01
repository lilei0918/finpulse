"""加密行情自动切换：币安优先，断开切 OKX，恢复后自动切回。

设计要点：

- **币安永远不停**。旧实现切到 OKX 时会 `stop()` 币安数据源，停了就再也没人
  探测币安，恢复永远发现不了。这里只调整数据源优先级，币安的 WS 继续按自己的
  退避重连，连上即恢复。
- **OKX 惰性启动**。只在币安确实不可用时才拉起，恢复后立刻停掉；备而不用的
  轮询不占带宽。
- **仲裁在 store 里做**。两个源短暂同时在线的窗口里，`SnapshotStore` 按优先级
  丢弃低优先级 tick，币安一有数据就立刻接管，避免逐笔互相覆盖。
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Callable, Optional

log = logging.getLogger(__name__)

# 启动后先给币安一点时间完成订阅（约 700+ 条流），期间不触发切换。
STARTUP_GRACE_S = 20.0
# 连续不可用多久才切到 OKX。币安 WS 断线时 connected 会立即变 False，
# 这里主要防的是抖动：一次闪断不应该立刻切源。
DOWN_GRACE_S = 3.0
# 恢复后连续健康多久才切回。太短会在"连上就掉"的链路上来回跳。
UP_GRACE_S = 5.0
# 巡检间隔。
TICK_SECONDS = 1.0

BINANCE_FIRST = {"binance_futures": 0, "binance_spot": 0, "binance_tradifi": 0, "okx": 1}
OKX_FIRST = {"okx": 0, "binance_futures": 1, "binance_spot": 1, "binance_tradifi": 0}

VALID_MODES = ("auto", "binance", "okx")


class CryptoFailover:
    """币安 ↔ OKX 加密行情切换控制器。

    mode 是用户意图（auto / 手动固定币安 / 手动固定 OKX），
    active 是当前真正在供数的源（binance / okx）。
    """

    def __init__(
        self,
        store,
        binance_source,
        okx_source,
        *,
        clock: Callable[[], float] = time.monotonic,
        startup_grace: float = STARTUP_GRACE_S,
        down_grace: float = DOWN_GRACE_S,
        up_grace: float = UP_GRACE_S,
    ):
        self.store = store
        self.binance_source = binance_source
        self.okx_source = okx_source
        self._clock = clock
        self._startup_grace = startup_grace
        self._down_grace = down_grace
        self._up_grace = up_grace

        self.mode = "auto"
        self.active = "binance"
        self.reason = "启动中"
        self._since = int(time.time() * 1000)
        self._down_since: Optional[float] = None
        self._up_since: Optional[float] = None
        self._armed_at = 0.0
        self._task: Optional[asyncio.Task] = None
        self._stop = False
        self._history: deque[dict] = deque(maxlen=100)

    # ---------------- 生命周期 ----------------

    async def start(self, *, spawn: bool = True) -> None:
        self._armed_at = self._clock() + self._startup_grace
        self._apply_priority("binance")
        self._publish(reason="币安正常")
        if spawn:
            self._stop = False
            self._task = asyncio.create_task(self._run(), name="crypto-failover")
            log.info("加密行情切换已启用：币安优先，断开自动切 OKX")

    async def stop(self) -> None:
        self._stop = True
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if self.active == "okx":
            await self._stop_okx()

    async def _run(self) -> None:
        while not self._stop:
            try:
                await self.step()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 巡检失败不能拖垮行情
                log.warning("加密行情切换巡检失败: %r", exc)
            await asyncio.sleep(TICK_SECONDS)

    # ---------------- 对外接口 ----------------

    def state(self) -> dict:
        return {
            "mode": self.mode,
            "active": self.active,
            "reason": self.reason,
            "since": self._since,
        }

    def history(self) -> list[dict]:
        return list(self._history)

    def _record(self, previous: str, current: str, reason: str) -> None:
        self._history.append({
            "ts": int(time.time() * 1000),
            "previous": previous,
            "current": current,
            "reason": reason,
        })

    async def set_mode(self, mode: str) -> None:
        if mode not in VALID_MODES:
            raise ValueError(f"mode must be one of {VALID_MODES}")
        self.mode = mode
        self._down_since = None
        self._up_since = None
        await self.step()

    # ---------------- 巡检 ----------------

    async def step(self) -> None:
        """一次状态评估。独立成方法，便于测试直接驱动而不依赖真实时间。"""
        now = self._clock()
        healthy, detail = self._binance_health()

        if self.mode == "okx":
            self._down_since = None
            self._up_since = None
            if self.active != "okx":
                await self._activate_okx("手动固定 OKX")
            else:
                self._publish(reason="手动固定 OKX")
            return

        if self.mode == "binance":
            self._down_since = None
            self._up_since = None
            if self.active != "binance":
                await self._activate_binance("手动固定 Binance")
            else:
                self._publish(reason="手动固定 Binance")
            return

        if self.active == "binance":
            self._up_since = None
            if healthy:
                self._down_since = None
                self._publish(reason="币安正常")
                return
            if self._down_since is None:
                self._down_since = now
            if now < self._armed_at:
                self._publish(reason=f"启动观察中（币安 {detail}）")
                return
            waited = now - self._down_since
            if waited >= self._down_grace:
                await self._activate_okx(f"币安不可用（{detail}）")
            else:
                self._publish(reason=f"币安异常，观察中（{detail}）")
            return

        # active == "okx"
        self._down_since = None
        if not healthy:
            self._up_since = None
            self._publish(reason=f"OKX 备用中（币安 {detail}）")
            return
        if self._up_since is None:
            self._up_since = now
        if now - self._up_since >= self._up_grace:
            await self._activate_binance("币安已恢复")
        else:
            self._publish(reason="币安已恢复，确认中")

    # ---------------- 内部动作 ----------------

    def _binance_health(self) -> tuple[bool, str]:
        if self.binance_source is None:
            return True, "no-source"
        health = getattr(self.binance_source, "health", None)
        if health is None:
            return True, "no-health"
        return health()

    def _apply_priority(self, side: str) -> None:
        self.store.set_source_rank(OKX_FIRST if side == "okx" else BINANCE_FIRST)

    def _publish(self, reason: str, *, reset_since: bool = False) -> None:
        # store.set_crypto_mode 只在内容变化时推进版本，这里可以放心每次调用。
        if reset_since:
            self._since = int(time.time() * 1000)
        self.reason = reason
        self.store.set_crypto_mode(
            mode=self.mode, active=self.active, reason=self.reason, since=self._since,
        )

    async def _activate_okx(self, reason: str) -> None:
        prev = self.active
        self._apply_priority("okx")
        if self.okx_source is not None:
            # 自选可能在启动后增删过，切换前先按当前配置重建订阅表。
            self.okx_source.sync_items(self.store.config.items.values())
            await self.okx_source.start(self.store.update_tick)
        self.active = "okx"
        self._record(prev, "okx", reason)
        self._publish(reason, reset_since=True)
        log.warning("加密行情切换到 OKX：%s", reason)

    async def _activate_binance(self, reason: str) -> None:
        # 先改优先级再停 OKX：币安数据已经在流，不会出现空窗。
        prev = self.active
        self._apply_priority("binance")
        self.active = "binance"
        self._record(prev, "binance", reason)
        self._publish(reason, reset_since=True)
        await self._stop_okx()
        log.info("加密行情切回币安：%s", reason)

    async def _stop_okx(self) -> None:
        if self.okx_source is None:
            return
        try:
            await self.okx_source.stop()
        except Exception as exc:  # noqa: BLE001
            log.debug("停止 OKX 备用源失败: %r", exc)
