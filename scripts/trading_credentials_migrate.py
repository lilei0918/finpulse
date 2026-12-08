#!/usr/bin/env python3
"""Move local trading keys from .env into the OS credential backend.

Secrets are never printed.  Run with --apply after reviewing.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import load_config  # noqa: E402
from app.trading.credentials import CredentialManager, CredentialSet  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    load_config()
    manager = CredentialManager()
    targets = [
        ("okx-demo", "OKX", "OKX_API_KEY", "OKX_API_SECRET", "OKX_API_PASSPHRASE"),
        ("binance-readonly", "BINANCE", "BINANCE_API_KEY", "BINANCE_API_SECRET", ""),
    ]
    for account, _prefix, key_env, secret_env, pass_env in targets:
        key = os.environ.get(key_env, "")
        secret = os.environ.get(secret_env, "")
        passphrase = os.environ.get(pass_env, "") if pass_env else ""
        if not key or not secret:
            print(f"{account}: skipped (env keys not set)")
            continue
        if not args.apply:
            print(f"{account}: would store in {manager.store.name}")
            continue
        manager.set(account, CredentialSet(key, secret, passphrase))
        print(f"{account}: stored in {manager.store.name}")
    print(f"backend={manager.store.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
