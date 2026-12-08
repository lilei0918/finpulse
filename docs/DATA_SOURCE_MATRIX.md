# Data Source Capability Matrix

Last verified: 2026-12-08.  Matrix source of truth: `app/market_data/capabilities.py`.
This matrix describes exchange-native capabilities, not what FinPulse currently
collects. "native sampling" means the exchange exposes samples; it does **not** mean
the metric is an OHLCV candle.

## Version / license audit

| Project | Pinned | Verified latest | License | Decision |
|---|---|---|---|---|
| CCXT | `4.5.50` | `4.5.96` (commit `7fb5952f654d6868922c38a02872409cee964619`) | MIT | Pin 4.5.50: 4.5.96 hard-pins `cffi==2.0.0`, conflicting with the project's `yfinance` -> `curl-cffi` `cffi>=2.1.1`; 4.5.50 is the verified compatible release. |
| Cryptofeed | `3.0.5` | `3.0.5` (commit `c8fd69b08849a66d1819859062d5ebf18c2271df`) | XFree86 / Other | Pin 3.0.5: current Binance WS routes, Python >=3.13, Windows cp313 wheel verified. Python 3.12 environments have no Cryptofeed dependency and keep V1 realtime. 2.4.1 was tested and **fails** against the 2026 Binance `/stream` route (connects then closes). |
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
- Cryptofeed 3.0.5 real trade callback contract was verified on 2026-12-08:
  `BTC-USDT-PERP`, >20 trades in 15 seconds, correct exchange timestamp and source.

## FinPulse V2 routing (current)

| Data type | V2 implementation | Default |
|---|---|---|
| Crypto quote price/trades | Cryptofeed 3 `trades` via `CryptofeedQuoteSource` when `MARKET_DATA_V2_QUOTES=v2` | V1 WS |
| 24h change/volume | CCXT REST ticker every 20s in V2 quote source | V1 WS/REST |
| Funding/mark/index | Cryptofeed funding channel + raw index fields | V1 WS/REST |
| OI/funding/ratios history | CCXT REST + V2 scheduler | V2 opt-in |
| Liquidations | Cryptofeed primary mode; V1 WS otherwise | V1 WS |
| Kline/OHLCV | V2 CCXT path in `MARKET_DATA_ENGINE=v2`; V1 otherwise | V1 |
| History archive | Binance Vision / KlineStore; Freqtrade sidecar pending | V1 Vision |

## Unsupported / not claimed

- No exchange-native historical liquidation series via REST.
- No native OI at arbitrary periods; no interpolation.
- OKX OI Rubik coverage and periods require final contract matrix before cut-over.
- COIN-M is matrix-only; not enabled in FinPulse V2.
- Windows Python is moved to 3.13 in the Actions workflow so the cp313 Cryptofeed
  wheel can be installed; the actual Windows package with Cryptofeed is rebuilt in CI.
- Local NixOS production service is still Python 3.12/V1; it must be moved to a
  3.13 environment before Cryptofeed realtime can be enabled there.
