# Market Data V2 Rollback Guide

## Current default

`FINPULSE_MARKET_DATA_ENGINE` is unset -> **v1**.  The desktop service continues to
use the legacy path.  V2 is only active when an operator explicitly sets it.

## Shadow service rollback

The current V2 service is configured by:

```text
~/.config/systemd/user/finpulse-backend.service.d/zz-market-data-v2-live.conf
```

The previous shadow configuration is preserved as
`zz-market-data-v2-shadow.conf.bak`.

To immediately restore the V1-authoritative Python 3.13 shadow service:

```bash
D=~/.config/systemd/user/finpulse-backend.service.d
rm "$D/zz-market-data-v2-live.conf"
mv "$D/zz-market-data-v2-shadow.conf.bak" "$D/zz-market-data-v2-shadow.conf"
systemctl --user daemon-reload
systemctl --user restart finpulse-backend.service
```

To restore the original V1-only Python 3.12 service, remove both V2 drop-ins. V1
databases were not rewritten by the early cut-over; V2 lives in its own DB.

## Immediate rollback (V2 -> V1)

1. Remove/override the environment flag:

   ```bash
   unset FINPULSE_MARKET_DATA_ENGINE
   # or set FINPULSE_MARKET_DATA_ENGINE=v1
   ```

2. Restart the backend:

   ```bash
   systemctl --user restart finpulse-backend.service
   ```

3. Verify:

   ```bash
   curl -s http://127.0.0.1:8765/healthz
   curl -s 'http://127.0.0.1:8765/api/klines?symbol=BTCUSDT&interval=5m&limit=100'
   curl -s 'http://127.0.0.1:8765/api/kline-health?symbol=BTCUSDT&interval=5m'
   ```

The V2 database (`market_data_v2.db`) is additive and can remain in place; V1 never
reads it.  No V1 rows were rewritten by this checkpoint.

## Restore from backup

Consistent SQLite backups are under:

```text
/home/lilei/.local/share/finpulse/backups/marketdata-v1-20261208-073719/
  kline.db
  derivatives.db
  sources.yaml
```

Restore only while the backend is stopped:

```bash
systemctl --user stop finpulse-backend.service
cp backups/marketdata-v1-20261208-073719/kline.db \
   /home/lilei/.local/share/finpulse/kline.db
cp backups/marketdata-v1-20261208-073719/derivatives.db \
   /home/lilei/.local/share/finpulse/derivatives.db
systemctl --user start finpulse-backend.service
```

Do not restore a running WAL database by copying only the main file; stop writers
first and verify integrity:

```bash
sqlite3 /home/lilei/.local/share/finpulse/kline.db 'PRAGMA integrity_check;'
sqlite3 /home/lilei/.local/share/finpulse/derivatives.db 'PRAGMA integrity_check;'
```

## Data ownership rules

- Never run V1 `DerivativeCollector` and V2 OI scheduler as writers to the same
  logical series without an explicit migration.
- V2 tables are keyed by exchange/market/symbol/interval; V1 tables are keyed by
  symbol only.  Do not copy rows between them without mapping units and provenance.
- Keep the backup until the V2 cut-over has passed the agreed shadow window.

## Freqtrade sidecar

Freqtrade is external to the app and can be disabled independently:

```bash
systemctl --user edit finpulse-backend.service
# remove FINPULSE_FREQTRADE_ENABLED / BIN / DATADIR or set ENABLED=0
```

The sidecar venv (`.venv-freqtrade`) and downloaded Feather data are not part of the
app artifact.

## Cut-over gate

Before removing V1 WS, require:

```bash
curl -s http://127.0.0.1:8765/api/market-data/v2/cutover-check?hours=168
```

The endpoint must return `"ready": true` with 168 hourly buckets, at least 10,000
comparisons and <=0.1% mismatch rate.  It is advisory only; changing the default
engine remains an explicit environment/unit change.

## Package rollback

If a Windows package must be rolled back, use the previous Release installer and keep
the user data directory.  This checkpoint did not change the Electron/PyInstaller
packaging contract; a package built from this commit still carries V1 as default.
