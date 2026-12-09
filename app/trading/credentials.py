"""Credential manager with OS-backed storage.

Priority:
1. Linux Secret Service via ``secret-tool`` (configurable path)
2. Python keyring (Windows/macOS when installed)
3. Environment variables only when explicitly allowed

Secrets are stored as one JSON item per account under
``service=finpulse-trading account=<account_id>``.  No secret is ever returned
by status APIs or written to logs.

The manager distinguishes *why* a lookup failed.  A locked keyring or a
temporarily unavailable D-Bus service must never be reported as "credentials
missing": the account recovery loop retries those states indefinitely.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from enum import Enum
from typing import Optional

from ..paths import env

log = logging.getLogger(__name__)
SERVICE = "finpulse-trading"


class CredentialState(str, Enum):
    """Non-secret classification of a credential lookup."""

    OK = "OK"
    MISSING = "MISSING"
    KEYRING_LOCKED = "KEYRING_LOCKED"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    TOOL_MISSING = "TOOL_MISSING"
    TIMEOUT = "TIMEOUT"
    MALFORMED = "MALFORMED"
    ERROR = "ERROR"


@dataclass
class CredentialResult:
    state: CredentialState
    credentials: Optional["CredentialSet"] = None
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.state == CredentialState.OK and self.credentials is not None

    @property
    def retryable(self) -> bool:
        return self.state in (
            CredentialState.OK,
            CredentialState.KEYRING_LOCKED,
            CredentialState.SERVICE_UNAVAILABLE,
            CredentialState.TIMEOUT,
            CredentialState.ERROR,
            CredentialState.TOOL_MISSING,
        )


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


def _secret_tool_path() -> str:
    """Resolve secret-tool without relying on the caller's PATH.

    NixOS exposes it at /run/current-system/sw/bin/secret-tool but systemd
    user services may start with a minimal PATH.  ``TRADING_SECRET_TOOL``
    wins, then PATH, then the NixOS profile path.
    """
    configured = env("TRADING_SECRET_TOOL", "").strip()
    if configured:
        return configured
    found = shutil.which("secret-tool")
    if found:
        return found
    for candidate in ("/run/current-system/sw/bin/secret-tool",
                      "/usr/bin/secret-tool",
                      "/usr/local/bin/secret-tool"):
        if os.path.exists(candidate):
            return candidate
    return ""


class CredentialError(RuntimeError):
    pass


class SecretToolStore:
    name = "secret-service"

    def __init__(self) -> None:
        self.path = _secret_tool_path()
        self.reason = "" if self.path else "secret-tool not found"

    def available(self) -> bool:
        if not self.path:
            self.reason = "secret-tool not found"
            return False
        if os.name == "posix" and not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            self.reason = "D-Bus session bus unavailable"
            return False
        return True

    def lookup(self, account_id: str) -> CredentialResult:
        if not self.path:
            return CredentialResult(CredentialState.TOOL_MISSING, None,
                                    "secret-tool not found")
        if os.name == "posix" and not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            return CredentialResult(CredentialState.SERVICE_UNAVAILABLE, None,
                                    "D-Bus session bus unavailable; keyring may be locked")
        try:
            result = subprocess.run(
                [self.path, "lookup", "service", SERVICE, "account", account_id],
                capture_output=True, text=True, timeout=5)
        except subprocess.TimeoutExpired:
            return CredentialResult(CredentialState.TIMEOUT, None,
                                    "secret-tool lookup timed out")
        except OSError as exc:
            return CredentialResult(CredentialState.TOOL_MISSING, None,
                                    f"secret-tool failed to start: {type(exc).__name__}")
        raw = (result.stdout or "").strip()
        if result.returncode != 0:
            stderr = (result.stderr or "").lower()
            if "locked" in stderr or "unlock" in stderr or "prompt" in stderr:
                return CredentialResult(CredentialState.KEYRING_LOCKED, None,
                                        "keyring is locked")
            if ("not provided by any" in stderr or "cannot autolaunch" in stderr
                    or "dbus" in stderr):
                return CredentialResult(CredentialState.SERVICE_UNAVAILABLE, None,
                                        "secret service unavailable")
            # Unknown failure: do not claim the credential is missing.
            return CredentialResult(CredentialState.KEYRING_LOCKED, None,
                                    f"secret-tool exit {result.returncode}; keyring may be locked")
        if not raw:
            return CredentialResult(CredentialState.MISSING, None,
                                    "no credential item for account")
        try:
            creds = CredentialSet.from_dict(json.loads(raw))
        except (ValueError, TypeError):
            return CredentialResult(CredentialState.MALFORMED, None,
                                    "credential item is not valid JSON")
        if not creds.configured:
            return CredentialResult(CredentialState.MALFORMED, None,
                                    "credential item is incomplete")
        return CredentialResult(CredentialState.OK, creds, "")

    def get(self, account_id: str) -> Optional[CredentialSet]:
        result = self.lookup(account_id)
        return result.credentials if result.ok else None

    def set(self, account_id: str, creds: CredentialSet) -> None:
        if not self.path:
            raise CredentialError("secret-tool not found")
        result = subprocess.run(
            [self.path, "store", "--label", f"FinPulse trading {account_id}",
             "service", SERVICE, "account", account_id],
            input=json.dumps(creds.to_dict()), text=True,
            capture_output=True, timeout=10)
        if result.returncode != 0:
            raise CredentialError(f"secret-tool store failed: {result.stderr.strip()}")

    def delete(self, account_id: str) -> None:
        if not self.path:
            return
        subprocess.run([self.path, "clear", "service", SERVICE, "account", account_id],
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

    def lookup(self, account_id: str) -> CredentialResult:
        try:
            raw = self.keyring.get_password(SERVICE, account_id)
        except Exception as exc:  # noqa: BLE001
            name = type(exc).__name__.lower()
            if "locked" in name:
                return CredentialResult(CredentialState.KEYRING_LOCKED, None,
                                        "keyring is locked")
            return CredentialResult(CredentialState.ERROR, None,
                                    f"keyring read failed: {type(exc).__name__}")
        if not raw:
            return CredentialResult(CredentialState.MISSING, None,
                                    "no credential item for account")
        try:
            creds = CredentialSet.from_dict(json.loads(raw))
        except (ValueError, TypeError):
            return CredentialResult(CredentialState.MALFORMED, None,
                                    "credential item is not valid JSON")
        if not creds.configured:
            return CredentialResult(CredentialState.MALFORMED, None,
                                    "credential item is incomplete")
        return CredentialResult(CredentialState.OK, creds, "")

    def get(self, account_id: str) -> Optional[CredentialSet]:
        result = self.lookup(account_id)
        return result.credentials if result.ok else None

    def set(self, account_id: str, creds: CredentialSet) -> None:
        self.keyring.set_password(SERVICE, account_id, json.dumps(creds.to_dict()))

    def delete(self, account_id: str) -> None:
        try:
            self.keyring.delete_password(SERVICE, account_id)
        except Exception:  # noqa: BLE001 - absent item is not an error
            pass


class CredentialManager:
    def __init__(self, store=None, *, timeout: float = 8.0,
                 auto_store: bool = True) -> None:
        self.store = store
        self._auto = auto_store and store is None
        self._store_error = ""
        if self.store is None and self._auto:
            self._discover_store()
        self.allow_env = env("TRADING_ALLOW_ENV_CREDENTIALS", "1").lower() in (
            "1", "true", "yes", "on")
        self.timeout = timeout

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

    def _discover_store(self):
        """(Re)discover the OS backend.

        At boot the D-Bus session bus may not exist yet.  Keep the manager
        usable and retry discovery on the next credential read instead of
        treating the backend as permanently unavailable.
        """
        try:
            self.store = self._auto_store()
            self._store_error = ""
        except CredentialError as exc:
            self.store = None
            self._store_error = str(exc)
        return self.store

    def _ensure_store(self):
        if self.store is not None:
            return self.store
        if self._auto:
            return self._discover_store()
        return None

    def _env_creds(self, account_id: str, env_prefix: str) -> Optional[CredentialSet]:
        prefix = env_prefix.upper()
        key = os.environ.get(f"{prefix}_API_KEY", "")
        secret = os.environ.get(f"{prefix}_API_SECRET", "")
        passphrase = os.environ.get(f"{prefix}_API_PASSPHRASE", "")
        if key and secret:
            return CredentialSet(key, secret, passphrase)
        return None

    def resolve_sync(self, account_id: str, *, env_prefix: str = "") -> CredentialResult:
        store = self._ensure_store()
        if store is None:
            result = CredentialResult(
                CredentialState.SERVICE_UNAVAILABLE, None,
                self._store_error or "no OS credential backend available")
        else:
            try:
                if hasattr(store, "lookup"):
                    result = store.lookup(account_id)  # type: ignore[attr-defined]
                else:
                    creds = store.get(account_id)
                    result = (CredentialResult(CredentialState.OK, creds, "")
                              if creds is not None else
                              CredentialResult(CredentialState.MISSING, None,
                                               "no credential item for account"))
            except Exception as exc:  # noqa: BLE001
                result = CredentialResult(CredentialState.ERROR, None,
                                          f"credential store read failed: {type(exc).__name__}")
        if result.ok:
            return result
        if self.allow_env and env_prefix:
            creds = self._env_creds(account_id, env_prefix)
            if creds is not None:
                return CredentialResult(CredentialState.OK, creds, "env fallback")
        return result

    async def resolve(self, account_id: str, *, env_prefix: str = "") -> CredentialResult:
        """Resolve credentials without blocking the event loop."""
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self.resolve_sync, account_id, env_prefix=env_prefix),
                timeout=self.timeout,
            )
        except asyncio.TimeoutError:
            return CredentialResult(CredentialState.TIMEOUT, None,
                                    "credential lookup timed out")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            return CredentialResult(CredentialState.ERROR, None,
                                    f"credential lookup failed: {type(exc).__name__}")

    def get(self, account_id: str, *, env_prefix: str = "") -> Optional[CredentialSet]:
        result = self.resolve_sync(account_id, env_prefix=env_prefix)
        return result.credentials if result.ok else None

    def set(self, account_id: str, creds: CredentialSet) -> None:
        if not creds.configured:
            raise CredentialError("api key and secret are required")
        store = self._ensure_store()
        if store is None:
            raise CredentialError(self._store_error or "no OS credential backend available")
        store.set(account_id, creds)

    def delete(self, account_id: str) -> None:
        store = self._ensure_store()
        if store is None:
            raise CredentialError(self._store_error or "no OS credential backend available")
        store.delete(account_id)

    def status(self) -> dict:
        store = self.store
        reason = getattr(store, "reason", "") if store is not None else self._store_error
        if store is None:
            return {"backend": "unavailable", "available": False,
                    "env_fallback": self.allow_env, "detail": reason}
        return {"backend": getattr(store, "name", type(store).__name__),
                "available": True,
                "env_fallback": self.allow_env,
                "detail": reason}
