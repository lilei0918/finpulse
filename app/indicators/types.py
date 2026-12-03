"""指标引擎的公共类型。

设计约束（见 docs/INDICATOR_DESIGN.md）：
- 所有缺失值一律 None，禁止用 0 代替。
- 标的身份必须包含交易所、市场类型、数据源，避免现货/永续/跨所互相污染。
- 公式版本参与缓存 key，改动公式必须 +1。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

# ---------------------------------------------------------------- 数据质量

QUALITY_OK = "ok"
QUALITY_INSUFFICIENT = "insufficient"
QUALITY_UNSUPPORTED = "unsupported"
QUALITY_STALE = "stale"
QUALITY_PARTIAL = "partial"
QUALITY_ERROR = "error"

# ---------------------------------------------------------------- 能力状态

CAP_SUPPORTED = "SUPPORTED"
CAP_NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
CAP_UNSUPPORTED = "UNSUPPORTED"
CAP_INSUFFICIENT = "INSUFFICIENT"
CAP_PARTIAL = "PARTIAL"
CAP_STALE = "STALE"
CAP_ERROR = "ERROR"


@dataclass(frozen=True)
class Candle:
    """一根 K 线。

    ts 为开盘时间（毫秒，UTC），与币安原始数组第 0 列一致。
    成交量口径必须由数据源显式声明，不能混用 base / quote。
    """

    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    quote_volume: Optional[float] = None
    taker_buy_base: Optional[float] = None
    taker_buy_quote: Optional[float] = None

    @classmethod
    def from_binance_row(cls, row: list) -> "Candle":
        """从币安原始 12 列解析。

        索引：0 开盘时间，1-4 OHLC，5 成交量，7 成交额，
        9 主动买入基础币量，10 主动买入计价币量。
        缺失列填 None，而不是 0。
        """

        def _f(idx: int) -> Optional[float]:
            try:
                value = row[idx]
            except (IndexError, TypeError):
                return None
            if value is None or value == "":
                return None
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        return cls(
            ts=int(row[0]),
            open=_f(1) or 0.0,
            high=_f(2) or 0.0,
            low=_f(3) or 0.0,
            close=_f(4) or 0.0,
            volume=_f(5) or 0.0,
            quote_volume=_f(7),
            taker_buy_base=_f(9),
            taker_buy_quote=_f(10),
        )

    def ohlcv(self) -> tuple[float, float, float, float, float]:
        return (self.open, self.high, self.low, self.close, self.volume)

    def same_bar(self, other: "Candle") -> bool:
        """用于收盘幂等判断：同一根 K 线的最终 OHLCV 与成交量口径字段是否一致。

        `quote_volume / taker_buy_base / taker_buy_quote` 必须参与比较：CVD 等
        指标依赖 taker 主动买量，OHLCV 相同但 taker 变化时必须走修正路径。
        """
        return (
            self.ohlcv() == other.ohlcv()
            and self.quote_volume == other.quote_volume
            and self.taker_buy_base == other.taker_buy_base
            and self.taker_buy_quote == other.taker_buy_quote
        )


@dataclass(frozen=True)
class SeriesIdentity:
    """一条指标序列的完整身份。

    任何一项变化都会产生新的缓存条目，避免现货/永续、币安/OKX、
    base/quote 成交量口径互相复用结果。
    """

    exchange: str
    market_type: str
    instrument_id: str
    timeframe: str
    data_source: str
    session_config: str = "default"

    def key(self) -> tuple:
        return (
            self.exchange,
            self.market_type,
            self.instrument_id,
            self.timeframe,
            self.data_source,
            self.session_config,
        )


@dataclass
class IndicatorMeta:
    name: str
    version: int
    params: dict[str, Any]
    min_bars: int
    outputs: list[str] = field(default_factory=lambda: ["value"])

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "params": dict(self.params),
            "min_bars": self.min_bars,
            "outputs": list(self.outputs),
        }


@dataclass
class SeriesResult:
    """一条指标序列的计算结果。"""

    name: str
    params: dict[str, Any]
    version: int
    times: list[int]
    values: list[Optional[float]]
    quality: str = QUALITY_OK
    source: str = ""
    coverage_start: Optional[int] = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "params": dict(self.params),
            "version": self.version,
            "times": list(self.times),
            "values": list(self.values),
            "quality": self.quality,
            "source": self.source,
            "coverage_start": self.coverage_start,
            "detail": self.detail,
        }


class IndicatorError(Exception):
    """指标计算错误基类。"""


class OutOfOrderCandle(IndicatorError):
    """收到早于已确认时间的 K 线。调用方应重新拉取历史后整体重算。"""


class InsufficientData(IndicatorError):
    """历史长度不足，无法产出有效值。"""
