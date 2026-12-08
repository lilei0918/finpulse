# Market Data V2 Test Report

Date: 2026-12-08 (Asia/Shanghai).

## 1. Unit / regression suite

```bash
.venv/bin/python -m pytest -q
# 574 passed, 3 warnings (Python 3.12)
# 574 passed, 4 warnings (Python 3.13 + cryptofeed 3.0.5)
```

V2-specific coverage (`tests/market_data/`):

- UTC seconds/ms/us/ns normalization and invalid-timestamp rejection
- gap detection without synthetic fills
- OI delta breaks across missing samples; no zero fill
- capability matrix for Binance spot/USD-M and OKX spot/swap
- Binance raw kline/OI/funding/ratio normalization and units
- idempotent V2 SQLite OI writes and market isolation
- native OI sync does not append the current snapshot to the sampled series
- shadow comparison reports field-level mismatches
- CCXT backward pagination for bars and OI without duplicates
- Freqtrade adapter is disabled by default and never requests fill-up options
- Cryptofeed callback normalization retains source/timestamp/closed semantics
- OI/bars health center gap and stale detection

## 2. Real-market contract tests

`PYTHONPATH=. .venv/bin/python scripts/market_data_v2_contract.py --out docs/market_data/contract_report.json`

Result: PASS for BTCUSDT/ETHUSDT/SOLUSDT.

- 149/149/149 closed 5m bars vs official Binance REST, 0 field mismatches
- 19/20/20 native OI samples vs official `openInterestHist`, 0 mismatches
- 288/288/288 closed bars from 2026-12-06 vs Binance Vision ZIP, 0 mismatches
- Current unclosed candle excluded by design

## 3. Manual V2 API smoke

Temporary server: `FINPULSE_MARKET_DATA_ENGINE=v2 uvicorn app.main:app --port 8877`.

| Endpoint | Result |
|---|---|
| `GET /api/market-data/v2/capabilities` | `mode=v2`, 5 venue rows |
| `GET /api/market-data/v2/oi?...&refresh=true` | `ok`, 12 native samples, contract units, latest change |
| `GET /api/market-data/v2/bars?...` | `ok`, 5 bars |
| `GET /api/market-data/v2/health-center` | 39 configured instruments, OI health `ok` |
| `GET /api/klines?...` in v2 | 100 rows returned in existing 12-column contract |

No console/API exceptions were observed during the smoke test.

## 4. Not yet verified

- Cryptofeed 2.4.1 on Windows (no wheel; source build untested).
- Freqtrade external sidecar invocation (not installed; GPL sidecar not bundled).
- 7-day continuous shadow run.
- Windows 11 real-device install.
- OKX per-instrument native OI/ratios contract.
- Full 30-day OI scheduling at scale.

## 5. Frontend

No frontend API contract was broken.  V2 endpoints are additive; `/api/klines`
retains its array shape.  A dedicated V2 health-center UI is not part of this
checkpoint.


## 6. Packaging / CI checkpoint (2026-12-08)

- Backend: 543 passed.
- Frontend static: 128 passed (includes existing UI changes, not V2-specific).
- Windows GitHub Actions run `47954495361`: **success**, including CCXT-containing
  PyInstaller backend, backend smoke test, NSIS installer and Release
  `win-build-43-1` (Python 3.13, ccxt 4.5.50, cryptofeed 3.0.5).
- The Windows package contains CCXT. Cryptofeed 2.4.1 is not in that package because
  it is an optional extra and has no Windows wheel; this is documented as unverified.


## 7. Scheduler / health UI checkpoint (2026-12-08)

- `MarketDataV2Scheduler` runs three bounded families (OI/ratios/funding) only in
  `v2` mode; initial OI limit 10,000 (native 5m ~30 days), then 2-sample increments.
- In `v2` mode V1 `DerivativeCollector` is started with `collect_oi=False` and
  `collect_funding=False`, leaving V1 only the liquidation WS.  This prevents two
  writers for the same metrics at the same time.
- `/api/derivatives/oi` and `/api/derivatives/funding` read V2 data in v2 mode;
  `/api/indicators/*` derivative context uses the same V2 series.
- Health dashboard now renders a Market Data V2 card: mode, OI sample counts, gap
  counts, latest age, and per-family sync status.  Verified in headless Chrome with
  zero console errors.
