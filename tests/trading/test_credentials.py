from __future__ import annotations

import json

from app.trading.credentials import CredentialManager, CredentialSet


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
