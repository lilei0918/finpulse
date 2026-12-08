# FinPulse Market Data Engine V2 — Architecture

Status: **V2 is implemented as an opt-in engine; V1 remains the default.**
Last updated: 2026-12-08 (Asia/Shanghai)

## 1. Ownership

| Layer | Owner | Responsibility |
|---|---|---|
| REST public data | **CCXT** | exchange symbols, OHLCV, native OI current/history, funding, long/short and taker ratios, mark/index prices, order book, trades |
| Realtime | **Cryptofeed** (optional) | trades, candles, funding, order book, liquidation callbacks; Binance WS routing |
| Bulk history | **Freqtrade** (external sidecar) | download-data, timerange expansion, Feather/JSON history management |
| Official archive | **Binance Vision** | independent historical OHLCV reference and validation source |
| Correctness, storage, indicators, research, UI | **FinPulse** | identity, units, provenance, quality center, SQLite access, indicators, FastAPI/React/Electron |

No engine may silently substitute another exchange or another market type. Spot and
USD-M futures use separate identities and separate storage keys.  V2 supports Binance
Spot and USD-M perpetuals; OKX is explicitly out of scope and the old V1 fallback is
rollback-only.

## 2. Runtime modes

`FINPULSE_MARKET_DATA_ENGINE`:

- `v1` (default): existing sources, `/api/klines`, `DerivativeCollector`; V2 module is dormant.
- `v2`: `/api/klines` uses CCXT for crypto identities; `/api/market-data/v2/*` is active.
- `shadow`: reserved for non-authoritative side-by-side comparisons; it must not alter V1 responses.

Example:

```bash
FINPULSE_MARKET_DATA_ENGINE=v2 \
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765
```

V2 initialization is additive: failure logs a warning and leaves V1 available. The
V2 SQLite database is created lazily by `MarketDataV2Store`; it is not a replacement
for `kline.db` until the cut-over criteria are met.

## 3. Components

```
app/market_data/
  model.py             canonical Instrument/Bar/OI/Funding/Ratio types + UTC units
  capabilities.py      static capability matrix (exchange/market/data type)
  normalize.py         Binance REST rows -> canonical types
  instruments.py       config symbol -> explicit exchange identity
  ccxt_adapter.py      async CCXT REST adapter, one request semaphore and shared limiter
  cryptofeed_feed.py   optional isolated realtime FeedHandler thread
  freqtrade_adapter.py optional external Freqtrade history sidecar
  store.py             V2 SQLite metrics/provenance (OI/funding/ratios/health)
  health.py            gap/completeness/staleness detectors
  engine.py            orchestration, shadow diff, API-facing methods
```

### CCXT

- One exchange object per CCXT id inside the adapter.
- `enableRateLimit=True`; all V2 REST calls pass through one semaphore.
- Native Binance raw endpoints are invoked through CCXT (`fapiDataGetOpenInterestHist`,
  `fapiPublicGetKlines`, ratio endpoints) so rate limiting and signing conventions stay
  in one place.
- Raw rows are retained in memory objects (`Bar.raw`, `OpenInterestPoint.raw`); the
  database currently stores normalized values plus raw JSON where applicable.

### Cryptofeed

- Runs in a separate thread with its own event loop.
- Uses Cryptofeed 3.0.5 (`run_async`, async callbacks) on Python >=3.13; the adapter
  retains a 2.x compatibility path for old environments.
- Emits normalised payloads back to the FastAPI loop through `call_soon_threadsafe`.
- Real Binance BTC-USDT-PERP trade capture was verified from the adapter.
- Cryptofeed `open_interest` is REST polling, **not** an exchange-native OI WS stream.
  It must be budgeted together with CCXT REST; it must not be counted as WS-native OI.
- **shadow:** `FINPULSE_MARKET_DATA_V2_REALTIME=shadow` records trades for the health
  center while V1 remains authoritative.  Live verification: 2,010 BTCUSDT-PERP
  trades in 20 seconds, 0 errors.
- **primary liquidations:** `...=primary` makes Cryptofeed the authoritative
  forceOrder source for enabled symbols.  V1 `DerivativeCollector` runs with
  `enable_liquidation=False`; V2 persists idempotent events; V1 liquidation API and
  indicator context read the V2 table.  Live verification on 2026-12-08 captured and
  persisted a real BTCUSDT liquidation with `authoritative=true`.
- **quote shadow:** in shadow mode, each Cryptofeed trade is compared with the active
  V1 tick using the same native symbol; health records compared/mismatched counts,
  average and max basis-point difference.  Live 643-trade sample: 0 mismatches over
  5 bps, avg 0.303 bps.
- Still pending: making Cryptofeed authoritative for quote/trade/candle streams and
  stopping the V1 market WS after the 7-day shadow window.

### Cryptofeed quote source (cut-over candidate)

In `v2` engine mode, `CryptofeedQuoteSource` is the default quote source on
Python >=3.13 with Cryptofeed installed (override with
`FINPULSE_MARKET_DATA_V2_QUOTES=v1`).  When V2 quotes are active, realtime defaults
to `primary` liquidations: Cryptofeed owns liquidations and V1's forceOrder WS is
disabled.  `shadow` mode stays V1-authoritative.  It replaces the V1 `BinanceFuturesSource`
quote role:

