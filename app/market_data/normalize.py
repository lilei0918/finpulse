"""Exchange-row normalisers.  Raw rows are retained for provenance audits."""
from __future__ import annotations

import time
from typing import Any, Optional

from .model import (
    Bar, FundingPoint, OpenInterestPoint, RatioPoint, as_float, as_int, utc_ms,
)


def _closed(close_ms: Optional[int], now_ms: Optional[int] = None) -> bool:
    if close_ms is None:
        return True
    return close_ms < (now_ms if now_ms is not None else int(time.time() * 1000))


def binance_bar(row: Any, interval: str, *, source: str = "binance-rest",
                now_ms: Optional[int] = None) -> Bar:
    """Binance 12-column kline -> Bar.  Extra fields stay in ``raw``."""
    if not isinstance(row, (list, tuple)) or len(row) < 6:
        raise ValueError(f"invalid Binance kline: {row!r}")
    ts = utc_ms(row[0])
    close_ms = as_int(row[6]) if len(row) > 6 else None
    return Bar(
        ts=ts,
        open=as_float(row[1]), high=as_float(row[2]), low=as_float(row[3]),
        close=as_float(row[4]), volume=as_float(row[5]),
        quote_volume=as_float(row[7]) if len(row) > 7 else None,
        trades=as_int(row[8]) if len(row) > 8 else None,
        taker_buy_base=as_float(row[9]) if len(row) > 9 else None,
        taker_buy_quote=as_float(row[10]) if len(row) > 10 else None,
        closed=_closed(close_ms, now_ms), source=source, raw=list(row),
    )


def ccxt_bar(row: Any, *, source: str = "ccxt-ohlcv", closed: bool = True) -> Bar:
    if not isinstance(row, (list, tuple)) or len(row) < 6:
        raise ValueError(f"invalid CCXT OHLCV: {row!r}")
    return Bar(
        ts=utc_ms(row[0]), open=as_float(row[1]), high=as_float(row[2]),
        low=as_float(row[3]), close=as_float(row[4]), volume=as_float(row[5]),
        closed=closed, source=source, raw=list(row),
    )


def binance_oi(row: dict, interval: str, *, source: str = "binance-fapi", contract_size: Optional[float] = None) -> OpenInterestPoint:
    ts = utc_ms(row.get("timestamp", row.get("time")), field_name="oi timestamp")
    amount = as_float(row.get("sumOpenInterest"))
    value = as_float(row.get("sumOpenInterestValue"))
    base = None
    if amount is not None and contract_size is not None and contract_size > 0:
        base = amount * contract_size
    return OpenInterestPoint(
        ts=ts, amount=amount, amount_unit="contracts", value=value,
        value_currency="quote", base_quantity=base, interval=interval,
        source=source, native_sampling=True, raw=row,
    )


def binance_funding(row: dict) -> FundingPoint:
    ts = utc_ms(row.get("fundingTime", row.get("timestamp")), field_name="funding timestamp")
    return FundingPoint(
        ts=ts, rate=as_float(row.get("fundingRate")),
        mark_price=as_float(row.get("markPrice")), source="binance-fapi", raw=row,
    )


def binance_ratio(row: dict, kind: str, interval: str) -> RatioPoint:
    ts = utc_ms(row.get("timestamp"), field_name="ratio timestamp")
    if kind == "taker":
        return RatioPoint(
            ts=ts, kind=kind, ratio=as_float(row.get("buySellRatio")),
            buy=as_float(row.get("buyVol")), sell=as_float(row.get("sellVol")),
            source="binance-fapi", interval=interval, raw=row,
        )
    return RatioPoint(
        ts=ts, kind=kind, long=as_float(row.get("longAccount")),
        short=as_float(row.get("shortAccount")),
        ratio=as_float(row.get("longShortRatio")),
        source="binance-fapi", interval=interval, raw=row,
    )
