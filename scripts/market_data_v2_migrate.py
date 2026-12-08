#!/usr/bin/env python3
"""Migrate legacy derivative observations into Market Data V2.

Default is dry-run.  Use --apply to make the idempotent copy.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.derivatives import DerivativeStore  # noqa: E402
from app.market_data.migrate import migrate_legacy_derivatives  # noqa: E402
from app.market_data.store import MarketDataV2Store  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    source = args.source or DerivativeStore().path
    store = MarketDataV2Store()
    try:
        report = migrate_legacy_derivatives(source, store, dry_run=not args.apply)
    finally:
        store.close()
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