- Cryptofeed: trades, funding/mark, open interest, book ticker.
- CCXT REST: 24h percentage/volume/quote volume refresh every 20s.
- Kline history/indicators remain on the V2/legacy KlineStore paths.
- Source keeps the display name `binance_futures`, so frontend source status and
  tick dispatch remain compatible.
- Watchlist add/remove rebuilds the feed subscriptions on the running loop (V2 quote
  source), so dynamic watchlist changes do not leave stale streams.
- A supervisor restarts a dead Cryptofeed thread every 15s; the 20s CCXT ticker
  fallback continues to provide quotes while the feed is reconnecting.
- V1 `BinanceFuturesSource` and OKX automatic failover are not started in this mode;
  this avoids two quote writers and cross-exchange mixing.
- Futures and Spot each have their own Cryptofeed quote source (`binance_futures`,
  `binance_spot`); Spot subscribes trades/ticker only.
- Live test on 2026-12-08: 36 futures + spot symbols, `ticks=325`, both sources
  connected with `detail=cryptofeed+ticker`, 30k/4.6k Cryptofeed messages, UI
  rendered 29 watch rows.
- This mode is opt-in; a 7-day run is still required before it becomes the default.

### Background scheduler

`MarketDataV2Scheduler` is started only in `v2` mode.  It has one loop per metric
family with a global concurrency cap of 2 and never overlaps a family run.  Initial
OI backfill is 10,000 native 5m samples (~30 days); subsequent cycles fetch 2 samples.
In v2 mode V1 `DerivativeCollector` keeps only the liquidation WS and does not collect
OI/funding, so each metric has exactly one writer.  `/api/derivatives/oi` and
`/api/derivatives/funding` transparently read the V2 series while the frontend
contract stays unchanged.

### Freqtrade

- GPL-3.0: invoked only as an external executable (`FINPULSE_FREQTRADE_BIN`), never
  imported into the FinPulse process and never bundled into the Electron/PyInstaller
  artifact.
- Pinned version: `2026.11`; adapter verifies `freqtrade --version`.
- Output is treated as read-only history. `fill_up_missing`, `ohlcv_fill_up_missing_data`
  and similar helpers are not called in the raw ingestion path.
- Without the sidecar, history falls back to CCXT/Binance Vision.
- Local sidecar (2026-12-08): Freqtrade 2026.11 in an isolated `.venv-freqtrade`;
  the app's FreqtradeHistoryAdapter detects it, runs `--userdir/--datadir`, downloads
  futures OHLCV, reads Feather through pyarrow, and imports into `KlineStore` with
  source `freqtrade`.  No `fill_up_missing` helper is used.
- API:
  `GET /api/market-data/v2/history/status
GET /api/market-data/v2/history/coverage
GET /api/market-data/v2/history/coverage/all
POST /api/market-data/v2/history/repair
GET /api/market-data/v2/history/guard
POST /api/market-data/v2/history/guard/scan
GET /api/market-data/v2/vision/validate
GET /api/market-data/v2/vision/status`,
  `POST /api/market-data/v2/history/download` (explicit operator action only).
- Verified: downloaded/imported 576 BTCUSDT 5m bars for 2026-12-01..03; Feather
  contained 997 rows for a wider local test range.

### Binance Vision

- Official daily/monthly archive is the independent reference.
- Used by the contract audit; not mixed into exchange-native OI or WS data.

## 4. Data model and provenance

`Instrument` always carries exchange, market type, native symbol, canonical symbol,
base, quote and settle. `Bar` and derivative points carry source, UTC millisecond
timestamp, closed flag and (where relevant) raw payload.

Timestamps are normalised by magnitude:

- seconds (`< 1e11`) -> ms
- milliseconds (`1e11..1e14`) -> unchanged
- microseconds -> /1000
- nanoseconds -> /1e6

Invalid/missing/zero timestamps raise in normalisation rather than becoming `0`.

## 5. OI rules

- Binance USD-M native OI history is sampled at `5m/15m/30m/1h/2h/4h/6h/12h/1d`,
  retained by the exchange for roughly 30 days.
- `amount` is contracts; `value` is quote notional; `base_quantity` is only
  populated when contract-size metadata is explicitly known.
- OI is never summed as volume, never interpolated, and never backfilled from the
  current snapshot.
- `oi_change` is emitted only for adjacent true samples; a missing sample breaks the
  delta series.
- Non-native OI periods return `unsupported`/`insufficient`; they do not get synthetic
  bars.

## 6. Stores

- `kline.db` (`KlineStore`): V1 active bars, archive shards and repair tasks.
- `derivatives.db` (`DerivativeStore`): V1 OI/funding/liquidation series.
- `market_data_v2.db` (`MarketDataV2Store`): additive V2 OI/funding/ratio/liquidation
  tables with exchange/market/unit/provenance; never dual-written by V1.
