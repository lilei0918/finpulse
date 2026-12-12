from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from app.trading.account_state import AccountStatus
from app.trading.credentials import CredentialResult, CredentialSet, CredentialState
from app.trading.models import AccountSnapshot
from app.trading.repository import TradingRepository
from app.trading.service import TradingService


class AuthenticationError(Exception):
    """Name is checked by TradingService._looks_like_auth_error."""


class FakeCredentials:
    def __init__(self, results):
        if isinstance(results, dict):
            self.by_account = {k: list(v) for k, v in results.items()}
            self.results = []
        else:
            self.by_account = None
            self.results = list(results)
        self.calls = 0
        self.calls_by_account: dict[str, int] = {}
        self.saved: dict[str, CredentialSet] = {}
        self.deleted: set[str] = set()
        self.allow_env = False
        self.store = type("Store", (), {"name": "fake", "reason": ""})()

    async def resolve(self, account_id: str, *, env_prefix: str = "") -> CredentialResult:
        self.calls += 1
        count = self.calls_by_account.get(account_id, 0) + 1
        self.calls_by_account[account_id] = count
        if self.by_account is not None:
            sequence = self.by_account.get(account_id) or [
                CredentialResult(CredentialState.MISSING)]
            return sequence[min(count - 1, len(sequence) - 1)]
        index = min(self.calls - 1, len(self.results) - 1)
        return self.results[index]

    def set(self, account_id: str, creds: CredentialSet) -> None:
        self.saved[account_id] = creds

    def delete(self, account_id: str) -> None:
        self.deleted.add(account_id)

    def status(self) -> dict:
        return {"backend": "fake", "available": True, "env_fallback": False}


class FakeAdapter:
    def __init__(self, account_id: str, exchange: str, mode: str, *,
                 read_only: bool = False, fail: str = "",
                 permissions: dict | None = None):
        self.account_id = account_id
        self.exchange = exchange
        self.mode = mode
        self.read_only = read_only
        self.fail = fail
        self.permissions = permissions or {}
        self.closed = False
        self.markets_loaded = 0

    async def load_markets(self):
        self.markets_loaded += 1
        if self.fail == "auth":
            raise AuthenticationError("401 invalid api key")
        return {}

    async def fetch_permissions(self):
        return self.permissions

    async def fetch_account(self):
        if self.fail == "account":
            raise RuntimeError("account unavailable")
        return AccountSnapshot(account_id=self.account_id, exchange=self.exchange,
                               mode=self.mode,
                               total_equity=Decimal("1000"),
                               available_balance=Decimal("900"),
                               positions=[])

    async def fetch_positions(self):
        return []

    async def fetch_open_orders(self, symbol=None):
        return []

    async def fetch_my_trades(self, limit=100):
        return []

    def market(self, symbol):
        return {"contractSize": "1"}

    async def close(self):
        self.closed = True


class FakeStream:
    def __init__(self, ready: bool = True):
        self.started = False
        self.stopped = False
        self.ready = ready
        self.status = {"connected": ready, "orders": 0,
                       "position_updates": 0, "errors": 0}

    async def start(self):
        self.started = True

    async def wait_ready(self, timeout=10.0):
        return self.ready

    async def stop(self):
        self.stopped = True


def result(state: CredentialState, creds: CredentialSet | None = None,
           detail: str = "") -> CredentialResult:
    return CredentialResult(state, creds, detail)


def make_service(tmp_path, credentials, *, adapter: FakeAdapter | None = None,
                 adapters: list | None = None, streams: list | None = None,
                 fail_stream: bool = False, stream_ready: bool = True):
    created: list[FakeAdapter] = adapters if adapters is not None else []
    created_streams: list[FakeStream] = streams if streams is not None else []

    def factory(account_id, exchange, mode, creds):
        item = adapter or FakeAdapter(account_id, exchange, mode,
                                      read_only=mode == "readonly")
        created.append(item)
        return item

    def stream_factory(adapter, on_order, on_positions):
        if fail_stream:
            raise RuntimeError("private ws unavailable")
        stream = FakeStream(ready=stream_ready)
        created_streams.append(stream)
        return stream

    svc = TradingService(
        repo=TradingRepository(tmp_path / "t.db"),
        credential_manager=credentials,
        adapter_factory=factory,
        stream_factory=stream_factory,
    )
    return svc, created, created_streams


@pytest.fixture(autouse=True)
def _binance_readonly_env(monkeypatch):
    """本文件验证的是只读账户与恢复流程。

    产品默认已改为 demo（OMS 启动即币安模拟），所以这里显式固定为 readonly，
    不依赖全局默认值——默认值本身另有测试覆盖。
    注意变量名带 FINPULSE_ 前缀（app/paths.py::env）。
    """
    monkeypatch.setenv("FINPULSE_TRADING_BINANCE_MODE", "readonly")