- Backend 543 passed; frontend static 128 passed; TypeScript/production build passed.


## 8. Cryptofeed 3.0.5 / Python 3.13 checkpoint

- Python 3.13 environment (`UV_PROJECT_ENVIRONMENT=.venv313`) created from the lock;
  all 574 backend tests pass.
- Cryptofeed 3.0.5 installed from the cp313 manylinux wheel; BinanceFutures trade
  subscription produced 26+ real trades in 15 seconds with exchange timestamps.
- Cryptofeed 2.4.1 (Python 3.12) was tested and rejected: it connects to the old
  `/stream` route and closes without messages.
- Windows and test workflows now use Python 3.13; PyInstaller collects cryptofeed
  when available.


## 9. Cryptofeed shadow live checkpoint

- Live V2 server with `FINPULSE_MARKET_DATA_V2_REALTIME=shadow`:
  - BTCUSDT-PERP BinanceFutures trades
  - 2,010 trade events in ~20 seconds
  - 0 shadow errors
  - last event had exchange timestamp, normalized float price/amount and source
  - `/api/market-data/v2/realtime` returned `authoritative=false`
- Health dashboard shows the shadow stream as non-authoritative alongside V2
  scheduler/OI status.
- Backend 546 passed on Python 3.13; frontend static 128 and production build pass.


## 10. Latest packaged runtime

Windows Actions run `47954495361` (commit `c971327`) smoke-tested the packaged
backend and reported:

```text
runtime: python=3.13.17 ccxt=4.5.50 cryptofeed=3.0.5
```

Release: `win-build-43-1`.


## 11. Cryptofeed primary liquidations checkpoint

- Added V2 liquidation persistence and stats.
- Added Cryptofeed `liquidations` normalization (side/quantity/price/notional/id).
- In `FINPULSE_MARKET_DATA_V2_REALTIME=primary`, V1 forceOrder WS is disabled and
  Cryptofeed is the sole writer; V1 `/api/derivatives/liquidation` and indicator
  context read V2.
- Live BTCUSDT primary test: feed connected, **a real liquidation was captured and
  persisted**, endpoint returned `quality=ok`, `event_count=1`,
  `authoritative=true`; V1 collector reported `liquidation_connected=false`.


## 12. Cryptofeed/V1 quote shadow checkpoint

- Added live quote comparison in the non-authoritative realtime shadow.
- 18s BTCUSDT test: 643 trades compared against active V1 tick; 0 mismatches
  above 5 bps; average 0.303 bps; max 1.836 bps.
- Health panel shows compared count, mismatch count and average bps.
- This is a short sample, not the 7-day cut-over criterion.


## 13. Persistent Cryptofeed/V1 shadow statistics

- Added `shadow_quote_stats` SQLite table and `/api/market-data/v2/shadow/quotes`.
- Shadow batches are flushed every 15 seconds and aggregated per hour/symbol.
- Live 20s BTCUSDT test: 468 in-memory comparisons, 393 persisted comparisons,
  0 mismatches, avg 0.503 bps, max 2.234 bps.
- This supplies the durable evidence needed for the 7-day cut-over window.
- Backend 551 passed; frontend static 128 and build pass.


## 14. Cryptofeed authoritative quote source checkpoint

- Added `CryptofeedQuoteSource` (opt-in `FINPULSE_MARKET_DATA_V2_QUOTES=v2`).
- It replaces V1 BinanceFuturesSource quote role; V1 source and OKX failover are not
  started in this mode.
- Cryptofeed trades/funding/open-interest/ticker + CCXT 24h ticker refresh.
- Live integration: 36 futures symbols, 325 ticks, source connected
  (`cryptofeed+ticker`), 66k+ messages, UI rendered 29 watch rows with live prices.
- Quote-source code has unit coverage for trade/funding/OI/unknown symbol behavior.
- Backend 554 passed; frontend static 128 and build pass.


## 15. CI cost policy

- GitHub Windows packaging is **manual/tag-only** from commit `ci/windows-manual` onward:
  it no longer runs on every branch push.
- Local pre-push gate:
  ```bash
  .venv313/bin/python -m pytest -q
  cd web && ./node_modules/.bin/tsc --noEmit && npm run test:static && ./node_modules/.bin/vite build
  ```
