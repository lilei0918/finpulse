"""币安 ↔ OKX 自动切换：优先级仲裁与状态机测试。"""
from __future__ import annotations

import pytest

from app.config import AppConfig, DisplayItem
from app.failover import CryptoFailover
from app.models import Tick
from app.store import TAKEOVER_GRACE_MS, SnapshotStore


def make_config() -> AppConfig:
    items = {
        "BTCUSDT.PERP": DisplayItem("BTCUSDT.PERP", "BTC 永续", "crypto", "binance_futures", "BTCUSDT"),
        "BTCUSDT.SPOT": DisplayItem("BTCUSDT.SPOT", "BTC 现货", "crypto", "binance_spot", "BTCUSDT", hidden=True),
    }
    return AppConfig(items=items)


def _tick(source: str, price: float) -> Tick:
    return Tick(key="BTCUSDT.PERP", source=source, symbol="BTCUSDT", market="crypto", price=price)


class FakeBinance:
    def __init__(self) -> None:
        self.ok = True
        self.detail = "ok"

    def health(self) -> tuple[bool, str]:
        return self.ok, self.detail


class FakeOkx:
    def __init__(self) -> None:
        self.started = 0
        self.stopped = 0
        self.items: list = []

    async def start(self, emit) -> None:
        self.started += 1

    async def stop(self) -> None:
        self.stopped += 1

    def sync_items(self, items) -> None:
        # 与 OkxMarketSource 一致：只保留币安加密永续
        self.items = [
            it for it in items
            if it.market == "crypto" and it.source == "binance_futures"
        ]


def test_okx_only_takes_over_after_binance_goes_silent(monkeypatch):
    now = [1_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())

    store.update_tick(_tick("binance_futures", 100.0))
    store.update_tick(_tick("okx", 101.0))
    tick = store.get_tick("BTCUSDT.PERP")
    assert (tick.price, tick.source) == (100.0, "binance_futures")

    # 币安静默超过宽限期后，OKX 才能接管
    now[0] += TAKEOVER_GRACE_MS
    store.update_tick(_tick("okx", 102.0))
    tick = store.get_tick("BTCUSDT.PERP")
    assert (tick.price, tick.source) == (102.0, "okx")

    # 币安一恢复就立刻接管，不用再等宽限期
    store.update_tick(_tick("binance_futures", 103.0))
    tick = store.get_tick("BTCUSDT.PERP")
    assert (tick.price, tick.source) == (103.0, "binance_futures")


def test_metric_only_tick_does_not_flip_source(monkeypatch):
    now = [1_000_000]
    monkeypatch.setattr("app.store.now_ms", lambda: now[0])
    store = SnapshotStore(make_config())
    store.update_tick(_tick("binance_futures", 100.0))
    # 纯指标更新（无价格）不参与仲裁，也不改来源
    store.update_tick(Tick(key="BTCUSDT.PERP", source="okx", symbol="BTCUSDT",
                           market="crypto", extra={"funding_rate": 0.0001}))
    tick = store.get_tick("BTCUSDT.PERP")
    assert tick.price == 100.0
    assert tick.source == "binance_futures"
    assert tick.extra["funding_rate"] == 0.0001


def test_crypto_mode_does_not_bump_version_when_unchanged():
    store = SnapshotStore(make_config())
    store.set_crypto_mode("auto", "binance", "币安正常", 1)
    version = store.version
    store.set_crypto_mode("auto", "binance", "币安正常", 1)
    assert store.version == version
    store.set_crypto_mode("auto", "okx", "币安不可用", 2)
    assert store.version == version + 1
    assert store.snapshot()["crypto_mode"]["active"] == "okx"


