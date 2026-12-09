"""Account lifecycle state, independent from the account trading mode.

Account mode (paper / demo / readonly / live) says *what* the account is.
Lifecycle status says *whether it can be used right now*.  Keeping them
separate prevents "credentials readable" or "exchange connected" from being
mistaken for "trading allowed".
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Optional


class AccountStatus:
    WAITING_CREDENTIALS = "WAITING_CREDENTIALS"
    KEYRING_LOCKED = "KEYRING_LOCKED"
    CREDENTIALS_MISSING = "CREDENTIALS_MISSING"
    CREDENTIAL_ERROR = "CREDENTIAL_ERROR"
    INITIALIZING = "INITIALIZING"
    CONNECTING = "CONNECTING"
    SYNCING = "SYNCING"
    READY = "READY"
    DEGRADED = "DEGRADED"
    AUTH_FAILED = "AUTH_FAILED"
    DISCONNECTED = "DISCONNECTED"
    DISABLED = "DISABLED"


TERMINAL_STATUSES = {AccountStatus.READY, AccountStatus.DISABLED}
# Retry slowly for states that need a user fix instead of hammering the keyring.
SLOW_RETRY_STATUSES = {
    AccountStatus.CREDENTIALS_MISSING,
    AccountStatus.CREDENTIAL_ERROR,
    AccountStatus.AUTH_FAILED,
}


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class AccountState:
    account_id: str
    exchange: str
    mode: str
    read_only: bool = False
    status: str = AccountStatus.WAITING_CREDENTIALS
    credential_status: str = "UNKNOWN"
    connection_status: str = "unknown"
    sync_status: str = "pending"
    trading_enabled: bool = False
    capabilities: dict[str, Any] = field(default_factory=dict)
    last_error_code: str = ""
    last_error: str = ""
    last_success_at: Optional[int] = None
    next_retry_at: Optional[int] = None
    attempts: int = 0
    updated_at: int = field(default_factory=_now_ms)

    def touch(self, **changes: Any) -> "AccountState":
        for key, value in changes.items():
            setattr(self, key, value)
        self.updated_at = _now_ms()
        return self

    @property
    def ready(self) -> bool:
        return self.status == AccountStatus.READY

    @property
    def usable(self) -> bool:
        """Data can be shown and (for non-read-only) trading may be allowed."""
        return self.status in (AccountStatus.READY, AccountStatus.DEGRADED)

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "exchange": self.exchange,
            "mode": self.mode,
            "read_only": self.read_only,
            "status": self.status,
            "credential_status": self.credential_status,
            "connection_status": self.connection_status,
            "sync_status": self.sync_status,
            "trading_enabled": bool(self.trading_enabled),
            "capabilities": dict(self.capabilities),
            "last_error_code": self.last_error_code or None,
            "last_error": self.last_error or None,
            "last_success_at": self.last_success_at,
            "next_retry_at": self.next_retry_at,
            "attempts": self.attempts,
            "updated_at": self.updated_at,
        }