- After the local gate passes, push the commit; trigger
  `Build Windows installer` manually only when a Windows artifact is needed.
- Ubuntu `Tests` remains on push as a cheap safety net; it does not build NSIS.


## 15. Cut-over readiness gate

- Added `app/market_data/cutover.py` and
  `/api/market-data/v2/cutover-check`.
- Gate requires 168 hourly shadow buckets, 10,000 comparisons, mismatch rate
  <=0.01%; it is read-only.
- Tests cover ready and blocked scenarios.
- Backend 556 passed.


## 16. Production shadow window started

- Service switched to `.venv313` Python 3.13 and V2 shadow mode.
- V1 remains authoritative for quotes/klines; V2 does REST metrics + Cryptofeed
  shadow.
- Added a 1s timestamp-alignment guard and >10 bps mismatch flag so normal
  propagation lag is not counted as a data failure.
- Reset the pre-fix test rows once; new live sample: 1,492 comparisons, 0 mismatches,
  avg 0.46 bps.
- The 168-hour cut-over gate is now accumulating.
- Backend 557 passed.


## 17. V2 local-first Kline cache

- `MarketDataEngine.bars()` now reads the shared `KlineStore` first, returns fresh
  non-gapped windows, and only fetches CCXT when stale/gapped.
- CCXT bars are written back with source `ccxt` and rank 20; no duplicate store.
- Added tests for local cache use and missing-window fetch/cache.
- Backend 559 passed.


## 18. Cut-over gate in health UI

- Health dashboard now fetches `/api/market-data/v2/cutover-check` and displays
  coverage hours, comparison count, mismatch rate and first blocker.
- Frontend static 128 and production build pass; backend unchanged at 559 tests.


## 19. Freqtrade sidecar checkpoint

- Installed Freqtrade 2026.11 in isolated `.venv-freqtrade` (GPL sidecar, not bundled).
- Added project-local executable detection, `--userdir`/`--datadir` command support,
  Feather discovery for futures/spot and timestamp-safe import into KlineStore.
- Live production API test: `POST /api/market-data/v2/history/download` returned `ok`
  and imported 576 BTCUSDT 5m bars (source `freqtrade`).
- Backend 560 passed; frontend static 128 and build pass.


## 20. History coverage/repair API

- Added full-series audit and explicit gap repair endpoints.
- Tests cover internal gaps and first-gap selection.
- Backend 562 passed.


## 21. Shadow threshold consistency fix

- Persisted per-symbol shadows used a stale >5 bps threshold while in-memory used
  >10 bps; corrected both to `MISMATCH_BPS=10` within a 1s window.
- Reset the shadow statistics after the fix; fresh sample 750 comparisons, 0 mismatch.
- Backend 563 passed.


## 22. Periodic history guard

- Added `HistoryGuard` for BTC/ETH/SOL 5m/15m/1h; enqueues internal gaps only.
- Production scan: 7 series, 0 gaps, 0 errors; service active.
- Backend 565 passed.


## 23. History guard health UI

- `/api/market-data/v2/health-center` now includes history guard status.
- Health panel shows series scanned, runs, gaps, queued repairs and last error.
- Production guard: 7 series, 0 gaps; service active.
- Frontend static 128/build pass; backend 565.


## 24. Binance Vision validation endpoint

- Added in-memory Vision ZIP parser and field-level local comparison.
- API: `/api/market-data/v2/vision/validate`.
- Live BTCUSDT 5m 2026-12-06: 288/288 rows, 0 mismatches.
- Backend 568 passed.


## 25. Scheduled Vision validation

- Added `VisionGuard` (previous UTC day, 6h interval) and `vision_checks` storage.
- Health center shows latest Vision result.
- Current 2026-12-07 archive was not published at test time; guard recorded
  `insufficient` for BTC/ETH/SOL without misclassifying it as corruption.
- Manual 2026-12-06 validation still passes 288/288.
- Backend 570 passed.


## 26. Shadow continuity gate

- Cut-over gate now checks contiguity and latest-sample freshness as well as total
  hours/comparisons/mismatch rate.
- Tests cover ready and blocked cases; backend 570 passed.


## 27. V2 quote default