def test_configured_accounts_visible_before_credentials(tmp_path, monkeypatch):
    # 默认模式已改为 demo（OMS 启动即币安模拟），本用例专门验证只读账户，显式声明
    # 注意：项目读的是 FINPULSE_ 前缀（app/paths.py::env），不是裸 TRADING_*
    monkeypatch.setenv("FINPULSE_TRADING_BINANCE_MODE", "readonly")
    svc, adapters, _ = make_service(
        tmp_path, FakeCredentials([result(CredentialState.KEYRING_LOCKED)]))
    status = svc.status()
    ids = {row["account_id"] for row in status["accounts"]}
    assert {"okx-demo", "binance-readonly"} <= ids
    okx = next(row for row in status["accounts"] if row["account_id"] == "okx-demo")
    assert okx["status"] == AccountStatus.WAITING_CREDENTIALS
    assert okx["trading_enabled"] is False
    assert adapters == []
    svc.repo.close()


@pytest.mark.asyncio
async def test_keyring_locked_then_ready_recovers(tmp_path):
    creds = FakeCredentials([
        result(CredentialState.KEYRING_LOCKED, detail="keyring is locked"),
        result(CredentialState.OK, CredentialSet("k", "s", "p")),
    ])
    svc, adapters, streams = make_service(tmp_path, creds)

    first = await svc.recover_account("okx-demo")
    assert first.status == AccountStatus.KEYRING_LOCKED
    assert first.credential_status == "KEYRING_LOCKED"
    assert adapters == []

    second = await svc.recover_account("okx-demo")
    assert second.status == AccountStatus.READY
    assert second.trading_enabled is True
    assert second.capabilities["native_trigger"] is True
    assert len(adapters) == 1
    assert len(streams) == 1 and streams[0].started
    assert "okx-demo" in svc.adapters
    svc.repo.close()


@pytest.mark.asyncio
async def test_ready_account_not_registered_twice(tmp_path):
    creds = FakeCredentials([result(CredentialState.OK, CredentialSet("k", "s", "p"))])
    svc, adapters, streams = make_service(tmp_path, creds)
    await svc.recover_account("okx-demo")
    await svc.recover_account("okx-demo")
    await asyncio.gather(svc.recover_account("okx-demo"),
                         svc.recover_account("okx-demo"))
    assert len(adapters) == 1
    assert len(streams) == 1
    assert creds.calls == 1
    svc.repo.close()


@pytest.mark.asyncio
async def test_auth_failure_rolls_back_adapter(tmp_path):
    creds = FakeCredentials([result(CredentialState.OK, CredentialSet("k", "s", "p"))])
    bad = FakeAdapter("okx-demo", "okx", "demo", fail="auth")
    svc, _, _ = make_service(tmp_path, creds, adapter=bad)
    state = await svc.recover_account("okx-demo")
    assert state.status == AccountStatus.AUTH_FAILED
    assert state.trading_enabled is False
    assert bad.closed is True
    assert "okx-demo" not in svc.adapters
    svc.repo.close()


@pytest.mark.asyncio
async def test_partial_initialization_failure_rolls_back(tmp_path):
    creds = FakeCredentials([result(CredentialState.OK, CredentialSet("k", "s", "p"))])
    bad = FakeAdapter("okx-demo", "okx", "demo", fail="account")
    svc, _, _ = make_service(tmp_path, creds, adapter=bad)
    state = await svc.recover_account("okx-demo")
    assert state.status == AccountStatus.DISCONNECTED
    assert bad.closed is True
    assert "okx-demo" not in svc.adapters
    svc.repo.close()


@pytest.mark.asyncio
async def test_missing_and_malformed_credentials_are_distinct(tmp_path):
    svc, adapters, _ = make_service(
        tmp_path, FakeCredentials([result(CredentialState.MISSING)]))
    missing = await svc.recover_account("okx-demo")
    assert missing.status == AccountStatus.CREDENTIALS_MISSING
    assert adapters == []
    svc.repo.close()

    svc2, adapters2, _ = make_service(
        tmp_path / "m", FakeCredentials([result(CredentialState.MALFORMED)]))
    malformed = await svc2.recover_account("okx-demo")
    assert malformed.status == AccountStatus.CREDENTIAL_ERROR
    assert malformed.last_error_code == "MALFORMED"
    assert adapters2 == []
    svc2.repo.close()


