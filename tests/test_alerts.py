from __future__ import annotations

import time
from pathlib import Path

import pytest

from app import alerts
from app.alerts import AlertEngine
from app.models import SourceStatus


@pytest.fixture(autouse=True)
def _isolated_alerts(tmp_path: Path, monkeypatch):
    p = tmp_path / "alerts.json"
    monkeypatch.setenv("TBOARD_ALERTS_PATH", str(p))
    yield p


def test_alert_crud_and_bulk(_isolated_alerts: Path):
    a = alerts.create({
        "key": "BTCUSDT.PERP", "symbol": "BTCUSDT", "label": "比特币",
        "kind": "price", "dir": "above", "threshold": 65000,
    })
    assert a["enabled"] is True
    assert alerts.list_alerts()[0]["id"] == a["id"]
    assert _isolated_alerts.exists()
    assert oct(_isolated_alerts.stat().st_mode & 0o777) == "0o600"

    b = alerts.update(a["id"], {"enabled": False})
    assert b is not None and b["enabled"] is False

    c = alerts.create({
        "key": "ETHUSDT.PERP", "symbol": "ETHUSDT", "label": "以太坊",
        "kind": "change", "dir": "below", "threshold": 2, "windowMin": 15,
        "repeat": True, "cooldownSec": 60,
    })
    assert c["windowMin"] == 15 and c["repeat"] is True and c["cooldownSec"] == 60
    assert alerts.bulk("enable") == 2
    assert all(x["enabled"] for x in alerts.list_alerts())
    assert alerts.bulk("delete", [a["id"]]) == 1
    assert [x["id"] for x in alerts.list_alerts()] == [c["id"]]


class FakeStore:
    def __init__(self):
        self.ticks = {}

    def prices(self):
        # 与 SnapshotStore.prices() 同形：key → (price, stale, source_online)
        return {k: (float(v), False, True) for k, v in self.ticks.items()}

    def snapshot(self):
        return {
            "server_ts": int(time.time() * 1000),
            "ticks": {
                k: {
                    "key": k, "price": v, "stale": False,
                    "data_status": "live", "source": "binance_futures",
                }
                for k, v in self.ticks.items()
            },
        }


@pytest.mark.asyncio
async def test_price_alert_triggers_once_on_crossing(_isolated_alerts: Path):
    events = []

    async def broadcast(payload):
        events.append(payload)

    store = FakeStore()
    engine = AlertEngine(store, broadcast)
    alert = alerts.create({
        "key": "BTCUSDT.PERP", "symbol": "BTCUSDT", "label": "比特币",
        "kind": "price", "dir": "above", "threshold": 100,
    })

    store.ticks["BTCUSDT.PERP"] = 99
    await engine._tick()
    assert events == []

    store.ticks["BTCUSDT.PERP"] = 101
    await engine._tick()
    assert len(events) == 1
    assert events[0]["type"] == "alert"
    assert events[0]["value"] == 101
    updated = alerts.list_alerts()[0]
    assert updated["enabled"] is False
    assert updated["triggerCount"] == 1
    assert updated["lastTriggeredAt"] is not None
    assert updated["history"][-1]["value"] == 101
    assert alerts.list_events()[-1]["alertId"] == alert["id"]


def test_source_offline_data_status():
    from app.config import AppConfig, DisplayItem
    from app.models import Tick
    from app.store import SnapshotStore

    cfg = AppConfig(items={
        "BTCUSDT.PERP": DisplayItem(
            "BTCUSDT.PERP", "BTC", "crypto", "binance_futures", "BTCUSDT",
        )
    })
    store = SnapshotStore(cfg)
    store.update_status(SourceStatus(name="binance_futures", connected=False))
    store.update_tick(Tick(
        key="BTCUSDT.PERP", source="binance_futures", symbol="BTCUSDT",
        market="crypto", price=60000,
    ))
    tick = store.snapshot()["ticks"]["BTCUSDT.PERP"]
    assert tick["data_status"] == "source_offline"
    assert tick["stale"] is False

def test_expires_at_is_validated_and_persisted(tmp_path, monkeypatch):
    """有效期：必须未来、上限 1 年；过期后引擎自动停用而不是继续播报。"""
    import app.alerts as alerts

    monkeypatch.setattr(alerts, "path", lambda: tmp_path / "alerts.json")
    now = alerts.now_ms()

    with pytest.raises(ValueError):
        alerts.normalize_alert({"key": "binance:BTCUSDT", "kind": "price", "dir": "above",
                                "threshold": 1, "expiresAt": now - 1000}, None)
    with pytest.raises(ValueError):
        alerts.normalize_alert({"key": "binance:BTCUSDT", "kind": "price", "dir": "above",
                                "threshold": 1, "expiresAt": now + 400 * 86_400_000}, None)

    ok = alerts.normalize_alert({"key": "binance:BTCUSDT", "kind": "price", "dir": "above",
                                 "threshold": 1, "expiresAt": now + 3_600_000}, None)
    assert ok["expiresAt"] == now + 3_600_000

    # 不带有效期 → None（永不）
    forever = alerts.normalize_alert({"key": "binance:ETHUSDT", "kind": "price", "dir": "above",
                                      "threshold": 1}, None)
    assert forever["expiresAt"] is None
