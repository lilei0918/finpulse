"""健康状态应忽略正常待命的备用源。"""

from __future__ import annotations

from app.main import _health_status


def test_stopped_standby_does_not_degrade_health():
    sources = [
        {"name": "binance_futures", "connected": True, "detail": "market:up"},
        {"name": "okx", "connected": False, "detail": "stopped"},
    ]
    assert _health_status(sources) == "ok"


def test_active_source_failure_degrades_health():
    sources = [
        {"name": "binance_futures", "connected": False, "detail": "market-down"},
        {"name": "okx", "connected": False, "detail": "stopped"},
    ]
    assert _health_status(sources) == "degraded"


def test_only_stopped_sources_is_degraded():
    assert _health_status([{"name": "okx", "connected": False, "detail": "stopped"}]) == "degraded"