@pytest.mark.asyncio
async def test_secret_tool_missing_and_timeout_are_retryable_errors(tmp_path):
    svc, _, _ = make_service(
        tmp_path, FakeCredentials([result(CredentialState.TOOL_MISSING)]))
    state = await svc.recover_account("okx-demo")
    assert state.status == AccountStatus.CREDENTIAL_ERROR
    assert state.last_error_code == "TOOL_MISSING"
    svc.repo.close()

    svc2, _, _ = make_service(
        tmp_path / "t", FakeCredentials([result(CredentialState.TIMEOUT)]))
    timed = await svc2.recover_account("okx-demo")
    assert timed.status == AccountStatus.KEYRING_LOCKED
    assert timed.last_error_code == "TIMEOUT"
    svc2.repo.close()


@pytest.mark.asyncio
async def test_manual_reconnect_after_credential_update(tmp_path):
    creds = FakeCredentials([
        result(CredentialState.KEYRING_LOCKED),
        result(CredentialState.OK, CredentialSet("k2", "s2", "p2")),
    ])
    svc, adapters, _ = make_service(tmp_path, creds)
    first = await svc.recover_account("okx-demo")
    assert first.status == AccountStatus.KEYRING_LOCKED
    state = await svc.reconnect_account("okx-demo")
    assert state.status == AccountStatus.READY
    assert len(adapters) == 1
    svc.repo.close()


@pytest.mark.asyncio
async def test_disable_stops_recovery_and_prevents_reinit(tmp_path):
    creds = FakeCredentials([result(CredentialState.OK, CredentialSet("k", "s", "p"))])
    svc, adapters, _ = make_service(tmp_path, creds)
    await svc.disable_account("okx-demo")
    state = await svc.recover_account("okx-demo")
    assert state.status == AccountStatus.DISABLED
    assert adapters == []
    assert svc.is_account_disabled("okx-demo") is True
    svc.repo.close()


@pytest.mark.asyncio
async def test_delete_is_persistent_and_not_reseeded(tmp_path):
    creds = FakeCredentials([result(CredentialState.OK, CredentialSet("k", "s", "p"))])
    svc, adapters, _ = make_service(tmp_path, creds)
    await svc.recover_account("okx-demo")
    await svc.delete_account("okx-demo")
    assert "okx-demo" not in {row["account_id"] for row in svc.status()["accounts"]}
    svc.repo.close()

    svc2, adapters2, _ = make_service(tmp_path, creds)
    ids = {row["account_id"] for row in svc2.status()["accounts"]}
    assert "okx-demo" not in ids
    assert adapters2 == []
    svc2.repo.close()


@pytest.mark.asyncio
async def test_readonly_account_never_gets_trading_permission(tmp_path):
    creds = FakeCredentials([result(CredentialState.OK, CredentialSet("k", "s", "p"))])
    readonly = FakeAdapter("binance-readonly", "binance", "readonly", read_only=True)
    svc, _, _ = make_service(tmp_path, creds, adapter=readonly)
    state = await svc.recover_account("binance-readonly")
    assert state.status == AccountStatus.READY
    assert state.read_only is True
    assert state.trading_enabled is False
    assert state.capabilities["native_trigger"] is False
    svc.repo.close()


@pytest.mark.asyncio
async def test_status_does_not_resolve_credentials(tmp_path):
    creds = FakeCredentials([result(CredentialState.KEYRING_LOCKED)])
    svc, _, _ = make_service(tmp_path, creds)
    for _ in range(5):
        svc.status()
    assert creds.calls == 0
    svc.repo.close()


@pytest.mark.asyncio
async def test_startup_loop_retries_locked_keyring_then_ready(tmp_path):
    creds = FakeCredentials([
        result(CredentialState.KEYRING_LOCKED),
        result(CredentialState.KEYRING_LOCKED),
        result(CredentialState.OK, CredentialSet("k", "s", "p")),
    ])
    svc, adapters, _ = make_service(tmp_path, creds)
    svc.recovery.backoff = (0.01, 0.01, 0.01)
    await svc.delete_account("binance-readonly")
    await svc.start()
    state = None
    for _ in range(100):
        await asyncio.sleep(0.02)
        state = svc.account_state("okx-demo")
        if state is not None and state.status == AccountStatus.READY:
            break
    assert state is not None and state.status == AccountStatus.READY
    assert "okx-demo" in svc.adapters
    assert len(adapters) == 1
    await svc.stop()


@pytest.mark.asyncio
async def test_set_credentials_resets_and_recovers_without_restart(tmp_path):
    creds = FakeCredentials([
        result(CredentialState.KEYRING_LOCKED),
        result(CredentialState.OK, CredentialSet("k", "s", "p")),
    ])
    svc, adapters, _ = make_service(tmp_path, creds)
    first = await svc.recover_account("okx-demo")
    assert first.status == AccountStatus.KEYRING_LOCKED
    await svc.set_credentials("okx-demo", {"api_key": "k", "secret": "s",
                                           "passphrase": "p"})
    state = None
    for _ in range(100):
        await asyncio.sleep(0.02)
        state = svc.account_state("okx-demo")
        if state is not None and state.status == AccountStatus.READY:
            break
    assert state is not None and state.status == AccountStatus.READY
    assert adapters and len(adapters) == 1
    svc.repo.close()


