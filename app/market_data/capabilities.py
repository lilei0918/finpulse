"""Static capability matrix for exchanges/markets used by FinPulse.

The matrix describes what the exchange itself exposes.  It is deliberately
conservative: a capability is marked native only after its endpoint/interval
semantics were verified against the exchange documentation and, where possible,
a live contract test.  ``DATA_SOURCE_MATRIX.md`` is generated from these values.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

ALL_INTERVALS = ("1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w", "1M")
BINANCE_OI_INTERVALS = ("5m", "15m", "30m", "1h", "2h", "4h", "6h", "12h", "1d")
BINANCE_RATIO_INTERVALS = BINANCE_OI_INTERVALS
OKX_RATIO_INTERVALS = ("5m", "15m", "30m", "1h", "4h", "1d")


@dataclass(frozen=True)
class Capability:
    exchange: str
    market_type: str
    label: str
    rest_ohlcv: bool
    rest_oi_current: bool = False
    rest_oi_history: bool = False
    oi_history_days: Optional[int] = None
    oi_intervals: tuple[str, ...] = ()
    rest_funding: bool = False
    funding_history_days: Optional[int] = None
    rest_mark_index: bool = False
    rest_long_short: bool = False
    long_short_kinds: tuple[str, ...] = ()
    rest_taker_ratio: bool = False
    taker_ratio_days: Optional[int] = None
    liquidation_ws: bool = False
    liquidation_history: bool = False
    trades_ws: bool = True
    orderbook_ws: bool = True
    ws_klines: bool = True
    intervals: tuple[str, ...] = ALL_INTERVALS
    native_quote_volume: bool = True
    native_trade_count: bool = True
    native_taker_buy: bool = True
    notes: str = ""
    docs: tuple[str, ...] = field(default_factory=tuple)

    def supports(self, capability: str) -> bool:
        return bool(getattr(self, capability, False))

    def to_dict(self) -> dict:
        return {
            "exchange": self.exchange,
            "market_type": self.market_type,
            "label": self.label,
            "intervals": list(self.intervals),
            "ohlcv": self.rest_ohlcv,
            "oi": {
                "current": self.rest_oi_current,
                "history": self.rest_oi_history,
                "history_days": self.oi_history_days,
                "intervals": list(self.oi_intervals),
                "native_sampling": self.rest_oi_history,
            },
            "funding": {"current": self.rest_funding, "history": self.rest_funding,
                        "history_days": self.funding_history_days},
            "mark_index": self.rest_mark_index,
            "long_short": {
                "supported": self.rest_long_short,
                "kinds": list(self.long_short_kinds),
                "history_days": self.funding_history_days,
            },
            "taker_ratio": {"supported": self.rest_taker_ratio,
                            "history_days": self.taker_ratio_days},
            "liquidation": {"ws": self.liquidation_ws, "history": self.liquidation_history},
            "trades": {"ws": self.trades_ws},
            "orderbook": {"ws": self.orderbook_ws},
            "ws_klines": self.ws_klines,
            "ohlcv_fields": {
                "quote_volume": self.native_quote_volume,
                "trades": self.native_trade_count,
                "taker_buy_base": self.native_taker_buy,
                "taker_buy_quote": self.native_taker_buy,
            },
            "notes": self.notes,
            "docs": list(self.docs),
        }


_BINANCE_FAPI = "https://fapi.binance.com"
_BINANCE_VISION = "https://data.binance.vision"
_OKX_DOCS = "https://www.okx.com/docs-v5/en/"

CAPABILITY_MATRIX: tuple[Capability, ...] = (
    Capability(
        exchange="binance", market_type="spot", label="Binance Spot",
        rest_ohlcv=True, native_quote_volume=True, native_trade_count=True,
        native_taker_buy=True, funding_history_days=None,
        notes="Spot has no OI/funding/liquidation. Public Vision archive is the independent OHLCV reference.",
        docs=("https://developers.binance.com/docs/binance-spot-api-docs", _BINANCE_VISION),
    ),
    Capability(
        exchange="binance", market_type="usdm_perp", label="Binance USDⓈ-M Perpetual",
        rest_ohlcv=True, rest_oi_current=True, rest_oi_history=True,
        oi_history_days=30, oi_intervals=BINANCE_OI_INTERVALS,
        rest_funding=True, funding_history_days=None, rest_mark_index=True,
        rest_long_short=True,
        long_short_kinds=("global_account", "top_account", "top_position"),
        rest_taker_ratio=True, taker_ratio_days=30,
        liquidation_ws=True, liquidation_history=False,
        notes=("OI history is exchange-native sampled at fixed periods and only ~30 days; "
               "amount is contracts, value is quote notional. Liquidations are WS-only; "
               "no history endpoint. Ratios are 30-day native samples, not OHLCV."),
        docs=("https://developers.binance.com/docs/derivatives/usds-margined-futures", _BINANCE_FAPI),
    ),
    Capability(
        exchange="binance", market_type="coinm_perp", label="Binance COIN-M Perpetual",
        rest_ohlcv=True, rest_oi_current=True, rest_oi_history=True,
        oi_history_days=30, oi_intervals=BINANCE_OI_INTERVALS,
        rest_funding=True, rest_mark_index=True, rest_long_short=True,
        long_short_kinds=("global_account", "top_account", "top_position"),
        rest_taker_ratio=True, taker_ratio_days=30,
        liquidation_ws=True, liquidation_history=False,
        notes="Not enabled in FinPulse V2 yet; inverse contract units require explicit contract-size handling.",
    ),
    Capability(
        exchange="okx", market_type="spot", label="OKX Spot",
        rest_ohlcv=True, native_quote_volume=True, native_trade_count=True,
        native_taker_buy=True,
        notes="No OI/funding. OKX confirms candle quote volume; keep the raw row for verification.",
        docs=(_OKX_DOCS,),
    ),
    Capability(
        exchange="okx", market_type="okx_swap", label="OKX Perpetual",
        rest_ohlcv=True, rest_oi_current=True, rest_oi_history=True,
        oi_history_days=30, oi_intervals=OKX_RATIO_INTERVALS,
        rest_funding=True, funding_history_days=None, rest_mark_index=True,
        rest_long_short=True, long_short_kinds=("global_account", "top_account", "top_position"),
        rest_taker_ratio=True, taker_ratio_days=30,
        liquidation_ws=True, liquidation_history=False,
        notes=("OKX OI history is Rubik aggregate/sampled data; contract size must be read from "
               "public instruments. Do not mix OKX OI with Binance OI."),
        docs=(_OKX_DOCS,),
    ),
)


def capability_for(exchange: str, market_type: str) -> Capability:
    for cap in CAPABILITY_MATRIX:
        if cap.exchange == exchange and cap.market_type == market_type:
            return cap
    raise KeyError(f"no capability entry for {exchange}:{market_type}")


def matrix_dicts() -> list[dict]:
    return [cap.to_dict() for cap in CAPABILITY_MATRIX]