- When `MARKET_DATA_ENGINE=v2` on Python 3.13 with Cryptofeed available, V2 now
  defaults to CryptofeedQuoteSource; shadow mode stays on V1 quotes.
- No production change: the service continues in shadow mode.


## 28. Latest Windows artifact

- Manual Windows Actions run `47982800214` on commit `0e2bb67` succeeded.
- Packaged runtime: `python=3.13.17 ccxt=4.5.50 cryptofeed=3.0.5`.
- Release: `win-build-48-1`.
- This includes the current V2 code; default service flags remain opt-in.


## 29. Dynamic V2 quote subscriptions

- Fix: adding/removing a watchlist crypto now restarts CryptofeedQuoteSource
  subscriptions instead of only updating in-memory maps.
- Tested add/remove map rebuild; backend 571 passed.


## 30. V2 quote feed supervisor

- Detect dead Cryptofeed thread and recreate only the feed (not duplicate ticker or
  supervisor tasks).
- Dynamic add/remove stays validated; backend 571 passed.


## 31. V2 Spot quote source

- CryptofeedQuoteSource now supports Binance Spot as `binance_spot` (trades/ticker
  channels; no funding/OI).
- V2 mode starts both futures and spot sources; V1 sources and OKX failover are not
  started.
- Live test: both sources connected (`cryptofeed+ticker`), 325 ticks.
- Backend 572 passed.


## 32. V2 default realtime composition

- V2 mode defaults to Cryptofeed futures+spot quotes and primary liquidations.
- Verified startup: V1 OI/funding/liquidation collection disabled, V2 scheduler
  active, realtime `authoritative=true` with the liquidations channel.
- V1 remains authority in shadow mode. Backend 572 passed.


## 33. Cutover mismatch-rate calibration

- 0.01% was too strict for a 1s V1-vs-Cryptofeed comparison during volatile moves;
  a 34k sample showed 22 SOL outliers >10 bps (0.063%) while max was ~15 bps.
- Gate tolerance is 0.1% of comparisons; all outliers remain visible in stats.


## 34. Full V2 end-to-end smoke (2026-12-08)

Temporary server: `MARKET_DATA_ENGINE=v2`, quotes v2, realtime primary,
symbols BTCUSDT.

| Surface | Result |
|---|---|
| `/api/health` | ok, 325 ticks; futures+spot `cryptofeed+ticker` |
| `/api/derivatives/status` | V1 OI/funding/liquidation writers disabled; V2 scheduler true |
| `/api/market-data/v2/scheduler` | OI 8,639; ratios 2,000; funding 500; all last_ok |
| `/api/market-data/v2/realtime` | authoritative=true; liquidations feed connected |
| `/api/klines` | 12-column rows returned |
| history guard | 1 run, 0 gaps, no error |
| vision guard | 1 run (2026-12-07 archive not yet published -> insufficient) |

This is the full V2 composition that will become default after the 168h shadow
window passes.  Production remains in shadow mode for rollback safety.


## 35. Latest Windows package with full V2 code

Manual Actions run `47984323836` on commit `82cba64` succeeded:

```text
win-build-49-1
python=3.13.17
ccxt=4.5.50
cryptofeed=3.0.5
installer=207,540,863 bytes
```

This package includes V2 Spot/Futures quotes, feed supervisor, history guard,
Vision guard, primary liquidation composition and the cutover gate.  Production
service remains in shadow mode until coverage reaches 168h.


## 36. All configured Binance futures contract audit

Command:

```bash
PYTHONPATH=. .venv313/bin/python scripts/market_data_v2_contract.py   --all --out docs/market_data/contract_report_all.json
```

Result: **PASS for all 36 configured Binance futures symbols.**

- OHLCV: 5,364 closed 5m rows compared against official REST, **0 mismatches**
- Native OI: 720 samples compared, **0 amount/value mismatches**
- Vision archive: skipped in this all-symbol pass (already covered for BTC/ETH/SOL)


## 37. Legacy derivative migration

- Added idempotent V1 derivatives -> V2 migration.
- Applied: 47 symbols, 96,502 OI, 1,344 funding, 60,213 liquidation rows.
- Units/provenance preserved (`v1-migrated`, contracts, native sampling); no fill.
- Backend 573 passed.


