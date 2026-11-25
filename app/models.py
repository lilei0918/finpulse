"""统一数据模型：Tick / SourceStatus 等。

设计要点：
- Tick 表示"一个展示项"的最新状态。价格为主，extra 存放该品种的附加指标
  （资金费率、持仓量、基差、多空比等）。
- 所有字段都可能为 None：不同数据源/指标更新频率不同，用 None 表示"本次未更新"，
  由 store 负责合并，避免慢指标覆盖快指标。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# 数据质量
QUALITY_REALTIME = "realtime"
QUALITY_PROXY = "proxy"
QUALITY_DELAYED = "delayed"
QUALITY_STALE = "stale"

# 交易时段
SESSION_247 = "24x7"
SESSION_PRE = "pre"
SESSION_REGULAR = "regular"
SESSION_POST = "post"
SESSION_OVERNIGHT = "overnight"
SESSION_CLOSED = "closed"


@dataclass
class Tick:
    """一个展示项的最新快照（可增量更新）。"""

    key: str
    source: str
    symbol: str
    market: str  # crypto / us / cn / hk / macro
    price: Optional[float] = None
    change_pct: Optional[float] = None
    bid: Optional[float] = None
    ask: Optional[float] = None
    volume: Optional[float] = None
    session: Optional[str] = None
    quality: Optional[str] = None
    ts_exchange: Optional[int] = None  # 交易所时间戳 (ms)
    ts_recv: int = 0                   # 本机接收时间 (ms)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "source": self.source,
            "symbol": self.symbol,
            "market": self.market,
            "price": self.price,
            "change_pct": self.change_pct,
            "bid": self.bid,
            "ask": self.ask,
            "volume": self.volume,
            "session": self.session,
            "quality": self.quality,
            "ts_exchange": self.ts_exchange,
            "ts_recv": self.ts_recv,
            "extra": self.extra,
        }


@dataclass
class SourceStatus:
    """数据源连接状态，供 /healthz 与前端源状态条使用。"""

    name: str
    connected: bool = False
    last_msg_ts: Optional[int] = None
    error_count: int = 0
    reconnects: int = 0
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "connected": self.connected,
            "last_msg_ts": self.last_msg_ts,
            "error_count": self.error_count,
            "reconnects": self.reconnects,
            "detail": self.detail,
        }


@dataclass
class Liquidation:
    """爆仓事件（!forceOrder@arr）。"""

    symbol: str
    side: str          # SELL = 多单被爆，BUY = 空单被爆
    price: float
    qty: float
    ts: int            # 交易所成交时间 (ms)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "price": self.price,
            "qty": self.qty,
            "ts": self.ts,
        }
