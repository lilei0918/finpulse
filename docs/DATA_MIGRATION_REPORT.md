# Market Data V2 Migration Report

Date: 2026-12-08. Mode: **additive / opt-in**, V1 still default.

## 1. Backup

Before integration work the active stores were backed up with SQLite's backup API
(consistent snapshot, no WAL copy shortcut):

```text
/home/lilei/.local/share/finpulse/backups/marketdata-v1-20261208-073719/
  kline.db        543,961,088 -> 544,112,640 bytes
  derivatives.db   21,790,720 bytes
  sources.yaml
```

Existing dated backups are also present under the same directory.  The backup is
outside Git and must be kept until the V2 cut-over is accepted.

## 2. Baseline

From `scripts/market_data_v2_quality.py` -> `docs/market_data/quality_report.json`:

| Store | Size | Rows |
|---|---:|---:|
| `kline.db` | 518.76 MB | futures 15m 1,101,024; 1h 557,659; 1d 18,215; plus other intervals |
| `derivatives.db` | 20.78 MB | OI 93,310; funding 1,271; liquidations 59,250 |
| `market_data_v2.db` | isolated | OI 1,500; funding 1,500; ratio 6,000 at this checkpoint |

V1 audited series (BTC/ETH/SOL, futures+spot, 5m/15m/1h/4h/1d) report no internal gaps
at this point in time.

## 3. What was migrated

### Legacy derivative observations -> V2

`scripts/market_data_v2_migrate.py --apply` copied the accumulated V1 derivative
observations into V2 with explicit provenance:

```text
47 symbols
OI rows:        96,502
Funding rows:   1,344
Liquidation rows: 60,213
```

V1 OI is copied as `source=v1-migrated`, `amount_unit=contracts`,
`native_sampling=true`, interval `5m`.  V1 did not persist contract size, so
`base_quantity` is `None`; no interpolation or fill was performed.  Re-running the
migration is idempotent.  Report:
`docs/market_data/derivatives_migration_report.json`.

V2 total after migration: ~102.9k OI, 2.8k funding, 60.2k liquidations.

Nothing was destructively removed.  The V2 module reads/writes only its own tables and
endpoints.  `/api/klines` switches to CCXT only when `FINPULSE_MARKET_DATA_ENGINE=v2`.
The existing V1 rows remain untouched, so the V1 endpoint remains a rollback path.

## 4. Cut-over stages

1. **Shadow (not yet run continuously):** enable V2 reads for BTC/ETH/SOL and record
   `/api/market-data/v2/shadow` field diffs; keep V1 authoritative.
2. **Dual-read review:** verify contract reports, OI coverage, latencies and health
   center for at least 7 days.
3. **V2 default:** set the environment to `v2` in the service unit; V1 remains loaded
   for fallback.  Run `/api/kline-health` and installer smoke tests.
4. **Data ownership handoff:** stop V1 collectors for crypto, retain V1 DB read-only
   for rollback, and only then consider deleting obsolete V1 source modules.
5. **Cleanup:** delete V1 fallback after the rollback window; never run two writers for
   the same series.

## 5. Rollback

No data has been rewritten.  Rollback is changing the environment back to `v1` and
restarting the backend; see `ROLLBACK_GUIDE.md`.  If a future migration copies rows,
the SQLite snapshot backup above is the restore source.

## 6. Known migration risks

- `market_data_v2.db` now has a 30-day native OI backfill for the enabled scheduler
  symbols (BTC/ETH/SOL) plus 500-row funding/ratio seeds; the scheduler keeps the
  OI series current.  Coverage is still symbol-scoped, not the entire watchlist.
- OI values are native samples, not candles; UI consumers must be migrated to show
  units and sampling semantics.
- Freqtrade 2026.11 is installed in an isolated local `.venv-freqtrade` and verified
  for download/Feather import into `KlineStore`; it is still GPL sidecar-only and is
  not bundled into Windows/Electron. Windows 11 sidecar validation remains pending.
- V2 was cut over early on 2026-12-08 after 59k comparisons and full contract/E2E
  evidence; the 168h shadow target was not fully elapsed.  V1 remains available
  through the preserved shadow drop-in/legacy code for rollback.