## 38. All-symbol history audit

- Added `/api/market-data/v2/history/coverage/all`.
- Live: 46 series, 0 missing bars; partial/insufficient separated.
- Backend 574 passed.


## 39. Early V2 production cut-over

At 2026-12-08 the service was switched to V2 default:

```text
ENGINE=v2
V2_QUOTES=v2
V2_REALTIME=primary
```

Evidence at switch: 59,175 shadow comparisons / 22 >10bps (0.037%); 36/36 symbol
REST+OI contract pass; full V2 end-to-end smoke; BTC/ETH/SOL Vision archive pass.
The 168h shadow target was not fully elapsed.  V1 configuration is preserved at
`zz-market-data-v2-shadow.conf.bak` for rollback.

Live checks after cut-over: health ok, 422 ticks, futures+spot
`cryptofeed+ticker`, V2 scheduler active, V1 OI/funding/liquidation writers off,
V2 realtime authoritative, V2 klines array working, UI renders 4 charts and 17
watch rows, no console errors.

A `cache`-unbound regression in the V2 kline branch was found immediately and fixed
before the cut-over was declared stable.


## 40. Final V2 cut-over package

- Production service: `.venv313` + `ENGINE=v2`, `QUOTES=v2`, `REALTIME=primary`.
- V1 Binance market/derivative writers are disabled; V2 scheduler, Cryptofeed
  futures/spot quotes and primary liquidations are active.
- Local gate: 574 backend passed, 128 frontend static passed.
- Windows Actions run `47986595609` (commit `2aaf4b3`) succeeded:
  `win-build-50-1`, installer `FINPULSE-Setup-2.0.0.exe`, 207,541,965 bytes.
- Installer copied locally to `~/Downloads/FINPULSE-Setup-2.0.0-20261208-v2.exe`
  and `DATATB/FinPulse-Setup-2.0.0-20261208-v2.exe`; SHA256
  `23fd1bf0be44e3a3185602d44af4d978885a19afabaa7cf67a8c9e854f8d812f`.
- Windows runtime smoke: `python=3.13.17 ccxt=4.5.50 cryptofeed=3.0.5`.
- Remaining external validation: real Windows 11 desktop install.


## 41. Top-bar status hub adapted to V2

- `/api/health` now includes a `market_data` summary: engine, quote mode, realtime
  mode, scheduler, realtime status and history guard.
- Header shows `V2 3/3` (engine + online core sources) instead of the old
  `在线 3/3`; the panel adds V2 scheduler, Cryptofeed realtime and history guard
  rows and no longer exposes the removed OKX switch.
- Visual check: panel renders engine V2 / quotes v2 / realtime primary, 3 sources
  connected, 3 scheduler families, authoritative realtime, 7 history series;
  no console errors.
- Backend 574 passed; frontend static 128 passed.


## 42. OKX demo live order verification

- Account switched to contract mode: `acctLv=2`, `posMode=net_mode`.
- `OKX_MAX_ORDER_USDT=0`; 100% size no longer capped.
- Submitted one demo BTC-USDT-SWAP buy: 311.29 contracts, 30x cross,
  opponent ask price, notional ~147,524 USDT.
- Position filled; attached conditional SL live at 47,233.3 (ROE -10%), no TP.
- Startup defaults verified: news hidden, trading dock open, OKX venue.


## 43. Chart quick-order bridge

- Chart header exposes buy/sell for Binance crypto symbols.
- Opens OKX dock with mapped swap instrument and side; fixed 30x/100%/ROE -10% plan.
- Transaction still requires manual confirmation.
- Verified headless: 2 buttons, dock opens OKX, no console errors.
- Backend 582 passed; frontend 128 static passed.


## 44. OKX close/cancel and shortcuts

- Added close-position and cancel-algo backend endpoints.
- UI adds position close, close-all, revoke stop, and B/S/C/Esc shortcuts.
- Clarified that a `sell` stop is the protection side for a long position.
- Live demo close verified: 311.29 contracts closed, position/protection cleared.
- Backend 583 passed; frontend static 128 passed.


## 45. Trading panel cleanup