@pytest.mark.asyncio
async def test_auto_failover_and_recovery():
    store = SnapshotStore(make_config())
    binance = FakeBinance()
    okx = FakeOkx()
    now = [1000.0]
    ctrl = CryptoFailover(store, binance, okx, clock=lambda: now[0],
                          startup_grace=0, down_grace=3, up_grace=5)
    await ctrl.start(spawn=False)
    await ctrl.step()
    assert ctrl.active == "binance"
    assert store.crypto_mode["active"] == "binance"

    binance.ok = False
    binance.detail = "market-down"
    now[0] += 1.0
    await ctrl.step()
    assert ctrl.active == "binance", "一次抖动不应立刻切源"

    now[0] += 3.5
    await ctrl.step()
    assert ctrl.active == "okx"
    assert okx.started == 1
    assert store.crypto_mode["active"] == "okx"
    assert store._source_rank["okx"] == 0

    binance.ok = True
    now[0] += 1.0
    await ctrl.step()
    assert ctrl.active == "okx", "恢复后先确认，避免连上就掉时来回跳"

    now[0] += 5.0
    await ctrl.step()
    assert ctrl.active == "binance"
    assert okx.stopped == 1
    assert store.crypto_mode["active"] == "binance"
    assert store._source_rank["binance_futures"] == 0


@pytest.mark.asyncio
async def test_startup_grace_suppresses_early_switch():
    store = SnapshotStore(make_config())
    binance = FakeBinance()
    okx = FakeOkx()
    now = [1000.0]
    ctrl = CryptoFailover(store, binance, okx, clock=lambda: now[0],
                          startup_grace=20, down_grace=3, up_grace=5)
    await ctrl.start(spawn=False)
    binance.ok = False
    now[0] += 6.0
    await ctrl.step()
    assert ctrl.active == "binance"
    assert "启动观察" in store.crypto_mode["reason"]

    now[0] += 20.0
    await ctrl.step()
    assert ctrl.active == "okx"


@pytest.mark.asyncio
async def test_manual_modes_pin_the_source():
    store = SnapshotStore(make_config())
    binance = FakeBinance()
    okx = FakeOkx()
    now = [1000.0]
    ctrl = CryptoFailover(store, binance, okx, clock=lambda: now[0],
                          startup_grace=0, down_grace=3, up_grace=5)
    await ctrl.start(spawn=False)

    await ctrl.set_mode("okx")
    assert (ctrl.active, okx.started) == ("okx", 1)
    assert store.crypto_mode["mode"] == "okx"

    await ctrl.set_mode("binance")
    assert (ctrl.active, okx.stopped) == ("binance", 1)

    # 手动固定币安时，即使健康探测失败也不自动切走
    binance.ok = False
    now[0] += 10.0
    await ctrl.step()
    assert ctrl.active == "binance"

    # 回到自动后先进入观察期，超过宽限期才切换
    await ctrl.set_mode("auto")
    assert ctrl.active == "binance"
    now[0] += 3.5
    await ctrl.step()
    assert ctrl.active == "okx"


@pytest.mark.asyncio
async def test_manual_okx_syncs_latest_watchlist():
    store = SnapshotStore(make_config())
    okx = FakeOkx()
    ctrl = CryptoFailover(store, FakeBinance(), okx, clock=lambda: 1000.0,
                          startup_grace=0, down_grace=3, up_grace=5)
    await ctrl.start(spawn=False)
    await ctrl.set_mode("okx")
    assert [it.key for it in okx.items] == ["BTCUSDT.PERP"]


@pytest.mark.asyncio
async def test_stop_closes_okx_when_active():
    store = SnapshotStore(make_config())
    okx = FakeOkx()
    ctrl = CryptoFailover(store, FakeBinance(), okx, clock=lambda: 1000.0,
                          startup_grace=0, down_grace=3, up_grace=5)
    await ctrl.start(spawn=False)
    await ctrl.set_mode("okx")
    await ctrl.stop()
    assert okx.stopped == 1


@pytest.mark.asyncio
async def test_market_mode_api_contract(monkeypatch):
    import json

    from app.main import api_market_mode, api_set_market_mode, app

    store = SnapshotStore(make_config())
    ctrl = CryptoFailover(store, FakeBinance(), FakeOkx(), clock=lambda: 1000.0,
                          startup_grace=0, down_grace=3, up_grace=5)
    await ctrl.start(spawn=False)
    monkeypatch.setattr(app.state, "failover", ctrl, raising=False)

    data = json.loads((await api_market_mode()).body)
    assert (data["mode"], data["active"]) == ("auto", "binance")

    data = json.loads((await api_set_market_mode({"mode": "okx"})).body)
    assert (data["mode"], data["active"]) == ("okx", "okx")

    assert (await api_set_market_mode({"mode": "bogus"})).status_code == 400
