"""DataSource 抽象接口与公共工具。"""
from __future__ import annotations

import ssl
import time
from abc import ABC, abstractmethod
from typing import Callable

from ..models import SourceStatus, Tick

# emit 由 store 提供，线程安全；数据源可在任意线程调用
EmitFn = Callable[[Tick], None]


def now_ms() -> int:
    return int(time.time() * 1000)


def make_ssl_context() -> ssl.SSLContext:
    """NixOS 上系统 CA 库缺失，websockets 必须显式用 certifi 的 CA bundle。

    见 docs/FINDINGS.md §1.5。
    """
    import certifi

    return ssl.create_default_context(cafile=certifi.where())


class DataSource(ABC):
    """所有数据源实现同一接口。某一源失效不影响其他源。"""

    name: str = "base"

    @abstractmethod
    async def start(self, emit: EmitFn) -> None:
        """启动数据源（建立连接、启动后台任务）。emit 用于推送 Tick。"""

    @abstractmethod
    async def stop(self) -> None:
        """停止数据源并清理资源。"""

    @abstractmethod
    def status(self) -> SourceStatus:
        """返回连接状态（供 /healthz 与前端源状态条）。"""