@pytest.mark.asyncio
async def test_multiple_accounts_recover_independently(tmp_path):
    creds = FakeCredentials({
        "okx-demo": [result(CredentialState.OK, CredentialSet("k", "s", "p"))],
        "binance-readonly": [result(CredentialState.KEYRING_LOCKED)],
    })
    svc, adapters, _ = make_service(tmp_path, creds)
    okx, bnc = await asyncio.gather(
        svc.recover_account("okx-demo"),
        svc.recover_account("binance-readonly"),
    )
    assert okx.status == AccountStatus.READY
    assert bnc.status == AccountStatus.KEYRING_LOCKED
    assert [a.account_id for a in adapters] == ["okx-demo"]
    svc.repo.close()


@pytest.mark.asyncio
async def test_private_ws_failure_degrades_but_keeps_rest(tmp_path):
    creds = FakeCredentials([result(CredentialState.OK, CredentialSet("k", "s", "p"))])
    svc, adapters, streams = make_service(tmp_path, creds, fail_stream=True)
    state = await svc.recover_account("okx-demo")
    assert state.status == AccountStatus.DEGRADED
    assert state.last_error_code == "PRIVATE_WS_FAILED"
    # REST data may still be readable, but without a private stream the
    # account must not be treated as write-ready.
    assert state.trading_enabled is False
    assert state.capabilities["native_trigger"] is False
    assert "okx-demo" in svc.adapters
    assert streams == []
    svc.repo.close()


@pytest.mark.asyncio
async def test_stop_cancels_recovery_tasks(tmp_path):
    creds = FakeCredentials([result(CredentialState.KEYRING_LOCKED)])
    svc, _, _ = make_service(tmp_path, creds)
    await svc.start()
    assert svc.recovery.status()["accounts"]
    await svc.stop()
    assert svc.recovery.status()["accounts"] == {}


@pytest.mark.asyncio
async def test_account_without_private_data_is_degraded_not_tradeable(tmp_path):
    creds = FakeCredentials([result(CredentialState.OK, CredentialSet("k", "s", "p"))])
    svc, _, _ = make_service(tmp_path, creds, stream_ready=False)
    state = await svc.recover_account("okx-demo")
    assert state.status == AccountStatus.DEGRADED
    assert state.trading_enabled is False
    assert state.capabilities["native_trigger"] is False
    svc.repo.close()


@pytest.mark.asyncio
async def test_silent_private_stream_degrades_only_when_reconcile_also_stale(tmp_path, monkeypatch):
    """连接「还连着」不等于「数据在动」。

    私有流长时间没有任何推送，且 REST 对账也停摆时，本地订单/持仓就是两份旧
    快照，必须降级禁止开仓。只静默（对账仍然新鲜）时不能误判——仓位没变化时
    OKX 本来就不推消息。
    """
    import time as _time

    from app.trading.adapters.paper import PaperAdapter
    from app.trading.account_state import AccountStatus
    from app.trading.repository import TradingRepository
    from app.trading.service import TradingService

    repo = TradingRepository(tmp_path / "trading.db")
    svc = TradingService(repo=repo, price_provider=lambda symbol: (100.0, 1))
    svc.register_adapter(PaperAdapter(repo, lambda symbol: (100.0, 1)))
    # 停掉恢复调度，避免测试里起后台任务
    svc.recovery._stopped.set()

    now_ms = int(_time.time() * 1000)
    silent_stream = type("S", (), {"status": {
        "connected": True, "last_message_ms": now_ms - 10 * 60 * 1000}})()

    class Reconciler:
        def __init__(self, last_run_ts, quality):
            self.last_report = {"runs": 1, "last_run_ts": last_run_ts,
                                "accounts": {"paper": {"quality": quality}}}

    svc.streams["paper"] = silent_stream

    # 对账也停了 → 降级
    svc.reconciler = Reconciler(now_ms - 10 * 60 * 1000, "error")
    svc._refresh_account_health()
    state = svc.account_state("paper")
    assert state.status == AccountStatus.DEGRADED
    assert state.last_error_code == "PRIVATE_WS_SILENT"
    assert state.trading_enabled is False

    # 对账恢复且正常 → 回到 READY
    svc.reconciler = Reconciler(now_ms, "ok")
    svc._refresh_account_health()
    assert svc.account_state("paper").status == AccountStatus.READY

    # 只有流静默、对账新鲜 → 不降级
    svc.reconciler = Reconciler(now_ms, "ok")
    svc._refresh_account_health()
    assert svc.account_state("paper").status == AccountStatus.READY
    assert svc.status()["streams"]["paper"]["silent"] is True
    repo.close()
