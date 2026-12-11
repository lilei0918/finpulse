"""Hyperliquid 独立市场参考（只读，公共 WS）。

## 定位

不是 Binance 的替代源，而是**不同市场架构**的独立永续行情：

- 用于跨所价格比较、资金费率比较、OI 对比、插针/冻结识别
- Binance 与 OKX 同时不可用时，进入「独立参考模式」（必须明确标注）
- **绝不写入** Binance/OKX 的 K 线库或 OI/资金费率库
- **绝不**用于触发 Binance/OKX 账户的止盈止损或强平计算

## 价格类型必须分开

Hyperliquid 同时给三种价格，含义完全不同，混用会算错强平价和基差：

| 类型 | 来源字段 | 含义 |
|---|---|---|
| `trade` | trades.px | 最新成交价 |
| `mark` | activeAssetCtx.markPx | 标记价（用于保证金/强平） |
| `oracle` | activeAssetCtx.oraclePx | 预言机价（指数参考） |

三者在本模块里**分别存放**，对外快照带 `price_type`，不做任何"取一个代表价"的合并。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, Callable, Optional

import websockets

from ..models import SourceStatus
from .base import DataSource, now_ms

log = logging.getLogger(__name__)

WS_URL = os.environ.get("FINPULSE_HYPERLIQUID_WS", "wss://api.hyperliquid.xyz/ws")
DEFAULT_COINS = ("BTC", "ETH", "SOL", "HYPE")
SILENCE_S = float(os.environ.get("FINPULSE_HL_SILENCE_S", "30"))


class HyperliquidReference(DataSource):
    """只读参考源：连 WS、维护快照，不向主行情 emit。"""

    name = "hyperliquid"

    def __init__(self, coins: tuple[str, ...] = DEFAULT_COINS, *,
                 status_cb: Optional[Callable[[Any], None]] = None,
                 url: str = WS_URL) -> None:
        self.coins = tuple(c.upper() for c in coins)
        self.status_cb = status_cb
        self.url = url
        self._task: Optional[asyncio.Task] = None
        self._stop = False
        self._connected = False
        self._last_msg: Optional[int] = None
        self._msg_count = 0
        self._errors = 0
        self._reconnects = 0
        self._detail = "stopped"
        self._last_push = 0.0
        # 每个币一份独立快照：三种价格分开存
        self.snapshots: dict[str, dict] = {c: {} for c in self.coins}

    # ---------------- 生命周期 ----------------

    async def start(self, emit: Optional[Callable] = None) -> None:
        """emit 仅用于接口兼容；本源**不产生主行情 tick**。"""
        if self._task is not None and not self._task.done():
            return
        self._stop = False
        self._task = asyncio.create_task(self._run(), name="hyperliquid-ref")
        log.info("[hyperliquid] 独立参考启动：%s", ", ".join(self.coins))

    async def stop(self) -> None:
        self._stop = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._connected = False
        self._detail = "stopped"
        self._push()

    def subscriptions(self) -> list[dict]:
        subs = []
        for coin in self.coins:
            subs.append({"type": "trades", "coin": coin})
            subs.append({"type": "activeAssetCtx", "coin": coin})
            subs.append({"type": "bbo", "coin": coin})
        return subs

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
        return SourceStatus(
            name=self.name, connected=self._connected, last_msg_ts=self._last_msg,
            error_count=self._errors, reconnects=self._reconnects,
            detail=self._detail, msg_count=self._msg_count,
        )

    def _push(self) -> None:
        if self.status_cb is None:
            return
        try:
            self.status_cb(self.status())
        except Exception:  # noqa: BLE001
            pass

    def _push_throttled(self, every_s: float = 1.0) -> None:
        now = time.monotonic()
        if now - self._last_push < every_s:
            return
        self._last_push = now
        self._push()

    # ---------------- 快照 ----------------

    def snapshot(self) -> dict:
        """对外只读快照：每个币的三种价格分开给，另附资金费率/OI/盘口。"""
        out = {}
        for coin, snap in self.snapshots.items():
            if not snap:
                continue
            entry = dict(snap)
            entry["stale_ms"] = (now_ms() - snap["updated_ms"]) if snap.get("updated_ms") else None
            out[coin] = entry
        return {"connected": self._connected, "detail": self._detail,
                "price_types": ["trade", "mark", "oracle"], "coins": out}

    # ---------------- 收流 ----------------

    async def _run(self) -> None:
        backoff = 1.0
        while not self._stop:
            try:
                async with websockets.connect(self.url, open_timeout=15,
                                              ping_interval=20, ping_timeout=20,
                                              max_queue=2048) as ws:
                    for sub in self.subscriptions():
                        await ws.send(json.dumps({"method": "subscribe", "subscription": sub}))
                    self._connected = True
                    self._detail = "reference"
                    self._push()
                    log.info("[hyperliquid] 已连接 %s（%d 个订阅）", self.url, len(self.subscriptions()))
                    backoff = 1.0
                    while not self._stop:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=max(30.0, SILENCE_S))
                        except asyncio.TimeoutError:
                            self._detail = f"静默 {SILENCE_S:.0f}s，重连"
                            log.warning("[hyperliquid] 静默 %.0fs 无消息，主动重连", SILENCE_S)
                            break
                        except websockets.ConnectionClosed as exc:
                            self._detail = f"closed {exc.code}"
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
                log.warning("[hyperliquid] 连接异常，%.0fs 后重连: %s", backoff, exc)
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
        """处理一帧。独立方法，便于固定 payload 单测。"""
        channel = msg.get("channel")
        data = msg.get("data")
        if channel is None or data is None:
            return
        if channel == "trades":
            self._on_trades(data)
        elif channel == "activeAssetCtx":
            self._on_ctx(data)
        elif channel == "bbo":
            self._on_bbo(data)

    # ---------------- 各频道 ----------------

    def _snap(self, coin: str) -> Optional[dict]:
        coin = str(coin).upper()
        if coin not in self.snapshots:
            return None
        return self.snapshots[coin]

    def _on_trades(self, data: Any) -> None:
        rows = data if isinstance(data, list) else [data]
        for row in rows:
            snap = self._snap(row.get("coin", ""))
            if snap is None:
                continue
            try:
                px = float(row.get("px"))
            except (TypeError, ValueError):
                continue
            snap["trade_px"] = px
            snap["trade_ts"] = int(row.get("time") or now_ms())
            snap["trade_side"] = row.get("side")
            snap["updated_ms"] = now_ms()
            self._last_msg = now_ms()

    def _on_ctx(self, data: Any) -> None:
        rows = data if isinstance(data, list) else [data]
        for row in rows:
            snap = self._snap(row.get("coin", ""))
            if snap is None:
                continue
            ctx = row.get("ctx") or {}
            for key, field in (("markPx", "mark_px"), ("oraclePx", "oracle_px")):
                try:
                    snap[field] = float(ctx[key])
                except (KeyError, TypeError, ValueError):
                    pass
            try:
                snap["funding"] = float(ctx["funding"])
            except (KeyError, TypeError, ValueError):
                pass
            try:
                snap["open_interest"] = float(ctx["openInterest"])
            except (KeyError, TypeError, ValueError):
                pass
            try:
                snap["day_notional_volume"] = float(ctx["dayNtlVlm"])
            except (KeyError, TypeError, ValueError):
                pass
            snap["updated_ms"] = now_ms()
            self._last_msg = now_ms()

    def _on_bbo(self, data: Any) -> None:
        rows = data if isinstance(data, list) else [data]
        for row in rows:
            snap = self._snap(row.get("coin", ""))
            if snap is None:
                continue
            levels = row.get("bbo") or []
            if levels:
                try:
                    snap["bid"] = float(levels[0]["b"])
                    snap["ask"] = float(levels[0]["a"])
                except (KeyError, TypeError, ValueError):
                    pass
            snap["updated_ms"] = now_ms()
            self._last_msg = now_ms()