- Only one authoritative writer per series exists at a time. Migration must explicitly
  move/copy data and switch readers; it is not a background dual-write.

## 7. API

New, primary-only endpoints (all require V2 enabled except capabilities documentation):

```text
GET /api/market-data/v2/capabilities
GET /api/market-data/v2/health
GET /api/market-data/v2/health-center
GET /api/market-data/v2/bars?symbol=BTCUSDT&interval=5m&limit=500[&spot=true]
GET /api/market-data/v2/oi?symbol=BTCUSDT&interval=5m&hours=24[&days=30][&refresh=true]
GET /api/market-data/v2/funding?symbol=BTCUSDT[&refresh=true]
GET /api/market-data/v2/ratios?symbol=BTCUSDT&interval=5m[&refresh=true]
GET /api/market-data/v2/shadow?symbol=BTCUSDT&interval=5m
GET /api/market-data/v2/realtime
GET /api/market-data/v2/runtime
GET /api/market-data/v2/cutover-check
```

`/api/klines` keeps its original array contract. In `v2` mode it first uses the
shared `KlineStore` (local-first); only stale/gapped windows are fetched from CCXT and
written back with source `ccxt`. It converts bars to the existing 12-column array and
falls back to V1 on failure rather than returning an untagged mix. The production
service currently runs `shadow` mode, so V1 remains the authoritative bar path.

## 8. Non-goals and safety

- No trading, private endpoints or keys are used.
- No spot data is used to silently repair a perpetual series.
- V2 does not delete or rewrite V1 data.
- V1 remains available for rollback for the duration of the migration.


## 9. Cut-over gate

`/api/market-data/v2/cutover-check` reads `shadow_quote_stats` and refuses to
recommend cut-over until:

- at least 168 contiguous expected hourly buckets exist;
- no hour buckets are missing in the window and the latest sample is <2h old;
- at least 10,000 real trade/tick comparisons exist;
- mismatch rate is <= 0.1% (mismatches defined as >10 bps within a 1s timestamp window).

It is read-only and never flips `MARKET_DATA_ENGINE` or
`MARKET_DATA_V2_QUOTES`.


## 10. Current local deployment (2026-12-08)

The NixOS user service is now running the **shadow migration window**:

```text
ExecStart=.venv313/bin/uvicorn app.main:app ...
FINPULSE_MARKET_DATA_ENGINE=shadow
FINPULSE_MARKET_DATA_V2_REALTIME=shadow
FINPULSE_MARKET_DATA_V2_SYMBOLS=BTCUSDT,ETHUSDT,SOLUSDT
```

V1 quotes/klines remain authoritative; V2 runs REST metrics/shadow and Cryptofeed
quote comparison.  The service drop-in is
`~/.config/systemd/user/finpulse-backend.service.d/zz-market-data-v2-shadow.conf`.
Shadow comparisons are timestamp-aligned to a 1s window and flag only >10 bps
differences; normal propagation lag remains visible in `max_bps`.
The 7-day cut-over gate (`/api/market-data/v2/cutover-check`) is accumulating now.


## 11. History audit and repair

`GET /api/market-data/v2/history/coverage` scans the full local series (not only the
last timestamp), returning the first 200 internal gaps, missing count, completeness
and coverage.  `POST .../history/repair` explicitly repairs a range (or the first
internal gap) through `FuturesKlines.fetch_repair_range` and re-audits the result.
Repair is an explicit operator action; no automatic destructive migration runs.


## 12. Periodic history guard

`HistoryGuard` scans BTC/ETH/SOL at 5m/15m/1h every 30 minutes, runs whole-series
integrity analysis, and enqueues internal gaps into the existing repair queue.  It
never creates bars and never uses fill-up logic.  Production check on 2026-12-08:
7 series scanned, 0 gaps, no errors.  Manual triggers are available through the
`history/guard/scan` endpoint.


## 13. Binance Vision independent validation

`GET /api/market-data/v2/vision/validate?symbol=BTCUSDT&interval=5m&day=YYYY-MM-DD`
downloads the official daily Vision ZIP, parses it in memory and compares local
OHLCV/quote fields field-by-field.  It does not write or repair data.  Live test on
2026-12-06 BTCUSDT 5m: 288 local vs 288 Vision rows, 288 compared, **0 mismatches**.


## 14. Scheduled Vision validation

`VisionGuard` validates the previous UTC day's Binance Vision archive for
BTC/ETH/SOL 5m every 6 hours.  Results persist in `vision_checks` and are shown in
the health center.  At the 2026-12-08 deployment the 2026-12-07 archive was not yet
published, so all three returned `insufficient` rather than being treated as
mismatches; the manual 2026-12-06 check passed 288/288 with 0 mismatches.


## 15. All-symbol history audit

`GET /api/market-data/v2/history/coverage/all?interval=5m` scans every configured
Binance futures symbol or an explicit comma-separated list.  It distinguishes
`partial` (has gaps) from `insufficient` (no local rows) and reports total missing
bars.  Live 2026-12-08: 46 series, 0 missing bars, 20 series with insufficient
local history.
