"""Credential manager with OS-backed storage.

Priority:
1. Linux Secret Service via `secret-tool`
2. Python keyring (Windows/macOS when installed)
3. Environment variables only when explicitly allowed

Secrets are stored as one JSON item per account under
``service=finpulse-trading account=<account_id>``.  No secret is ever returned
by status APIs or written to logs.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import Optional

from ..paths import env

log = logging.getLogger(__name__)
SERVICE = "finpulse-trading"


class CredentialError(RuntimeError):
    pass


@dataclass
class CredentialSet:
    api_key: str = ""
    secret: str = ""
    passphrase: str = ""

    @property
    def configured(self) -> bool:
        if not self.api_key or not self.secret:
            return False
        # OKX requires passphrase; Binance does not.
        return True

    def to_dict(self) -> dict:
        return {"api_key": self.api_key, "secret": self.secret,
                "passphrase": self.passphrase}

    @classmethod
    def from_dict(cls, data: dict) -> "CredentialSet":
        return cls(api_key=str(data.get("api_key") or ""),
                   secret=str(data.get("secret") or ""),
                   passphrase=str(data.get("passphrase") or ""))


class SecretToolStore:
    name = "secret-service"

    def available(self) -> bool:
        return bool(shutil.which("secret-tool")) and bool(
            os.environ.get("DBUS_SESSION_BUS_ADDRESS"))

    def get(self, account_id: str) -> Optional[CredentialSet]:
        result = subprocess.run(
            ["secret-tool", "lookup", "service", SERVICE, "account", account_id],
            capture_output=True, text=True, timeout=5)
        if result.returncode != 0 or not result.stdout.strip():
            return None
        try:
            return CredentialSet.from_dict(json.loads(result.stdout))
        except (ValueError, TypeError):
            return None

    def set(self, account_id: str, creds: CredentialSet) -> None:
        result = subprocess.run(
            ["secret-tool", "store", "--label", f"FinPulse trading {account_id}",
             "service", SERVICE, "account", account_id],
            input=json.dumps(creds.to_dict()), text=True,
            capture_output=True, timeout=10)
        if result.returncode != 0:
            raise CredentialError(f"secret-tool store failed: {result.stderr.strip()}")

    def delete(self, account_id: str) -> None:
        subprocess.run(["secret-tool", "clear", "service", SERVICE, "account", account_id],
                       capture_output=True, text=True, timeout=5)


class KeyringStore:
    name = "keyring"

    def __init__(self) -> None:
        try:
            import keyring  # type: ignore
        except ImportError as exc:
            raise CredentialError("keyring is not installed") from exc
        self.keyring = keyring

    def available(self) -> bool:
        try:
            import keyring  # noqa: F401
            return True
        except ImportError:
            return False

    def get(self, account_id: str) -> Optional[CredentialSet]:
        raw = self.keyring.get_password(SERVICE, account_id)
        if not raw:
            return None
        try:
            return CredentialSet.from_dict(json.loads(raw))
        except (ValueError, TypeError):
            return None

    def set(self, account_id: str, creds: CredentialSet) -> None:
        self.keyring.set_password(SERVICE, account_id, json.dumps(creds.to_dict()))

    def delete(self, account_id: str) -> None:
        try:
            self.keyring.delete_password(SERVICE, account_id)
        except Exception:  # noqa: BLE001 - absent item is not an error
            pass


class CredentialManager:
    def __init__(self, store=None) -> None:
        self.store = store or self._auto_store()
        self.allow_env = env("TRADING_ALLOW_ENV_CREDENTIALS", "1").lower() in (
            "1", "true", "yes", "on")

    @staticmethod
    def _auto_store():
        for factory in (SecretToolStore, KeyringStore):
            try:
                candidate = factory()
                if candidate.available():
                    return candidate
            except CredentialError:
                continue
        raise CredentialError("no OS credential backend available")

    def _env_creds(self, account_id: str, env_prefix: str) -> Optional[CredentialSet]:
        prefix = env_prefix.upper()
        key = os.environ.get(f"{prefix}_API_KEY", "")
        secret = os.environ.get(f"{prefix}_API_SECRET", "")
        passphrase = os.environ.get(f"{prefix}_API_PASSPHRASE", "")
        if key and secret:
            return CredentialSet(key, secret, passphrase)
        return None

    def get(self, account_id: str, *, env_prefix: str = "") -> Optional[CredentialSet]:
        try:
            found = self.store.get(account_id)
            if found is not None:
                return found
        except Exception as exc:  # noqa: BLE001
            log.warning("credential store read failed: %s", exc)
        if self.allow_env and env_prefix:
            return self._env_creds(account_id, env_prefix)
        return None

    def set(self, account_id: str, creds: CredentialSet) -> None:
        if not creds.configured:
            raise CredentialError("api key and secret are required")
        self.store.set(account_id, creds)

    def delete(self, account_id: str) -> None:
        self.store.delete(account_id)

    def status(self) -> dict:
        return {"backend": getattr(self.store, "name", type(self.store).__name__),
                "available": True,
                "env_fallback": self.allow_env}
