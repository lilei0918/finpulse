"""Vision 每日对账：归档未发布时必须回退到「已发布的最近一天」。

实测：2026-12-09 04:43 UTC 探测
`data.binance.vision/.../BTCUSDT-5m-2026-12-08.zip` 仍是 404，而 12-07 是 200。
只扫「昨天」会让每日对账永远落在未发布的那一天，自检等于失效（每次都
insufficient）。这里验证回退逻辑本身。
"""
from __future__ import annotations

from datetime import date

import pytest

from app.market_data.vision_guard import VisionGuard


class FakeResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class FakeHttp:
    """按 URL 里的日期决定 200/404。"""

    def __init__(self, published: set[str]) -> None:
        self.published = published
        self.heads: list[str] = []

    async def head(self, url, timeout=None, follow_redirects=True):
        self.heads.append(url)
        for day in self.published:
            if day in url:
                return FakeResponse(200)
        return FakeResponse(404)


class FakeDb:
    pass


class FakeStore:
    def record_vision_check(self, result):
        self.last = result


@pytest.mark.asyncio
async def test_falls_back_to_last_published_day():
    http = FakeHttp({"2026-12-07"})
    guard = VisionGuard(http, FakeDb(), FakeStore(), ["BTCUSDT"], interval="5m")
    calls: list[str] = []

    async def validator(_http, _db, symbol, interval, day):
        calls.append(day.isoformat())
        return {"symbol": symbol, "interval": interval, "date": day.isoformat(),
                "quality": "ok", "compared": 288, "mismatch_count": 0}

    guard.validator = validator
    result = await guard.scan_once(date(2026, 12, 8))
    # 显式传 day 时不回退，尊重调用方
    assert result["date"] == "2026-12-08"
    assert calls == ["2026-12-08"]


@pytest.mark.asyncio
async def test_daily_scan_skips_unpublished_yesterday(monkeypatch):
    http = FakeHttp({"2026-12-07"})
    guard = VisionGuard(http, FakeDb(), FakeStore(), ["BTCUSDT"], interval="5m")
    monkeypatch.setattr("app.market_data.vision_guard.datetime",
                        _FrozenDateTime)
    calls: list[str] = []

    async def validator(_http, _db, symbol, interval, day):
        calls.append(day.isoformat())
        return {"symbol": symbol, "interval": interval, "date": day.isoformat(),
                "quality": "ok", "compared": 288, "mismatch_count": 0}

    guard.validator = validator
    result = await guard.scan_once()  # 不传 day → 触发回退
    assert result["date"] == "2026-12-07", result
    assert calls == ["2026-12-07"]


class _FrozenDateTime:
    """把『现在』冻结在 2026-12-09 04:00 UTC。"""

    @classmethod
    def now(cls, tz=None):
        from datetime import datetime as real, timezone
        return real(2026, 12, 9, 4, 0, tzinfo=timezone.utc)