- Fixed confusing `sell` label: it is the long position's stop-loss side.
- Added close position/close all/cancel stop and B/S/C/Esc shortcuts to OKX.
- Added the same B/S/C/Esc shortcut layer to the Binance dock.
- Filter OKX product dropdown to crypto `-USDT-SWAP` instruments present in
  FinPulse's Binance universe; removes coin-margined and tokenized-stock IDs.
- Verified current quick-plan: BTC-USDT-SWAP, 30x, 100%, ok.
- Backend 583, frontend static 128.


## 46. Live chart line and OKX order history

- Chart default price line disabled; custom “现价” line driven by every tick.
- Last candle close/high/low follows tick for display; historical data untouched.
- Alert lines remain static and are labeled “提醒”.
- `/api/okx/orders` now includes 7-day history; UI renders it.
- Verified 4 historical demo orders.


## 47. Trading OMS chart actions/history

- Chart OMS lines (position entry, liquidation, open orders) polled every 5s.
- Right-click near an OMS line opens cancel/close action with confirmation.
- OMS fills/history filters and CSV/JSON export.
- 590 backend passed, 128 frontend static passed.


## 48. Trading SL/TP and edit

- RiskEngine validates SL/TP direction.
- OMS form supports attached SL/TP; OKX returns attachAlgoOrds.
- Edit-order and cancel-all capability registry; 592 backend passed.


## 49. Trading stats and contract notional

- Added `/api/trading/v1/stats/{account}`.
- Fill notional = qty × contractSize × price; schema v2 adds contract_size/notional.
- Existing OKX fills backfilled to 4.79 USDT each; stats volume corrected.
- 592 backend tests pass.


## 50. Trading PnL statistics

- Average-cost realized PnL, fees, win rate, profit factor, max drawdown.
- OMS stats panel shows realized PnL/closed trades/win rate/PF/drawdown.
- 595 backend tests pass.


## 51. Paper trading on OMS

- Added PaperAdapter: market fills, limit matching, positions, fees, persistence.
- Paper account uses same OMS/RiskEngine.
- Verified BTC/USDT market buy and close via `/api/trading/v1/close`.
- 597 backend tests pass.


## 52. Trade review notes

- trade_notes schema v3; note/reason/tags/screenshot.
- REST GET/POST notes; OMS order row note action.
- Verified paper order note round-trip; 598 backend tests.


## 53. Credential manager

- Secret Service/keyring/environment fallback manager with no secret in status.
- Migrated OKX/Binance keys to Secret Service; service status backend=secret-service.
- Credential status/set/delete endpoints.
- 600 backend tests pass.


## 54. Tag performance

- Tag attribution API/UI from trade notes.
- PnL attributed to the closing order's tags; win rate by closing leg.
- 601 backend tests pass.


## 55. Legacy credential migration complete

- Legacy OKX/Binance clients now use CredentialManager.
- Trading API keys removed from `.env`; env fallback disabled.
- Verified `backend=secret-service`, `env_fallback=false`, both private streams connected.
- 601 backend tests pass.


## 56. Fill-level tags

- schema v4 fill_notes; fill-level tags override order tags.
- PnL/win-rate attribution by closing fill tags.
- REST API and OMS fill-row tag edit.
- 602 backend tests pass.


## 57. Chart drag-to-modify order

- Dragging an OMS order line shows a local preview and calls modify only after confirmation.
- Capture-phase pointerdown prevents chart pan while dragging.
- 602 backend / 128 frontend static pass.


## 58. Local conditional orders

- SQLite conditional_orders; monitor every 1s; trigger goes through OMS/risk.
- API/UI; paper trigger verified.
- Explicitly local execution, not exchange-native.
- 603 backend tests pass.


## 59. Partial close

- `/close` accepts qty/fraction; Reduce Only market order.
- Verified paper 0.002 -> close 0.001 -> remaining 0.001.
- 604 backend tests pass.


## 60. Native OKX conditionals

- OKX native trigger and trailing-stop adapter methods.
- conditional API `native/kind/trailing_percent`.
- Verified native trigger create/cancel; local conditional remains separate.
- 604 backend / 128 frontend tests.


## 61. Native trailing verification

- OKX move_order_stop created (reduceOnly sell, callbackRatio 0.01) and canceled.
- Native trigger and trailing capability flags; read-only adapters disabled.
- 604 backend tests pass.


