"""OKX 永续行情源（原生公共 WS，温备用）。

## 定位

Binance 整体不可用时的**跨交易所备用**。默认是「温备用」：

- 连接常开、订阅核心标的、持续更新自身健康状态
- **但不往主行情里写 tick**（`active=False`），避免和 Binance 抢同一个展示位
- 被路由激活后才 `set_active(True)` 开始供数

## 为什么不用 REST 轮询

原有 `okx_market.py` 是 2 秒 REST tickers 轮询：延迟高、占权重、且无法感知
"连接还开着但数据停了"。这里用公共 WS（`tickers` + `mark-price`），
1 秒级推送，并复用 Binance 侧同一套静默看门狗思路。

## 单位

OKX SWAP 的价格是「每个 base 的价格」，与 Binance 永续可比；
但**张数**不同（BTC 1 张 = 0.01 BTC），数量换算必须走 `InstrumentMap`。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, Callable, Optional

import websockets

from ..models import SESSION_247, QUALITY_REALTIME, SourceStatus, Tick
from .base import DataSource, now_ms

log = logging.getLogger(__name__)

WS_PUBLIC = "wss://ws.okx.com/ws/v5/public"  # 443：官方公告 8443 即将下线

#: 默认温备用的核心标的（base 资产）。
DEFAULT_CORE_BASES = ("BTC", "ETH", "SOL", "HYPE")

#: 静默多久算不健康（tickers 是秒级推送）。
SILENCE_S = float(os.environ.get("FINPULSE_OKX_SILENCE_S", "15"))


class OkxSwapSource(DataSource):
    name = "okx"

    def __init__(
        self,
        items: list,
        status_cb: Callable[[Any], None],
        mapping: Any = None,
        *,
        core_bases: tuple[str, ...] = DEFAULT_CORE_BASES,
        url: str = WS_PUBLIC,
    ) -> None:
        self.status_cb = status_cb
        self.mapping = mapping
        self.core_bases = tuple(b.upper() for b in core_bases)
        self.url = url
        self._emit: Optional[Callable[[Tick], None]] = None
        self._task: Optional[asyncio.Task] = None
        self._stop = False
        self.active = False            # 温备用：默认不供数
        self._connected = False
        self._last_msg: Optional[int] = None
        self._errors = 0
        self._reconnects = 0
        self._msg_count = 0
        self._last_push = 0.0
        self._detail = "stopped"
        self._prices: dict[str, float] = {}   # base -> 最新价（备用观察用）
        self.sync_items(items)

    # ---------------- 订阅表 ----------------

    def sync_items(self, items: list) -> None:
        """只保留能映射到 OKX 合约、且在核心集合里的标的。"""
        self.by_base: dict[str, list] = {}
        self.inst_ids: dict[str, str] = {}    # base -> BTC-USDT-SWAP
        for item in items or []:
            base = _base_of(item)
            if base is None or base not in self.core_bases:
                continue
            ref = self.mapping.get(base, "okx_swap") if self.mapping is not None else None
            if ref is None or not ref.tradable:
                continue
            self.by_base.setdefault(base, []).append(item)
            self.inst_ids[base] = ref.native_symbol

    def streams(self) -> list[dict]:
        args = []
        for inst in self.inst_ids.values():
            args.append({"channel": "tickers", "instId": inst})
        return args

    # ---------------- 生命周期 ----------------

    async def start(self, emit: Optional[Callable[[Tick], None]] = None) -> None:
        if emit is not None:
            self._emit = emit
        if self._task is not None and not self._task.done():
            return
        self._stop = False
        self._task = asyncio.create_task(self._run(), name="okx-ws")
        log.info("[okx] 温备用启动：%d 个核心标的 %s",
                 len(self.inst_ids), ", ".join(sorted(self.inst_ids)))

    async def stop(self) -> None:
        self._stop = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._connected = False
        self._detail = "stopped"
        self._push()

    def set_active(self, active: bool) -> None:
        """路由激活/停用：决定 tick 是否进入主行情。"""
        if active == self.active:
            return
        self.active = active
        self._detail = "active" if active else "warm-standby"
        self._push()

    # ---------------- 健康 ----------------

    def health(self) -> tuple[bool, str]:
        if not self._connected:
            return False, self._detail or "disconnected"
        if self._last_msg is None:
            return False, "no-data"
        age = (now_ms() - self._last_msg) / 1000
        if age > SILENCE_S:
            return False, f"stale {age:.0f}s"
        return True, f"ok {age:.1f}s"

    def status(self) -> SourceStatus:
        """必须返回 SourceStatus 对象：store.snapshot() 会对它调 to_dict()，
        传 dict 进去会在快照序列化时静默丢掉这一项（source_list 里看不到）。"""
        return SourceStatus(
            name=self.name, connected=self._connected,
            last_msg_ts=self._last_msg, error_count=self._errors,
            reconnects=self._reconnects, detail=self._detail,
            msg_count=self._msg_count,
        )

    def _push_throttled(self, every_s: float = 1.0) -> None:
        """每秒最多推一次状态。

        只在连接/断开时推的话，health 读到的 msg_count、last_msg_ts 会永远停在
        连接那一刻 —— 表现为"connected=true 但 msg_count=0"，看着像没收到数据。
        """
        now = time.monotonic()
        if now - self._last_push < every_s:
            return
        self._last_push = now
        self._push()

    def _push(self) -> None:
        try:
            self.status_cb(self.status())
        except Exception:  # noqa: BLE001 - 状态推送失败不影响行情
            pass

    # ---------------- 收流 ----------------

    async def _run(self) -> None:
        backoff = 1.0
        while not self._stop:
            try:
                kwargs = dict(open_timeout=15, ping_interval=20, ping_timeout=20, max_queue=2048)
                async with websockets.connect(self.url, **kwargs) as ws:
                    if self.inst_ids:
                        await ws.send(json.dumps({"op": "subscribe", "args": self.streams()}))
                    self._connected = True
                    self._detail = "warm-standby" if not self.active else "active"
                    self._push()
                    log.info("[okx] 已连接 %s（%d 个标的）", self.url, len(self.inst_ids))
                    backoff = 1.0
                    while not self._stop:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=max(15.0, SILENCE_S))
                        except asyncio.TimeoutError:
                            self._detail = f"静默 {SILENCE_S:.0f}s，重连"
                            log.warning("[okx] 静默 %.0fs 无消息，主动重连", SILENCE_S)
                            break
                        except websockets.ConnectionClosed as exc:
                            self._detail = f"closed {exc.code}"
                            log.info("[okx] 连接关闭 %s", exc.code)
                            break
                        self._msg_count += 1
                        self._push_throttled()
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        self.handle_message(msg)
            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                self._errors += 1
                self._detail = f"{type(exc).__name__}: {exc}"
                log.warning("[okx] 连接异常，%.0fs 后重连: %s", backoff, exc)
                try:
                    await asyncio.sleep(backoff)
                except asyncio.CancelledError:
                    break
                backoff = min(backoff * 2, 30.0)
            finally:
                self._connected = False
                self._reconnects += 1
                self._push()

    def handle_message(self, msg: dict) -> None:
        """处理一帧推送。独立成方法，便于用固定 payload 做单测。"""
        arg = msg.get("arg") or {}
        data = msg.get("data") or []
        if not data:
            return
        channel = arg.get("channel")
        if channel not in ("tickers", "mark-price"):
            return
        row = data[0]
        inst_id = str(row.get("instId") or arg.get("instId") or "")
        base = inst_id.split("-")[0]
        if base not in self.inst_ids:
            return
        raw_price = row.get("last") if channel == "tickers" else row.get("markPx")
        try:
            price = float(raw_price)
        except (TypeError, ValueError):
            return
        if price <= 0:
            return
        ts = _to_ms(row.get("ts"))
        self._last_msg = now_ms()
        self._prices[base] = price
        if not self.active or self._emit is None:
            return
        extra = {"okx_inst": inst_id, "price_type": "mark" if channel == "mark-price" else "trade"}
        for item in self.by_base.get(base, []):
            tick = Tick(
                key=item.key, source=self.name, symbol=item.symbol,
                market=item.market, quality=QUALITY_REALTIME, session=SESSION_247,
                price=price, ts_exchange=ts, extra=extra,
            )
            self._emit(tick)


def _to_ms(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return now_ms()


def _base_of(item: Any) -> Optional[str]:
    """从配置项推断 base 资产：优先 base 字段，其次从 symbol 逐层剥离。

    真实 symbol 形态很杂：`BTCUSDT.PERP`、`BTCUSDT`、`BTC-USDT-SWAP`、
    `BTC-PERP`。顺序必须是「先剥 PERP/SWAP 这类合约后缀，再剥计价资产」，
    否则 `BTCUSDT.PERP` 会留下 `BTCUSDT`，永远匹配不上 `BTC`。
    """
    base = getattr(item, "base", None)
    if isinstance(base, str) and base:
        return base.upper()
    symbol = str(getattr(item, "symbol", "") or "").upper().strip()
    for _ in range(3):  # 允许 .PERP / -SWAP 叠加
        for suffix in (".PERP", "-PERP", "PERP", "-SWAP", "SWAP"):
            if symbol.endswith(suffix):
                symbol = symbol[: -len(suffix)]
                break
        else:
            break
        symbol = symbol.strip("-_.")
    for quote in ("USDT", "USDC", "BUSD", "USD"):
        if symbol.endswith(quote) and len(symbol) > len(quote):
            symbol = symbol[: -len(quote)]
            break
    symbol = symbol.strip("-_.")
    return symbol or None
