# Market Data Quality Report

Generated: 2026-12-08 (Asia/Shanghai).  Machine-readable details:
`docs/market_data/contract_report.json`, `docs/market_data/quality_report.json`.

## 1. Real-market contract results

Command:

```bash
PYTHONPATH=. .venv/bin/python scripts/market_data_v2_contract.py \
  --out docs/market_data/contract_report.json
```

Result: **PASS** for BTCUSDT, ETHUSDT, SOLUSDT.

| Symbol | Closed 5m vs Binance REST | Native OI vs REST | 2026-12-06 vs Binance Vision |
|---|---:|---:|---:|
| BTCUSDT | 149 compared / 0 mismatch | 19 compared / 0 mismatch | 288 bars / 0 mismatch |
| ETHUSDT | 149 compared / 0 mismatch | 20 compared / 0 mismatch | 288 bars / 0 mismatch |
| SOLUSDT | 149 compared / 0 mismatch | 20 compared / 0 mismatch | 288 bars / 0 mismatch |

Comparison is field-level: open, high, low, close, volume, quote volume, trades,
taker-buy base/quote.  OI compares contract amount and quote value.  The unclosed
current candle is excluded and documented; it is expected to differ while forming.

## 2. OI quality

- Native Binance OI history is sampled; amount is **contracts**, value is quote notional.
- Latest 500 5m samples per BTC/ETH/SOL are stored in V2 with zero gaps and no
  interpolation.  `latest_change` is calculated only from adjacent samples.
- V1's 500-row backfill is ~41.7 hours, not 30 days; V2 exposes this distinction.
- No OI value is summed with volume or treated as a candle.
- The current OI snapshot is returned separately from the native sample series and is
  not appended to it.

## 3. Ratios / funding

- V2 fetched 500 funding points and 500 samples for each of global account, top account,
  top position and taker ratio for BTC/ETH/SOL at this checkpoint.
- Ratio periods are native sampled periods (5m tested); no interpolation between periods.
- Write is idempotent on `(exchange, market_type, symbol, kind, interval, ts)`.

## 4. Gap / stale policy

- Every detector reports gaps, duplicates, latest age and completeness; it does not
  repair or fabricate rows.
- `oi_health` flags missing native samples as `partial`; it never fills them.
- A missing OI sample breaks the delta chain.
- `Bar.synthetic` exists for display/backtest layers only and must never be written as
  raw exchange data.  V2 ingestion currently produces `synthetic=False` everywhere.

## 5. Known limitations

- Full 30-day OI backfill is implemented as pagination but not yet scheduled for all
  symbols; the current DB has a 500-sample window per symbol.
- OKX per-instrument OI/ratio and Cryptofeed realtime integration are not yet accepted.
- V1 remains the default; this report does not claim V2 is complete.
- No Windows 11 real-device validation.
- Cryptofeed shadow trades are verified on Linux/Python 3.13; primary liquidation
  capture is verified and persisted.  A live 18-second BTCUSDT trade shadow compared
  643 Cryptofeed trades with the active V1 tick: 0 mismatches over 5 bps, average
  0.303 bps, max 1.836 bps.  A second 20s run persisted 393 comparisons per hour
  with 0 mismatches, avg 0.503 bps, max 2.234 bps.  The durable
  `shadow_quote_stats` table now supplies the 7-day window; it is not yet complete.


## All-symbol REST/OI audit (2026-12-08)

All 36 configured Binance USD-M futures symbols passed the CCXT-vs-official REST
contract: 5,364 OHLCV rows and 720 native OI samples, 0 mismatches
(`docs/market_data/contract_report_all.json`).  Vision archive remains the independent
cross-check for BTC/ETH/SOL; it was intentionally skipped in this full REST sweep.


## Legacy derivative migration (2026-12-08)

V1 accumulated derivative observations were copied into V2: 96,502 OI, 1,344
funding and 60,213 liquidation rows across 47 symbols.  OI is marked as native 5m
sampling with contract units and `v1-migrated` provenance; no values were
interpolated or zero-filled.
