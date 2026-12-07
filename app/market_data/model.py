"""Canonical, provenance-preserving market-data models.

Nothing in this module fills missing values.  ``None`` means "not provided by
the source"; synthetic rows are represented explicitly and must never be
written to the raw-data tables without a ``synthetic``/provenance flag.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

NS_MS = 1_000_000
US_MS = 1_000
MS = 1


def utc_ms(value: Any, *, field_name: str = "timestamp") -> int:
    """Normalise seconds/milliseconds/microseconds/nanoseconds to UTC ms.

    The conversion is deliberately explicit.  A timestamp in seconds is only
    accepted when it is smaller than 10^11; this keeps the common 2020s ranges
    unambiguous and fails loudly instead of silently shifting a series.
    """
    if value is None or value == "":
        raise ValueError(f"{field_name} is missing")
    try:
        raw = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid {field_name}: {value!r}") from exc
    if raw <= 0:
        raise ValueError(f"{field_name} must be positive: {raw}")
    if raw >= 100_000_000_000_000_000:  # ns
        return raw // NS_MS
    if raw >= 100_000_000_000_000:  # us
        return raw // US_MS
    if raw >= 100_000_000_000:  # ms
        return raw
    return raw * 1000


def as_float(value: Any) -> Optional[float]:
    """Return a finite float or None.  Never turns missing data into zero."""
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def as_int(value: Any) -> Optional[int]:
    number = as_float(value)
    return int(number) if number is not None else None


@dataclass(frozen=True)
class Instrument:
    """Exchange + market identity, separate from the question mark symbol."""

    exchange: str
    market_type: str  # spot | usdm_perp | coinm_perp | okx_swap
    native_symbol: str
    canonical_symbol: str
    base: str
    quote: str
    settle: Optional[str]
    ccxt_symbol: str
    ccxt_exchange: str
    contract_size: Optional[float] = None
    linear: Optional[bool] = None

    def __post_init__(self) -> None:
        if not self.exchange or not self.canonical_symbol:
            raise ValueError("instrument exchange/canonical_symbol is required")
        if self.market_type not in {"spot", "usdm_perp", "coinm_perp", "okx_swap"}:
            raise ValueError(f"unsupported market_type: {self.market_type}")

    @property
    def identity(self) -> str:
        return f"{self.exchange}:{self.market_type}:{self.native_symbol}"

    @property
    def is_perp(self) -> bool:
        return self.market_type != "spot"

    def to_dict(self) -> dict[str, Any]:
        return {
            "identity": self.identity,
            "exchange": self.exchange,
            "market_type": self.market_type,
            "native_symbol": self.native_symbol,
            "canonical_symbol": self.canonical_symbol,
            "base": self.base,
            "quote": self.quote,
            "settle": self.settle,
            "ccxt_symbol": self.ccxt_symbol,
            "contract_size": self.contract_size,
            "linear": self.linear,
        }


@dataclass
class Bar:
    """One OHLCV bar.  ``raw`` is the unmodified exchange row/object."""

    ts: int
    open: Optional[float]
    high: Optional[float]
    low: Optional[float]
    close: Optional[float]
    volume: Optional[float]
    quote_volume: Optional[float] = None
    trades: Optional[int] = None
    taker_buy_base: Optional[float] = None
    taker_buy_quote: Optional[float] = None
    closed: bool = True
    source: str = ""
    raw: Any = field(default=None, repr=False)
    synthetic: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts, "open": self.open, "high": self.high, "low": self.low,
            "close": self.close, "volume": self.volume,
            "quote_volume": self.quote_volume, "trades": self.trades,
            "taker_buy_base": self.taker_buy_base,
            "taker_buy_quote": self.taker_buy_quote,
            "closed": self.closed, "source": self.source,
            "synthetic": self.synthetic,
        }


@dataclass
class OpenInterestPoint:
    """Native OI sample.  ``amount`` is contracts; base/quote are optional.

    We do not assume that contracts equal base coins.  For Binance USD-M the
    exchange metadata supplies a contract size and the API returns a contract
    amount; a caller may compute base quantity only when that metadata exists.
    """

    ts: int
    amount: Optional[float]
    amount_unit: str = "contracts"
    value: Optional[float] = None
    value_currency: Optional[str] = None
    base_quantity: Optional[float] = None
    interval: str = "5m"
    source: str = ""
    native_sampling: bool = True
    raw: Any = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts, "amount": self.amount, "amount_unit": self.amount_unit,
            "value": self.value, "value_currency": self.value_currency,
            "base_quantity": self.base_quantity, "interval": self.interval,
            "source": self.source, "native_sampling": self.native_sampling,
        }


@dataclass
class FundingPoint:
    ts: int
    rate: Optional[float]
    mark_price: Optional[float] = None
    source: str = ""
    raw: Any = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {"ts": self.ts, "rate": self.rate, "mark_price": self.mark_price, "source": self.source}


@dataclass
class RatioPoint:
    """One exchange ratio sample (long/short or taker)."""

    ts: int
    kind: str
    long: Optional[float] = None
    short: Optional[float] = None
    ratio: Optional[float] = None
    buy: Optional[float] = None
    sell: Optional[float] = None
    source: str = ""
    interval: str = "5m"
    raw: Any = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts, "kind": self.kind, "long": self.long, "short": self.short,
            "ratio": self.ratio, "buy": self.buy, "sell": self.sell,
            "source": self.source, "interval": self.interval,
        }


@dataclass
class LiquidationEvent:
    ts: int
    side: str
    price: Optional[float]
    quantity: Optional[float]
    notional: Optional[float]
    source: str
    exchange_event_id: str = ""
    raw: Any = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.ts, "side": self.side, "price": self.price,
            "quantity": self.quantity, "notional": self.notional,
            "source": self.source, "exchange_event_id": self.exchange_event_id,
        }


def gaps_in_bars(bars: Iterable[Bar], step_ms: int) -> list[tuple[int, int]]:
    """Return closed-interval gaps between consecutive bars.

    This function never inserts bars.  It is used by the quality center and by
    the migration audit to compare sources.
    """
    ordered = sorted((bar.ts for bar in bars if bar.ts > 0))
    gaps: list[tuple[int, int]] = []
    for prev, current in zip(ordered, ordered[1:]):
        if current - prev > step_ms * 1.5:
            gaps.append((prev + step_ms, current - step_ms))
    return gaps


def oi_change(points: Iterable[OpenInterestPoint], *, interval_ms: int) -> list[dict[str, Any]]:
    """Calculate OI deltas only between consecutive true samples.

    Missing samples split the series; no interpolation and no previous-value
    fill.  A delta is emitted only when timestamps are adjacent.
    """
    ordered = sorted(points, key=lambda p: p.ts)
    out: list[dict[str, Any]] = []
    for prev, current in zip(ordered, ordered[1:]):
        if current.ts - prev.ts != interval_ms:
            continue
        if prev.amount is None or current.amount is None:
            continue
        delta = current.amount - prev.amount
        pct = (delta / prev.amount * 100.0) if prev.amount else None
        out.append({
            "ts": current.ts,
            "oi": current.amount,
            "change": delta,
            "change_pct": pct,
            "base_ts": prev.ts,
            "native_sampling": current.native_sampling,
        })
    return out
