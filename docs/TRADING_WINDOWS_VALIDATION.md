# Windows 11 trading validation checklist

Status: **not executed on a real Windows 11 device**. CI only verifies the packaged
backend smoke test. Do not claim Windows UI success until this checklist is run.

## Install

- [ ] Install `FINPULSE-Setup-2.0.0.exe` from the latest pre-release.
- [ ] Launch FinPulse; confirm the app window opens and `/healthz` is OK.
- [ ] Confirm user data survives a close/reopen (SQLite/klines/settings).

## Trading service

- [ ] Start with `FINPULSE_TRADING_V1_ENABLED=1` if testing trading.
- [ ] Open the trading dock and expand the OMS workspace.
- [ ] Confirm account `paper` starts and paper orders fill.
- [ ] Confirm OKX demo account appears only if credentials are stored.
- [ ] Confirm Binance remains read-only and cannot place futures orders.

## Credentials

- [ ] Open OMS -> 凭证管理.
- [ ] Save OKX demo credentials.
- [ ] Confirm `/api/trading/v1/credentials/status` reports `backend=keyring`
      (Windows Credential Manager).
- [ ] Confirm no key/secret appears in logs or API responses.
- [ ] Delete credentials; confirm account no longer starts.

## Risk / safety

- [ ] Emergency stop blocks new orders but allows Reduce Only.
- [ ] Duplicate identical submit is blocked.
- [ ] Risk preview shows leverage/margin/strong-liq fields.
- [ ] Live/real-money order path remains disabled without explicit authorization.

## Packaging

- [ ] `ccxt.pro` private streams connect (OKX demo).
- [ ] No console traceback at startup.
- [ ] Installer creates Start Menu shortcut and uninstalls cleanly.

Record exact build tag and Windows version in `docs/TEST_REPORT.md`.
