"""Professional trading subsystem (OMS, risk, reconciliation, accounts).

The package is intentionally isolated from market-data ingestion: trading
failures must not stop quotes/indicators, and quote failures must not corrupt
order state.
"""
