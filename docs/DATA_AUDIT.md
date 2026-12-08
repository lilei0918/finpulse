# Market Data Audit

Date: 2026-12-08. Scope: current V1 crypto REST/WS/history + V2 integration.
No exchange private endpoints were used.

## 1. V1 findings

### Kline gaps and history

- Historical K-lines live in `kline.db` (`KlineStore`) with a 12-column Binance row
  contract.  On 2026-12-07 a real defect was fixed: when the local window contained an
  internal gap, `/api/klines` returned the gapped local array as complete.  The fixed
  path now rejects internal gaps, falls back to archive/WS and schedules repair.
- Baseline size: 518.76 MB; futures 15m ~1.10M rows, 1h ~558k, 1d ~18k
  (`docs/market_data/quality_report.json`).
- Audited BTC/ETH/SOL 5m/15m/1h/4h/1d futures and spot series currently report no
  internal gaps; this is a point-in-time report, not a guarantee for every symbol.

### OI

- V1 collector (`app/derivatives.py`) calls Binance `openInterestHist` with a fixed
  `period=5m`, limit 500 for startup backfill.
- The comment claims "last 30 days", but 500 × 5m is only ~41.7 hours.  This is a
  documentation/coverage bug; no full 30-day native OI history is guaranteed.
- V1 storage has only `oi` and optional `oi_value`; it does not store contract size,
  units, exchange identity, or whether a value is native sampled vs derived.
- V1 polling records limit=2 every 300s and uses `INSERT OR REPLACE`; it is an
  observation series, not a native OHLCV series.
- V1 OI ratios and funding are collected for a small symbol set (`PERP_SYMBOLS` in
  `binance_futures.py`, currently BTC/ETH); other configured perpetuals may lack them.

### Units / identity

- V1 storage keys on `symbol` only in `derivatives.db`; no exchange/market type.
- V1 bars separate futures/spot by `market`, but derivative metrics do not.
- Missing values are generally `None`, but the legacy comments and UI could still
  imply full history where only observations exist.

### Ratios / liquidations

- V1 does not persist global/top long-short ratios or taker buy/sell ratio at all.
- V1 liquidations are WS observation only and already mark `coverage_start`; they are
  not a market-wide total.

## 2. V2 corrections

- Explicit `Instrument` identity: exchange, market type, native/canonical symbol,
  base/quote/settle.
- `OpenInterestPoint` stores `amount_unit="contracts"`, quote value/currency, optional
  base quantity and `native_sampling` flag.
- OI deltas only across adjacent samples; gaps split the series.
- Missing Taker/quote fields remain `None`; no zero fill.
- Contract matrix marks 30-day native OI and WS-only liquidations.
- `market_data_v2.db` isolates V2 metrics until migration.
- V2 shadow comparison reports field-level diffs rather than declaring equality.

## 3. Real contract evidence

`scripts/market_data_v2_contract.py` on 2026-12-08:

- BTCUSDT/ETHUSDT/SOLUSDT: 149 closed 5m bars each compared against official Binance
  REST; **0 mismatches**.
- Same symbols: 19-20 native OI samples compared against official `openInterestHist`;
  **0 amount/value mismatches**.
- Each symbol: 288 closed 5m bars from 2026-12-06 compared against the independent
  Binance Vision daily ZIP; **0 mismatches**.
- The current unclosed candle is excluded from pass/fail because exchanges legitimately
  mutate it; a preliminary run showed differences only on that open bar.

## 4. Still open

- Full 30-day OI pagination is implemented in the adapter but **not yet scheduled
  continuously**; only the last 500 samples were collected in this milestone.
- OKX per-instrument OI/ratio contract validation is not complete.
- Cryptofeed 3.0.5 cp313 Windows wheel exists; Windows CI is being rebuilt with Python
  3.13 to verify packaging. Cryptofeed 2.4.1 was rejected after it connected to the
  legacy Binance `/stream` URL and closed without delivering trades.
- No real Windows 11 installation test.
- V2 is not the default; migration/cutover remains pending.
