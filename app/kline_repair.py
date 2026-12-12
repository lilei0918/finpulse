"""持久化缺口修复队列。

职责：
- 检测到的 K 线缺口统一入队，支持去重与相邻合并。
- 优先级：当前用户正在看的图表 > 后台巡检。
- 失败指数退避；币安 REST 封禁期间暂停，解禁后自动唤醒执行。
- 任务持久化在 SQLite，进程重启后自动恢复。
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import time
from typing import Awaitable, Callable, Optional

from .kline_archive import ArchiveNotPublished
from .binance_ratelimit import BinanceRateLimit
from .kline_db import KlineStore

log = logging.getLogger(__name__)

# 初始退避 30s，指数增长，封顶 30 分钟。
BACKOFF_BASE_S = 30.0
BACKOFF_MAX_S = 1800.0
# 巡检间隔：5s 足够快，且不会造成高频请求（无缺口时只读 SQLite）。
POLL_INTERVAL_S = 5.0

class RepairDeferred(Exception):
    """现在取不到（限频/封禁/归档未发布），稍后重试——不是失败。"""


# 缺口修复执行器签名：async (symbol, market, interval, start_ts, end_ts) -> bool
# 旧版 4 参数执行器仍兼容（只服务 futures）。
Fetcher = Callable[..., Awaitable[bool]]
Verifier = Callable[..., Awaitable[int]]


def _accepts_market(fn) -> bool:
    """判断可调用对象是否接受第 2 个参数 market（5 参数签名）。"""
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return False
    if any(p.kind == p.VAR_POSITIONAL for p in params):
        return True
    positional = [p for p in params
                  if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
    return len(positional) >= 5


class KlineRepairQueue:
    """缺口任务队列 + 后台 worker。"""

    def __init__(self, db: KlineStore, limiter: BinanceRateLimit,
                 *, poll_interval: float = POLL_INTERVAL_S,
                 sleep: Callable[[float], Awaitable[None]] | None = None,
                 backoff_base_s: float | None = None,
                 backoff_max_s: float | None = None,
                 gate: object | None = None) -> None:
        self.db = db
        self.limiter = limiter
        self.poll_interval = poll_interval
        # 退避节奏做成可注入：测试要验证"重试到上限后收敛"，
        # 不能真等 30·60·120…秒（之前那两条测试其实是靠"退避写成秒"
        # 的 bug 才通过的）。
        # None = 用模块常量（运行时可 monkeypatch，测试据此压缩节奏）。
        self.backoff_base_s = backoff_base_s
        self.backoff_max_s = backoff_max_s
        self._sleep = sleep or asyncio.sleep
        # 请求闸门：封禁/限频期间整体暂停，任务留在队列里（不丢、不空转）。
        # 与 limiter.is_banned 的区别：闸门还管"解禁后的渐进放量"。
        self.gate = gate
        self._fetcher: Fetcher | None = None
        self._fetcher_market = False
        self._verifier: Verifier | None = None
        self._verifier_market = False
        self._task: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self.stats = {"completed": 0, "failed": 0, "skipped_banned": 0,
                      "partial": 0, "queue_full": 0}

    def set_fetcher(self, fetcher: Fetcher) -> None:
        self._fetcher = fetcher
        self._fetcher_market = _accepts_market(fetcher)

    def set_verifier(self, verifier: Verifier) -> None:
        self._verifier = verifier
        self._verifier_market = _accepts_market(verifier)

    def wake(self) -> None:
        """新缺口入队/限频解除时唤醒 worker，避免等下一轮轮询。"""
        self._wake.set()

    def enqueue(self, symbol: str, interval: str, start_ts: int, end_ts: int,
                *, reason: str = "gap", priority: int = 0,
                detail: str = "", market: str = "futures") -> bool:
        added = self.db.enqueue_repair(symbol, interval, start_ts, end_ts, reason,
                                       priority=priority, detail=detail, market=market)
        if added:
            self.wake()
        else:
            # 入队失败可能是合并（正常）或容量背压；只在容量满时计数。
            stats = self.db.repair_stats()
            if stats["pending"] + stats["running"] >= self.db.max_repair_tasks:
                self.stats["queue_full"] += 1
        return added

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="kline-repair")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run(self) -> None:
        while True:
            try:
                if self.gate is not None and not self.gate.allow("futures"):
                    # 封禁/限频期间**整体暂停**：不取任务、不发请求。
                    # 任务留在库里，解禁后按 gate 的放量比例逐步恢复，
                    # 避免积压任务瞬间齐发造成二次封禁。
                    self.stats["paused_banned"] = self.stats.get("paused_banned", 0) + 1
                    await self._sleep(min(self.poll_interval, 5.0))
                    # 显式让出一个时间片：_sleep 是可注入的，若替身不挂起，
                    # 这个 while True 就变成无 await 的紧循环，独占事件循环
                    # （写测试时实测被 SIGKILL）。生产用 asyncio.sleep 时这行是空操作。
                    await asyncio.sleep(0)
                    continue

                if self.limiter.is_banned():
                    # 不能直接 continue：REST 封禁时执行器会退到 S3 归档，
                    # 早退会让缺口在整个封禁期（可能十几小时）完全停摆。
                    self.stats["skipped_banned"] += 1

                task = self.db.next_repair()
                if task is None:
                    self._wake.clear()
                    try:
                        await asyncio.wait_for(self._wake.wait(), timeout=self.poll_interval)
                    except asyncio.TimeoutError:
                        pass
                    continue

                market = task.get("market") or "futures"
                symbol = task["symbol"]
                interval = task["interval"]
                start_ts = task["start_ts"]
                end_ts = task["end_ts"]
                ok = False
                detail = ""
                if self._fetcher is None:
                    detail = "未注册修复执行器"
                elif not self._fetcher_market and market != "futures":
                    detail = f"执行器未支持 market={market}"
                else:
                    try:
                        if self._fetcher_market:
                            ok = await self._fetcher(
                                symbol, market, interval, start_ts, end_ts)
                        else:
                            ok = await self._fetcher(
                                symbol, interval, start_ts, end_ts)
                    except RepairDeferred as exc:
                        # 限频/禁流：延后重试且**不消耗 attempts**，否则长封禁会把
                        # 重试次数烧光、任务变成假失败（实测 390 条）。
                        self.db.defer_repair(
                            task["id"], next_ts=int((time.time() + 600) * 1000),
                            detail=f"延后：{exc}")
                        self.stats["deferred_rate"] = self.stats.get("deferred_rate", 0) + 1
                        continue
                    except ArchiveNotPublished as exc:
                        # 归档还没发布：币安日归档实测 UTC 00:14 仍 404，
                        # 具体时刻不可预测。探测一次只要几十字节（HEAD + TTL 缓存），
                        # 所以按 15 分钟重探，而不是死等某个时间点。
                        self.db.defer_repair(
                            task["id"],
                            next_ts=int((time.time() + 900) * 1000),
                            detail=f"等待归档发布：{exc}")
                        self.stats["deferred"] = self.stats.get("deferred", 0) + 1
                        continue
                    except Exception as exc:  # noqa: BLE001
                        detail = f"{type(exc).__name__}: {exc}"

                if self.gate is not None and detail == "":
                    # 只有真正发出去且没抛异常才算"探测成功"；
                    # 未注册执行器这类本地失败不参与探测计数。
                    try:
                        self.gate.report_result(bool(ok))
                    except Exception:  # noqa: BLE001
                        pass

                # 绝不以“HTTP 成功”直接判 done：只要注册了 verifier，就必须
                # 重新扫描实际落库区间。剩余为 0 才算完成。
                remaining = 0
                if ok and self._verifier is not None:
                    try:
                        if self._verifier_market:
                            remaining = await self._verifier(
                                symbol, market, interval, start_ts, end_ts)
                        else:
                            remaining = await self._verifier(
                                symbol, interval, start_ts, end_ts)
                    except Exception as exc:  # noqa: BLE001
                        remaining = 1
                        detail = f"复核失败: {type(exc).__name__}: {exc}"
                if not ok and not detail:
                    detail = "执行器返回失败" if self._fetcher is not None else detail
                if ok and remaining > 0:
                    # 部分成功：把仍缺的连续区间拆成新任务，旧任务直接关闭，
                    # 避免用同一个大窗口反复重拉已经成功的部分。
                    try:
                        gaps = await asyncio.to_thread(
                            self.db.missing_ranges, symbol, interval,
                            start_ts, end_ts, market)
                    except Exception as exc:  # noqa: BLE001
                        gaps = []
                        detail = f"缺口拆分失败: {type(exc).__name__}: {exc}"
                    # 拆分原因不要无限嵌套 partial:partial:...；保留最内层原因。
                    reason = task["reason"].split(":")[-1] or "integrity"
                    enqueued = 0
                    for gap_start, gap_end in gaps:
                        if self.db.enqueue_repair(
                            symbol, interval, gap_start, gap_end,
                            reason, priority=task["priority"] + 1,
                            detail=f"由任务 {task['id']} 拆分，原区间仍缺 {remaining} 根",
                            market=market,
                        ):
                            enqueued += 1
                    if enqueued:
                        self.stats["partial"] += 1
                        self.db.finish_repair(
                            task["id"], ok=True,
                            detail=f"部分成功：剩余 {remaining} 根拆分为 {enqueued} 个任务")
                        log.info("缺口部分修复 %s %s [%s,%s]：剩余 %d 根已拆分 %d 段",
                                 symbol, interval, start_ts, end_ts, remaining, enqueued)
                        self.wake()
                        continue
                    # 拆分后没有任何新任务：要么区间本来就没有数据（新上市前），
                    # 要么已被其他运行中的任务覆盖。继续重试只会自锁，直接收敛。
                    same_window = (len(gaps) == 1
                                   and gaps[0][0] == start_ts and gaps[0][1] == end_ts)
                    if same_window:
                        # 空响应可能只是归档尚未发布（T+1）；给两次退避机会，
                        # 仍无进展才按"上市前/不可得区间"收敛，避免永久自锁。
                        if task["attempts"] >= 2:
                            detail = "上游无数据（上市前区间或归档未发布）"
                            # 用 skipped 而不是 done：这段区间本来就没有数据，
                            # 不是"修好了"。混进 done 会让完成数虚高、缺口失真。
                            self.db.close_repair(task["id"], status="skipped", detail=detail)
                            log.info("缺口任务收敛 %s %s [%s,%s]：%s（缺 %d 根）",
                                     symbol, interval, start_ts, end_ts, detail, remaining)
                            continue
                        ok = False
                        detail = "复核仍缺数据，上游暂未发布，退避重试"
                    else:
                        # 剩余区间已被其他运行中的任务覆盖，关闭当前任务避免自锁。
                        detail = "剩余区间已由其他任务覆盖"
                        self.db.close_repair(task["id"], status="skipped", detail=detail)
                        log.info("缺口任务收敛 %s %s [%s,%s]：%s（缺 %d 根）",
                                 symbol, interval, start_ts, end_ts, detail, remaining)
                        continue
                if ok:
                    self.stats["completed"] += 1
                    self.db.finish_repair(task["id"], ok=True)
                    log.info("缺口修复完成并复核 %s %s [%s,%s]", symbol, interval,
                             start_ts, end_ts)
                elif task["attempts"] >= 7:
                    # 重试到上限仍缺：这是**失败**，不是完成。
                    # 之前记成 ok=True → done，缺口被静默吞掉、done 计数虚高。
                    # 记 failed 并保留 7 天，健康面板能看见、巡检会重新入队。
                    self.stats["failed"] += 1
                    reason = detail or (f"仍缺 {remaining} 根" if remaining else "取数失败")
                    self.db.close_repair(
                        task["id"], status="failed",
                        detail=f"重试 {task['attempts']} 次未完成：{reason}")
                    log.warning("缺口修复达到重试上限 %s %s [%s,%s]：仍缺 %d 根",
                                task["symbol"], task["interval"], task["start_ts"],
                                task["end_ts"], remaining)
                else:
                    self.stats["failed"] += 1
                    attempts = task["attempts"] + 1
                    base = (BACKOFF_BASE_S if self.backoff_base_s is None
                            else self.backoff_base_s)
                    cap = (BACKOFF_MAX_S if self.backoff_max_s is None
                           else self.backoff_max_s)
                    delay = min(base * (2 ** min(attempts - 1, 10)), cap)
                    self.db.finish_repair(
                        task["id"], ok=False,
                        # next_ts 单位是毫秒（与 _now_ms 一致）。写成秒会让它落在
                        # 1970 年，`next_ts <= now_ms` 恒成立 → 退避完全失效、
                        # 任务原地空转（实测 spot 任务 next_ts 显示 1970-01-22）。
                        next_ts=int((time.time() + delay) * 1000),
                        detail=detail or "取数失败")
                    log.warning("缺口修复失败 %s %s [%s,%s]：%s，%.0fs 后重试",
                                task["symbol"], task["interval"], task["start_ts"],
                                task["end_ts"], detail, delay)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.exception("修复队列异常: %s", exc)
                await self._sleep(self.poll_interval)

    def health(self) -> dict:
        payload = {
            **self.db.repair_stats(),
            **self.stats,
        }
        if self.gate is not None:
            payload["gate_state"] = getattr(self.gate, "state", None)
            payload["paused"] = getattr(self.gate, "state", None) in ("BANNED", "RATE_LIMITED")
        return payload
