# FinPulse System Audit — 2026-12-09

Scope: production-readiness review of the running NixOS instance, with focus on
trading/OMS, account lifecycle, persistence and frontend state truthfulness.
No real-money order was submitted.

Environment:

```text
NixOS, Python 3.13 (.venv313), FastAPI/Uvicorn, SQLite WAL
trading.db schema: 7 (verified on a copy before service restart)
backend: finpulse-backend.service, trading V1 enabled
accounts: paper, okx-demo (demo), binance-readonly
credentials: secret-service, env fallback disabled
```

## Confirmed fixes present in this worktree

- OMS terminal states after cancel/fill races.
- Partial-fill quantity persistence across repeated PARTIALLY_FILLED events.
- Stable client order id sent to the exchange; reconciliation can recover by it.
- Paper reduce-only re-checked at fill time; cannot reverse-open.
- Private WebSocket watchers fail together (TaskGroup); no orphan watcher.
- Incremental private position updates no longer delete other symbols.
- Trading HTTP/WS origin checks.
- Candle closure/archive coverage fixes (committed earlier).
- Account lifecycle: credential states, recovery manager, read-only capabilities.
- Settings/credentials can be repaired without process restart.

## Additional fixes made during this audit

### P1 — account could be marked READY before private data / permissions

- `PrivateOrderStream.start()` previously only created asyncio tasks.
- Added `wait_ready()`; account initialization waits for a real private payload.
- Position snapshots are the reliable keepalive (an empty order book may not
  emit an order event); order/position channel flags remain exposed.
- `TradingStatus` now degrades an account to `DEGRADED` and disables trading if
  its private stream is no longer connected.
- `_require_trading()` blocks new orders/modify/leverage unless the account is
  writable; reduce-only closes remain possible.
- Permission lookup failure is no longer treated as success. Demo accounts with
  unknown permissions become DEGRADED and non-tradeable.
- Read-only accounts use REST-only readiness; they do not enter a permanent
  reconnect loop just because a private stream is unavailable.
- Read-only detection was evaluated before permission parsing and incorrectly
  made OKX demo read-only; moved after `fetch_permissions()`.

Evidence from running service after restart:

```text
paper             READY   trading=true
okx-demo          READY   trading=true  private stream=connected
binance-readonly  READY   trading=false (rest-only, read_only)
```

### P1 — hedge-mode positions could not coexist

- `positions` PK changed to `(account_id, symbol, position_side)` in schema v7.
- Migration tested against a copy of the real trading DB: schema 7, previous
  rows preserved with `position_side='both'`.
- `PositionState.position_side` read from CCXT `positionSide/posSide`.
- Close API accepts/dispatches `position_side`; frontend row keys no longer
  collide for long/short of the same symbol.

### P1 — frontend converted failed queries to empty books

- `useTradingData.loadCore()` previously caught orders/fills/conditionals
  failures individually and replaced them with `[]`.
- Now a failed core request preserves the previous frame and raises the explicit
  data-error banner; an empty list no longer masks a failed query.

### P2 — depth endpoint raised 500 while account was CONNECTING/SYNCING

- `market_depth()` now returns a structured `unavailable` result instead of an
  unhandled `TradingServiceError`/HTTP 500.

### P2 — OKX fills sync used limit > accepted range

- `sync_fills()` clamps the exchange request to 100. `/stats` no longer emits
  repeated OKX `Parameter limit error`, and its Decimal serialization was fixed.

## Remaining risks / not yet verified

1. **UI layout ambiguity**: the new dedicated OMS workspace occupies the main
   area and does not include the left self-select list inside that workspace.
   Standard mode remains left watchlist / right charts. If the requirement is
   literally "left watchlist + trading panel also inside OMS", it still needs a
   watchlist column wired into `TradingWorkspace`.
2. **Windows 11** real-device validation not run (CI package smoke only).
3. **Binance futures** intentionally not enabled; Binance remains read-only.
4. **Live trading authorization** remains disabled by design; live readiness
   endpoint reports `ready=false`.
5. **Private order channel idle**: OKX may not emit an initial order event when
   there are no orders; readiness therefore uses position snapshots. Channel
   flags (`orders_connected`, `positions_connected`) are exposed for monitoring.
6. **Binance runtime ban**: during this audit the environment logged a Binance
   IP/rate-limit ban (remaining ~3h). This is an external limit/rate issue; it
   prevents meaningful Binance data validation until expiry.
7. Full long-running soak/performance baseline was not re-run; earlier
   performance reports remain the reference.

## Verification performed

```text
pytest                             654 passed
frontend static                    137 passed
frontend trading tests             23 passed
tsc --noEmit                       pass
vite build                         pass
trading_smoke.py                   PASSED
schema migration copy test         schema 7, counts preserved
```

No live/real-money order was placed.

## Follow-up UX/risk changes (same day)

- Limit-order default price mode changed to **买一价 (best bid)**, not
  counterparty/ask. Counterparty, mark and manual modes remain available.
- Order ticket TP/SL section is expanded by default.
- Default stop is **ROI -10% measured against account principal/equity**, not
  price percentage and not position margin. Default take-profit is empty.
- ROI conversion uses `principal * pct / (contracts * contractSize)` to derive
  price distance.
- Daily loss risk now defaults to **20% of current equity**, in addition to the
  absolute `TRADING_MAX_DAILY_LOSS` override. It uses max(realized-day-loss,
  day-start-equity minus current-equity) so unrealized drawdown counts.
- TP/SL are submitted with the order as exchange-attached protective orders
  (OKX `stopLoss`/`takeProfit` params); they are therefore not dependent on the
  FinPulse frontend staying open. Paper adapter does not emulate exchange-side
  persistence; this limitation remains.
- Running service after restart: paper READY, okx-demo READY trading=true,
  binance-readonly READY trading=false rest-only; risk preview reports
  `max_daily_loss_pct=0.20`.

## Follow-up layout change

OMS workspace now renders `[order ticket] [watch board] [single chart]`; connection,
risk, funds, orderbook and positions/orders moved to a bottom strip (default 200px),
so the order ticket is fully visible. Screenshot:
`docs/trading-screenshots/oms-watchboard-1920.png`.

## Follow-up price/layout correction

- OMS grid is now: left order ticket; right-top positions/orders; right-bottom
  watch board + single chart; bottom connection/risk/funds/orderbook.
- Limit price comes from OKX public `books5` WebSocket (best bid) with source
  badge and stale-quote submission block; top quote and ticket share one hook.
- Watch board uses FP favorites/all lists and switches both ticket symbol and
  active chart on click.
