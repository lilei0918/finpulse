"""systemd 看门狗支持（sd_notify，零依赖实现）。

## 为什么需要

`Restart=on-failure` 只能处理"进程退出"。事件循环死锁、任务卡死这类
**进程还活着但不再出数**的情况，systemd 看不出来，服务会一直挂着。

启用 `Type=notify` + `WatchdogSec=` 后，systemd 要求进程定期报活；
超时就判定为故障并重启。这正好覆盖"挂起不重启"这个空白。

## 实现

不用 `systemd-python` 包（未安装），直接往 `$NOTIFY_SOCKET` 发 Unix 数据报：
- 启动完成发 `READY=1`（否则 Type=notify 的服务永远起不来）
- 之后每隔 `WatchdogSec/3` 发一次 `WATCHDOG=1`
- 收到退出信号发 `STOPPING=1`

不在 systemd 下运行时（`$NOTIFY_SOCKET` 为空）所有调用都是 no-op，
本地 `uvicorn app.main:app` 直接跑不受影响。
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
from typing import Optional

log = logging.getLogger(__name__)


def notify(payload: str) -> bool:
    """向 systemd 发送一条 sd_notify 消息。失败不抛异常。"""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return False
    # 抽象命名空间以 @ 开头，Python 里要用 \0 表示
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1.0)
            sock.connect(addr)
            sock.sendall(payload.encode("utf-8"))
        return True
    except OSError as exc:  # 非 systemd 环境 / socket 已关闭
        log.debug("sd_notify 发送失败: %r", exc)
        return False


class Watchdog:
    """周期性报活的看门狗任务。"""

    def __init__(self, interval_s: float = 20.0) -> None:
        self.interval = max(5.0, float(interval_s))
        self._task: Optional[asyncio.Task] = None
        self._stop = False

    async def start(self, *, ready: bool = True) -> None:
        if ready:
            notify("READY=1")
        if not os.environ.get("NOTIFY_SOCKET"):
            return
        self._stop = False
        self._task = asyncio.create_task(self._run(), name="systemd-watchdog")
        log.info("systemd 看门狗已启动（每 %.0fs 报活）", self.interval)

    async def _run(self) -> None:
        while not self._stop:
            notify("WATCHDOG=1")
            try:
                await asyncio.sleep(self.interval)
            except asyncio.CancelledError:
                break

    async def stop(self) -> None:
        self._stop = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        notify("STOPPING=1")
