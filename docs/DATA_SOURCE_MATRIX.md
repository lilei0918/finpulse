# Data Source Capability Matrix

Last verified: 2026-12-08.  Matrix source of truth: `app/market_data/capabilities.py`.
This matrix describes exchange-native capabilities, not what FinPulse currently
collects. "native sampling" means the exchange exposes samples; it does **not** mean
the metric is an OHLCV candle.

## Version / license audit

| Project | Pinned | Verified latest | License | Decision |
|---|---|---|---|---|
| CCXT | `4.5.50` | `4.5.96` (commit `7fb5952f654d6868922c38a02872409cee964619`) | MIT | Pin 4.5.50: 4.5.96 hard-pins `cffi==2.0.0`, conflicting with the project's `yfinance` -> `curl-cffi` `cffi>=2.1.1`; 4.5.50 is the verified compatible release. |
| Cryptofeed | `2.4.1` | `3.0.5` (commit `c8fd69b08849a66d1819859062d5ebf18c2271df`) | XFree86 / Other | Pin 2.4.1: 3.0.5 requires Python >=3.13, project runtime is 3.12. 2.4.1 has no Windows wheel; optional extra/source build documented. |
| Freqtrade | `2026.11` | `2026.11` (commit `5defb92b6064de80c19c197f7d7668015118f4ba`) | GPL-3.0 | External sidecar only; not imported or bundled. |
| Binance public data | official archive | live | Binance terms | Read-only independent reference; no redistribution beyond local cache. |
| PyArrow (optional history) | `26.0.1` | `26.0.1` | Apache-2.0 | Optional `history` extra only; Feather/Parquet import. |

## Capability matrix

| Exchange | Market | OHLCV | OI current | OI history | OI periods | Funding | Mark/Index | Long/Short | Taker ratio | Liquidation | Trades | Order book |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Binance | Spot | ✅ | — | — | — | — | — | — | — | — | WS | WS |
| Binance | USDⓈ-M perp | ✅ | ✅ | ✅ (~30d) | 5m/15m/30m/1h/2h/4h/6h/12h/1d | ✅ | ✅ | ✅ global/top account/top position (~30d) | ✅ (~30d) | WS only (no history) | WS | WS |
| Binance | COIN-M perp | ✅ | ✅ | ✅ (~30d) | same | ✅ | ✅ | ✅ | ✅ | WS only | WS | WS |
| OKX | Spot | ✅ | — | — | — | — | — | — | — | — | WS | WS |
| OKX | Perpetual | ✅ | ✅ | ✅ Rubik sampled | 5m/15m/30m/1h/4h/1d (verified subset) | ✅ | ✅ | ✅ | ✅ | WS only | WS | WS |

## Field semantics

| Field | Binance USD-M | OKX | FinPulse handling |
|---|---|---|---|
| volume | base volume | base volume | stored as `Bar.volume`, no unit conversion |
| quote_volume | USDT notional | quote volume | stored separately |
| trades | trade count | trade count (where provided) | `None` when absent, never 0-filled |
| taker buy base/quote | native kline columns 9/10 | depends on endpoint | kept in `Bar`; raw preserved |
| OI amount | contracts | contracts / base units by instrument | `amount`, `amount_unit="contracts"` |
| OI value | USDT notional | USDT notional | `value`, `value_currency="quote"` |
| OI base quantity | amount × contract size only when known | only when metadata known | `base_quantity`; otherwise `None` |
| funding | fundingRate, markPrice, fundingTime | native | `FundingPoint`, UTC ms |
| long/short | account ratio fields | Rubik | `RatioPoint.kind` |
| taker | buyVol/sellVol/buySellRatio | Rubik | `RatioPoint` with buy/sell |
| liquidation | forceOrder WS only | WS only | no historical endpoint; coverage marked as local observation |

## Rate / history limits

- Binance USD-M OI history: fixed periods, ~30 days; endpoint page limit 500.
- Binance long/short and taker ratio: fixed periods, ~30 days; page limit 500.
- Binance funding: settlement history; page limit 1000 via CCXT.
- Binance klines: 1500 per request; V2 adapter pages backward for larger windows.
- Binance Vision: daily/monthly ZIP archive; T+1 publication; independent validation.
- Cryptofeed Binance OI is REST polling and shares the CCXT/global REST budget.

## Unsupported / not claimed

- No exchange-native historical liquidation series via REST.
- No native OI at arbitrary periods; no interpolation.
- OKX OI Rubik coverage and periods require final contract matrix before cut-over.
- COIN-M is matrix-only; not enabled in FinPulse V2.
- Real Windows packaging of Cryptofeed 2.4.1 is **not verified** yet because no Windows
  wheel is published; source build compatibility must be tested in CI.