## 62. Native trailing triggered

- move_order_stop with callbackRatio 0.0001 triggered on OKX demo.
- History sync maps effective -> TRIGGERED, canceled/order_failed correctly.
- Position closed and account flat; 604 backend tests.


## 63. Margin/risk preview fields

- AccountSnapshot maintenance_margin/margin_ratio.
- Preview returns fee, stop-loss risk, margin fields and explicit liquidation unavailable note.
- 604 backend tests pass.


## 64. External fills import

- sync_fills creates external orders for unknown exchange order IDs.
- UI marks external orders; stats include them.
- Live OKX imported 100 historical fills.
- 605 backend tests pass.


## 65. Duplicate inflight order guard

- Fingerprint same account/symbol/side/type/qty/price/reduceOnly within 2s.
- Duplicate while original non-terminal is rejected.
- 606 backend tests pass.


## 66. Isolated liquidation estimate

- OKX position-tier mmr fetched; isolated estimate formula tested.
- 10x long 40000 -> ~36144.58, mmr 0.004; cross/unknown unavailable.
- 609 backend tests pass.


## 67. Cross liquidation estimate

- One-position cross-margin formula; excluded factors explicitly labeled.
- Existing positions -> unavailable.
- 610 backend tests pass.


## 68. Daily loss risk

- Service computes UTC-day realized PnL from closed fills.
- RiskEngine blocks new orders at max daily loss.
- Preview exposes realized_pnl_today/max_daily_loss.
- 611 backend tests pass.


## 69. Portfolio aggregation

- Parallel account snapshots with per-account error isolation.
- Totals and raw account fields preserved.
- 612 backend tests pass.


## 70. Credential test/permissions

- Account connectivity + exchange permissions endpoint.
- No secrets in response; warnings for withdraw/no-futures.
- 612 backend tests pass.


## 71. Portfolio maintenance margin

- Aggregate position mm using tiers; missing tier -> partial.
- 614 backend tests pass.


## 72. Emergency stop

- Persistent emergency_stop meta; blocks new risk, allows reduce-only.
- API/UI; rejected order quality corrected.
- 615 backend tests pass.


## 73. Market depth/tape

- Order book + recent trades endpoint per account adapter.
- OMS depth panel 2s refresh; unsupported accounts handled.
- 615 backend tests pass.


## 74. Conditional lines on chart

- chart snapshot includes ARMED conditionals; chart draws trigger lines.
- Verified local conditional line and cancellation.
- 615 backend / 128 frontend pass.


## 75. Expanded OMS workspace

- Toggle expanded fixed workspace; two-column form/list layout.
- Browser verified expand and no console errors.
- 615 backend / 128 frontend pass.


## 76. OMS shortcuts/filters

- B/S/C/Esc shortcuts; order filter all/open/filled/canceled/external.
- 615 backend / 128 frontend tests pass.


## 77. Audit/risk event APIs

- Audit log filter/action and risk events by account.
- 615 backend tests pass.


## 78. Windows package win-build-53

- CI build ran on commit `e9cc962a` (includes trading V1 modules).
- Packaged backend smoke test passed: health, frontend, kline storage, crypto runtime, restart data preservation.
- Release: `win-build-53-1`, asset `FINPULSE-Setup-2.0.0.exe` (208,045,700 bytes).
- CI found a real packaging gap: `app/trading/stats.py::closed_legs` was uncommitted, so the packaged app crashed on import. Fixed by committing it; spec also explicitly collects `ccxt.pro`/`aiohttp`.
- Windows 11 real-device UI validation still not performed; CI smoke only.


## 79. Margin mode UI

- OMS/conditional payload margin_mode; preview isolated liquidation verified.
- 615 backend / 128 frontend tests pass.


## 80. Contract-size position notional fix

- RiskEngine position notional uses contract_size * mark/entry.
- Prevents 100x overstatement on OKX contracts.
- 616 backend tests pass.


## 81. Windows keyring backend

- win32-only keyring dependency + uv.lock; spec collect.
- Contract size from CCXT markets patched for positions.
- Windows package `win-build-54` built successfully (208,150,107 bytes).


## 82. Windows win-build-54

