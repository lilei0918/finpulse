from __future__ import annotations

import datetime as dt

import pytest

from app.market_data.vision_guard import VisionGuard


class FakeStore:
    def __init__(self):
        self.rows = []

    def record_vision_check(self, result):
        self.rows.append(result)


@pytest.mark.asyncio
async def test_vision_guard_records_results():
    store = FakeStore()

    async def validator(http, db, symbol, interval, day):
        return {"symbol": symbol, "interval": interval, "date": day.isoformat(),
                "quality": "ok", "compared": 288, "mismatch_count": 0}

    guard = VisionGuard(None, None, store, ["BTCUSDT", "ETHUSDT"],
                        validator=validator)
    result = await guard.scan_once(dt.date(2026, 12, 6))
    assert len(result["results"]) == 2
    assert len(store.rows) == 2
    assert guard.snapshot()["runs"] == 1


@pytest.mark.asyncio
async def test_vision_guard_isolates_symbol_failure():
    store = FakeStore()

    async def validator(http, db, symbol, interval, day):
        if symbol == "ETHUSDT":
            raise RuntimeError("zip missing")
        return {"symbol": symbol, "interval": interval, "date": day.isoformat(),
                "quality": "ok", "compared": 1, "mismatch_count": 0}

    guard = VisionGuard(None, None, store, ["BTCUSDT", "ETHUSDT"],
                        validator=validator)
    result = await guard.scan_once(dt.date(2026, 12, 6))
    assert result["results"][0]["quality"] == "ok"
    assert result["results"][1]["quality"] == "error"
    assert len(store.rows) == 2
