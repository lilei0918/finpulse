"""Freqtrade history sidecar.

Freqtrade is GPL-3.0 and has a large dependency tree.  It is therefore *not*
imported into the FinPulse process or bundled into the Electron/PyInstaller
artifact.  This adapter invokes a pinned external ``freqtrade`` executable when
``FINPULSE_FREQTRADE_ENABLED=1`` and ``FINPULSE_FREQTRADE_BIN`` are configured,
then imports its Feather/JSON output as read-only history.

The fallback is the existing Binance Vision archive/CCXT path.  This preserves
the license boundary while still using Freqtrade for bulk history management in
deployments that opt in.
"""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..paths import env
from .model import Bar, as_float, utc_ms

log = logging.getLogger(__name__)

PINNED_VERSION = "2026.11"


@dataclass
class FreqtradeAvailability:
    available: bool
    executable: Optional[str] = None
    version: Optional[str] = None
    reason: str = ""

    def to_dict(self) -> dict:
        return {"available": self.available, "executable": self.executable,
                "version": self.version, "pinned_version": PINNED_VERSION,
                "reason": self.reason}


class FreqtradeHistoryAdapter:
    def __init__(self, datadir: Path, *, executable: Optional[str] = None) -> None:
        self.datadir = Path(datadir)
        self.executable = executable or env("FREQTRADE_BIN", "") or shutil.which("freqtrade") or ""

    @property
    def enabled(self) -> bool:
        return env("FREQTRADE_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")

    async def availability(self) -> FreqtradeAvailability:
        if not self.enabled:
            return FreqtradeAvailability(False, reason="FINPULSE_FREQTRADE_ENABLED is not 1")
        if not self.executable:
            return FreqtradeAvailability(False, reason="freqtrade executable not found; set FINPULSE_FREQTRADE_BIN")
        try:
            proc = await asyncio.create_subprocess_exec(
                self.executable, "--version", stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
        except Exception as exc:  # noqa: BLE001
            return FreqtradeAvailability(False, self.executable, reason=f"{type(exc).__name__}: {exc}")
        version = stdout.decode("utf-8", "replace").strip().splitlines()[-1] if stdout else ""
        if PINNED_VERSION not in version:
            return FreqtradeAvailability(False, self.executable, version,
                                         f"expected {PINNED_VERSION}, got {version or 'unknown'}")
        return FreqtradeAvailability(True, self.executable, PINNED_VERSION)

    def download_command(self, *, exchange: str, pair: str, timeframe: str,
                         timerange: str, data_format: str = "feather") -> list[str]:
        return [
            self.executable, "download-data", "--exchange", exchange,
            "--pairs", pair, "--timeframes", timeframe,
            "--timerange", timerange, "--data-format-ohlcv", data_format,
            "--datadir", str(self.datadir), "--no-color",
        ]

    async def download(self, *, exchange: str, pair: str, timeframe: str,
                       timerange: str) -> dict:
        avail = await self.availability()
        if not avail.available:
            return {"ok": False, "quality": "unsupported", "error": avail.reason}
        cmd = self.download_command(exchange=exchange, pair=pair, timeframe=timeframe,
                                    timerange=timerange)
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=3600)
        text = stdout.decode("utf-8", "replace")
        if proc.returncode != 0:
            return {"ok": False, "quality": "error", "error": text[-2000:], "command": cmd}
        return {"ok": True, "quality": "ok", "output": text[-2000:], "command": cmd}

    def find_history_file(self, *, pair: str, timeframe: str) -> Optional[Path]:
        """Freqtrade names files ``PAIR-TIMEFRAME.feather`` / ``.json``."""
        safe = pair.replace("/", "_").replace(":", "_")
        for suffix in (".feather", ".json"):
            path = self.datadir / f"{safe}-{timeframe}{suffix}"
            if path.exists():
                return path
        return None

    def load_bars(self, path: Path, timeframe: str) -> list[Bar]:
        """Read read-only history; never calls Freqtrade's fill-up helpers."""
        import pandas as pd  # optional history dependency

        frame = pd.read_feather(path) if path.suffix == ".feather" else pd.read_json(path)
        bars: list[Bar] = []
        for row in frame.to_dict("records"):
            ts = row.get("date") or row.get("timestamp")
            if ts is None:
                continue
            if hasattr(ts, "timestamp"):
                ts_ms = int(ts.timestamp() * 1000)
            else:
                ts_ms = utc_ms(ts)
            bars.append(Bar(
                ts=ts_ms, open=as_float(row.get("open")), high=as_float(row.get("high")),
                low=as_float(row.get("low")), close=as_float(row.get("close")),
                volume=as_float(row.get("volume")), closed=True,
                source="freqtrade-history", raw=json.loads(json.dumps(row, default=str)),
            ))
        return bars
