"""指标引擎（I1）。

对外只暴露稳定的少量符号，避免调用方依赖内部结构。
"""

from .base import Indicator, UpdateResult
from .cache import IndicatorPool
from .engine import IndicatorEngine, IndicatorSpec, build_indicator, params_hash
from .events import EventEngine, snapshot_state
from .registry import REGISTRY, capability, registry_payload
from .types import (
    CAP_ERROR,
    CAP_INSUFFICIENT,
    CAP_NOT_IMPLEMENTED,
    CAP_PARTIAL,
    CAP_STALE,
    CAP_SUPPORTED,
    CAP_UNSUPPORTED,
    QUALITY_ERROR,
    QUALITY_INSUFFICIENT,
    QUALITY_OK,
    QUALITY_PARTIAL,
    QUALITY_STALE,
    QUALITY_UNSUPPORTED,
    Candle,
    IndicatorError,
    IndicatorMeta,
    InsufficientData,
    OutOfOrderCandle,
    SeriesIdentity,
    SeriesResult,
)

__all__ = [
    "Indicator",
    "UpdateResult",
    "IndicatorPool",
    "IndicatorEngine",
    "IndicatorSpec",
    "build_indicator",
    "params_hash",
    "EventEngine",
    "snapshot_state",
    "REGISTRY",
    "capability",
    "registry_payload",
    "Candle",
    "SeriesIdentity",
    "SeriesResult",
    "IndicatorMeta",
    "IndicatorError",
    "OutOfOrderCandle",
    "InsufficientData",
    "CAP_SUPPORTED",
    "CAP_NOT_IMPLEMENTED",
    "CAP_UNSUPPORTED",
    "CAP_INSUFFICIENT",
    "CAP_PARTIAL",
    "CAP_STALE",
    "CAP_ERROR",
    "QUALITY_OK",
    "QUALITY_INSUFFICIENT",
    "QUALITY_UNSUPPORTED",
    "QUALITY_PARTIAL",
    "QUALITY_STALE",
    "QUALITY_ERROR",
]