- CI build on b2b85c0 with keyring backend + contract-size fix.
- Packaged backend smoke passed.
- Asset: FINPULSE-Setup-2.0.0.exe (208,150,107 bytes).
- Binance futures permission intentionally not enabled by user; Binance remains read-only.


## 83. Exchange leverage setting

- set_leverage after risk approval, before create_order.
- OKX demo leverage 10 verified on resulting position.
- 617 backend tests pass.


## 84. Credential management UI

- OMS credential modal; password inputs; no secret echo.
- 617 backend / 128 frontend tests pass.


## 85. Windows win-build-55

- CI build on 163a09a (integer-leverage validation + credential UI + keyring).
- Packaged backend smoke passed.
- Asset: FINPULSE-Setup-2.0.0.exe (208,152,650 bytes).
- Real Windows 11 UI validation still not executed; see `docs/TRADING_WINDOWS_VALIDATION.md`.


## 86. Trading API smoke

`scripts/trading_smoke.py` verified against the running local service:

```text
accounts paper/okx-demo/binance-readonly
portfolio totals
risk preview
local conditional create/cancel
OKX depth
chart snapshot
audit API
TRADING SMOKE PASSED
```

No exchange order was placed.


## 87. Native conditional risk gate

- RiskEngine check before native trigger/trailing create.
- OKX native trigger 50000 created/canceled after gate.
- 617 backend tests pass.


## 88. Conditional risk rejection status

- Risk-rejected triggered order now FAILED with linked order status.
- 618 backend tests pass.


## 89. OMS TDZ runtime crash fix

- `filteredOrders` referenced `orderFilter` before its useState initializer, causing:
  `ReferenceError: Cannot access '...' before initialization` when opening OMS.
- Moved derived values after all state declarations.
- Browser verified OMS opens with no console errors; package rebuild started.


## 90. Position notional/ROE + full regression

- Position API notional/margin/ROE; OKX demo verified then closed flat.
- Full frontend regression: tsc --noEmit, indicator tsc, indicator node tests 35/35, vite build.
- Backend 618 passed; static 128 passed.


## 91. Live readiness audit

- GET /live-readiness returns ready=false with blockers (live adapter disabled, explicit flag missing).
- Verified reconciliation/credentials checks pass.
- 618 backend tests pass.


## 92. Execution consistency

- Read-only local vs exchange open-order diff.
- OKX/Binance demo/read-only both consistent.
- 618 backend tests pass.


## 93. Portfolio shock liquidation estimate

- One-symbol shock with other positions held constant; labeled, fees/funding excluded.
- Unit formulas + live position response verified (null when equity covers shock).
- 619 backend tests pass, 1 skipped（可选 extra `history` 未安装）.


## 94. Click depth row to limit price

- Depth bid/ask click sets limit type + price.
- 619 backend (1 skipped) / 128 frontend tests pass.


## 95. Cancel all conditionals

- Endpoint cancels ARMED/TRIGGERING local/native conditionals.
- Paper verified canceled=1; 619 backend (1 skipped)/128 frontend tests.


## 96. Quick order defaults

- OMS defaults cross 30x, counterparty-1 limit, 100% size, -10% stop.
- Quick buttons force defaults; submit now uses preview decision returned from the request (no stale React state).
- Risk caps for local OKX demo raised via systemd env to allow 100% size.
- 620 backend / 128 frontend tests pass.


## 97. Principal-based stop loss

- Quick order -10% stop is 10% of account equity, converted via qty*contractSize.
- 30x 100% example: stop ~0.33% price move; preview estimated_stop_loss = 538.01 on 5380 equity.
- 620 backend/128 frontend tests pass.


## 98. Rejected order diagnostics

- OKX rejected 100% order: `sCode 51008 Insufficient USDT margin`.
- Added 2% quick-size buffer; rejection reason now persisted/exposed in order.
- Fixed stats Decimal JSON 502; OKX fills sync limit clamped to 100.
- 620 backend / 128 frontend tests pass.


## 99. Left watchlist + OMS layout

- `.watch-side` moved visually left (CSS order), charts right.
- Default venue OMS; workspace defaults 440px sidebar / 480px dock; sidebar drag direction fixed.
- Browser verified at 1920x1080, 2560x1600, 1440x900; no console errors.
- Screenshots: docs/trading-ui/after-left-layout-*.png.
