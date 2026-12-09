"""Asynchronous account initialization and credential recovery.

The backend may start before the OS keyring is unlocked (common on NixOS when a
systemd user service starts at login).  Blocking startup on the keyring would
freeze the whole application, so exchange accounts are recovered in the
background with jittered exponential backoff.

Only one recovery task and one initialization lock exist per account.  A manual
"reconnect" reuses the same path, so it cannot race with the automatic loop.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Optional

from .account_state import AccountState, AccountStatus, SLOW_RETRY_STATUSES

log = logging.getLogger(__name__)

# 2s, 5s, 10s, 30s, 60s, then 60s forever for recoverable failures.
DEFAULT_BACKOFF = (2.0, 5.0, 10.0, 30.0, 60.0)
SLOW_INTERVAL = 60.0
JITTER = 0.2


def _jitter(seconds: float) -> float:
    spread = max(0.0, seconds * JITTER)
    return max(0.1, seconds + random.uniform(-spread, spread))


class AccountRecoveryManager:
    def __init__(self, service, *, backoff: tuple[float, ...] = DEFAULT_BACKOFF) -> None:
        self.service = service
        self.backoff = tuple(backoff) or DEFAULT_BACKOFF
        self._tasks: dict[str, asyncio.Task] = {}
        self._stopped = asyncio.Event()
        self._started = False

    def _configured(self) -> list[str]:
        return list(self.service.configured_account_ids())

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._stopped.clear()
        for account_id in self._configured():
            state = self.service.account_state(account_id)
            if state is None or state.status in (AccountStatus.READY, AccountStatus.DISABLED):
                continue
            if self.service.is_account_disabled(account_id):
                continue
            self.schedule(account_id, immediate=True)

    async def stop(self) -> None:
        self._stopped.set()
        tasks = list(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._started = False

    def schedule(self, account_id: str, *, immediate: bool = False) -> None:
        if self._stopped.is_set():
            return
        existing = self._tasks.get(account_id)
        if existing is not None and not existing.done():
            return
        task = asyncio.create_task(
            self._loop(account_id, immediate=immediate),
            name=f"trading-recovery-{account_id}",
        )
        self._tasks[account_id] = task

        def _cleanup(_task: asyncio.Task, aid: str = account_id) -> None:
            current = self._tasks.get(aid)
            if current is _task:
                self._tasks.pop(aid, None)

        task.add_done_callback(_cleanup)

    def cancel(self, account_id: str) -> None:
        task = self._tasks.pop(account_id, None)
        if task is not None and not task.done():
            task.cancel()

    async def reconnect(self, account_id: str) -> Optional[AccountState]:
        """Run one recovery attempt now, reusing the per-account lock.

        The background loop is cancelled first so a sleeping retry cannot
        overwrite the state produced by this manual attempt.  If the attempt
        fails, the background loop resumes automatically.
        """
        self.cancel(account_id)
        state = await self.service.recover_account(account_id)
        if (state is not None
                and state.status not in (AccountStatus.READY,
                                         AccountStatus.DEGRADED,
                                         AccountStatus.DISABLED)):
            self.schedule(account_id, immediate=False)
        return state

    async def _loop(self, account_id: str, *, immediate: bool) -> None:
        attempt = 0
        if not immediate:
            await self._sleep(_jitter(self.backoff[0]))
        while not self._stopped.is_set():
            try:
                state = await self.service.recover_account(account_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - recovery must never die
                log.warning("[%s] account recovery attempt failed: %s",
                            account_id, type(exc).__name__)
                state = self.service.account_state(account_id)
                if state is not None:
                    state.touch(status=AccountStatus.DISCONNECTED,
                                last_error_code="RECOVERY_EXCEPTION",
                                last_error=f"{type(exc).__name__}: {exc}")
            if state is None:
                return
            if state.status in (AccountStatus.READY, AccountStatus.DEGRADED,
                                AccountStatus.DISABLED):
                return
            if self._stopped.is_set():
                return
            if state.status in SLOW_RETRY_STATUSES:
                delay = SLOW_INTERVAL
            else:
                delay = self.backoff[min(attempt, len(self.backoff) - 1)]
            attempt += 1
            state.next_retry_at = int(time.time() * 1000) + int(delay * 1000)
            await self._sleep(_jitter(delay))

    async def _sleep(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._stopped.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            return

    def status(self) -> dict:
        return {
            "started": self._started,
            "accounts": {
                aid: {"running": not task.done()}
                for aid, task in self._tasks.items()
            },
        }
