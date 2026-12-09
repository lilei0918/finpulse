from __future__ import annotations

import json

from app.trading.credentials import (CredentialManager, CredentialSet,
                                     CredentialState, SecretToolStore,
                                     _secret_tool_path)


class FakeStore:
    name = "fake"

    def __init__(self):
        self.data = {}

    def available(self):
        return True

    def get(self, account_id):
        raw = self.data.get(account_id)
        return CredentialSet.from_dict(json.loads(raw)) if raw else None

    def set(self, account_id, creds):
        self.data[account_id] = json.dumps(creds.to_dict())

    def delete(self, account_id):
        self.data.pop(account_id, None)


def test_credential_store_roundtrip_never_leaks_in_status():
    store = FakeStore()
    manager = CredentialManager(store=store)
    manager.set("okx-demo", CredentialSet("key", "secret", "pass"))
    found = manager.get("okx-demo")
    assert found is not None and found.api_key == "key"
    status = manager.status()
    assert "key" not in json.dumps(status) and "secret" not in json.dumps(status)
    manager.delete("okx-demo")
    assert manager.get("okx-demo") is None


def _secret_store(tmp_path, monkeypatch, body: str) -> SecretToolStore:
    script = tmp_path / "secret-tool"
    script.write_text("#!/bin/sh\n" + body + "\n")
    script.chmod(0o755)
    monkeypatch.setenv("FINPULSE_TRADING_SECRET_TOOL", str(script))
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/tmp/nonexistent")
    return SecretToolStore()


def test_secret_tool_classifies_locked_missing_malformed_ok(tmp_path, monkeypatch):
    locked = _secret_store(tmp_path, monkeypatch, 'echo "keyring is locked" >&2; exit 1')
    assert locked.lookup("a").state == CredentialState.KEYRING_LOCKED

    missing = _secret_store(tmp_path, monkeypatch, "exit 0")
    assert missing.lookup("a").state == CredentialState.MISSING

    malformed = _secret_store(tmp_path, monkeypatch, "echo not-json; exit 0")
    assert malformed.lookup("a").state == CredentialState.MALFORMED

    good = _secret_store(
        tmp_path, monkeypatch, "echo '{\"api_key\":\"k\",\"secret\":\"s\"}'; exit 0")
    found = good.lookup("a")
    assert found.state == CredentialState.OK and found.credentials.api_key == "k"


def test_secret_tool_path_env_override(monkeypatch, tmp_path):
    target = str(tmp_path / "secret-tool")
    monkeypatch.setenv("FINPULSE_TRADING_SECRET_TOOL", target)
    assert _secret_tool_path() == target


def test_backend_unavailable_then_rediscovered():
    manager = CredentialManager(store=None, auto_store=False)
    first = manager.resolve_sync("okx-demo")
    assert first.state == CredentialState.SERVICE_UNAVAILABLE
    # The OS backend appears later (e.g. D-Bus started after the service).
    store = FakeStore()
    store.set("okx-demo", CredentialSet("key", "secret", "pass"))
    manager.store = store
    second = manager.resolve_sync("okx-demo")
    assert second.ok and second.credentials.api_key == "key"


def test_env_fallback_is_explicit(monkeypatch):
    store = FakeStore()
    manager = CredentialManager(store=store)
    monkeypatch.setenv("OKX_API_KEY", "env-key")
    monkeypatch.setenv("OKX_API_SECRET", "env-secret")
    manager.allow_env = True
    creds = manager.get("okx-demo", env_prefix="OKX")
    assert creds is not None and creds.api_key == "env-key"
    manager.allow_env = False
    assert manager.get("okx-demo", env_prefix="OKX") is None
