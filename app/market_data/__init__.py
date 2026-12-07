"""Market Data Engine V2.

The package is intentionally independent from the legacy source modules.  V1
remains the default until the V2 shadow/contract reports and migration report
are complete; callers select an engine through ``MARKET_DATA_ENGINE``.
"""

from .capabilities import CAPABILITY_MATRIX, Capability, capability_for
from .model import Bar, FundingPoint, Instrument, LiquidationEvent, OpenInterestPoint, RatioPoint
from .engine import MarketDataEngine, make_engine, engine_mode

__all__ = [
    "Bar", "FundingPoint", "Instrument", "LiquidationEvent", "OpenInterestPoint",
    "RatioPoint", "Capability", "CAPABILITY_MATRIX", "capability_for",
    "MarketDataEngine", "make_engine", "engine_mode",
]
