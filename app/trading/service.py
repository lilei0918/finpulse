"""Trading service facade: adapters + OMS + risk + repository."""
from __future__ import annotations

import asyncio
import inspect
import csv
import io
import json
import logging
import os
import time
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from ..paths import data_dir, env, portable_expected, portable_missing
from .account_state import AccountState, AccountStatus
from .adapters.ccxt_adapter import CcxtAdapter, positions_from_ccxt
from .adapters.paper import PaperAdapter
from .capabilities import capabilities_for
from .credentials import CredentialManager, CredentialResult, CredentialSet
from .recovery import DEFAULT_BACKOFF, AccountRecoveryManager
from .liquidation import (estimate_cross_liquidation,
                           estimate_cross_portfolio_shock,
                           estimate_isolated_liquidation, pick_tier)
from .margin import aggregate_maintenance, margin_ratio
from .events import EventBus
from .models import (Fill, OrderIntent, OrderState, OrderStatus, OrderType, MarginMode,
                     PositionSide, Side, TimeInForce, dec)
from .oms import OrderManager
from .reconciliation import ReconciliationEngine
from .streams import PrivateOrderStream
from .repository import TradingRepository
from .risk import max_affordable_qty, RiskContext, RiskEngine, RiskLimits
from .stats import closed_legs, max_drawdown, realized_pnl

log = logging.getLogger(__name__)

# 私有流静默多久算「可能已死」：仓位无变化时 OKX 本来就不推消息，所以阈值给足。
PRIVATE_SILENCE_MS = 5 * 60 * 1000
# 对账超过 2 个周期没跑成功（默认 30s 一次），说明 REST 兜底也没了。
RECONCILE_STALE_MS = 2 * 60 * 1000


class TradingServiceError(RuntimeError):
    pass


def _is_definitive_rejection(message: str) -> bool:
    """交易所是否明确拒绝了这笔条件单（而不是"未知是否成功"）。"""
    text = (message or "").lower()
    if not text:
        return False
    if "timeout" in text or "timed out" in text or "connection" in text:
        return False
    return ("scode" in text or "okx {" in text or "invalidorder" in text
            or "rejected" in text or "insufficient" in text)


def _trading_db_path() -> Path:
    """交易库路径。

    默认 `data_dir()/trading.db`。允许 `FINPULSE_TRADING_DB` 单独覆盖，
    原因是 data_dir 可能指向 Windows 共享盘（NTFS）：SQLite 的 WAL 依赖
    共享内存，ntfs3 的 POSIX 锁是模拟的，双系统同时访问会静默损坏。
    用户配置（JSON）可以共享，交易库必须留在本地文件系统。
    """
    override = os.environ.get("FINPULSE_TRADING_DB")
    if override:
        return Path(override).expanduser()
    return data_dir() / "trading.db"


class TradingService:
    def __init__(self, repo: Optional[TradingRepository] = None,
                 limits: Optional[RiskLimits] = None, price_provider=None, *,
                 adapter_factory=None, credential_manager=None,
                 recovery_backoff=None, stream_factory=None) -> None:
        self.repo = repo or TradingRepository(_trading_db_path())
        # 交易库身份：下单去重、对账基线、成交统计都在这一个文件里。静默换库比
        # 「没有数据」更危险（看起来一切正常，其实换了一本账），所以把它算成
        # 一等状态，并在不允许开仓时明确说明原因。
        self.storage = self._storage_identity(self.repo)
        self.limits = limits or RiskLimits(
            max_order_notional=Decimal(env("TRADING_MAX_ORDER_NOTIONAL", "1000")),
            max_position_notional=Decimal(env("TRADING_MAX_POSITION_NOTIONAL", "5000")),
            max_leverage=Decimal(env("TRADING_MAX_LEVERAGE", "30")),
            max_open_orders=int(env("TRADING_MAX_OPEN_ORDERS", "20")),
            max_positions=int(env("TRADING_MAX_POSITIONS", "5")),
            max_daily_loss=Decimal(env("TRADING_MAX_DAILY_LOSS", "500")),
            max_daily_loss_pct=Decimal(env("TRADING_MAX_DAILY_LOSS_PCT", "0.20")),
            max_margin_usage=Decimal(env("TRADING_MAX_MARGIN_USAGE", "0.8")),
            emergency_stop=env("TRADING_EMERGENCY_STOP", "0") in ("1", "true", "yes"),
        )
        stored_stop = self.repo.get_meta("emergency_stop")
        if stored_stop in ("0", "1"):
            self.limits.emergency_stop = stored_stop == "1"
        self.risk = RiskEngine(self.limits)
        self.price_provider = price_provider
        self.bus = EventBus()
        self.adapters: dict[str, CcxtAdapter] = {}
        self._public_adapters: dict[str, CcxtAdapter] = {}
        # 并发下单占位：(account, 内容指纹) → 占位时间(monotonic)。
        # 必须在**风控/对账之前**占位：这些步骤要几秒，等它们跑完再查库，
        # 双击的两笔都已经在路上了（实测两笔并发全部成交）。
        self._snapshot_cache: dict[tuple[str, str], tuple[float, object]] = {}
        self._intent_slots: dict[tuple[str, str], float] = {}
        self._intent_lock = asyncio.Lock()
        self.reconciler: Optional[ReconciliationEngine] = None
        self.credentials: Optional[CredentialManager] = credential_manager
        if self.credentials is None:
            try:
                self.credentials = CredentialManager()
            except Exception as exc:  # noqa: BLE001 - env fallback may still exist
                log.warning("OS credential backend unavailable: %s", exc)
                self.credentials = None
        self._adapter_factory = adapter_factory or self._make_adapter
        self._stream_factory = stream_factory or PrivateOrderStream
        self.account_states: dict[str, AccountState] = {}
        self._account_locks: dict[str, asyncio.Lock] = {}
        self._configured: dict[str, dict] = {}
        self._disabled: set[str] = set()
        self._deleted: set[str] = set()
        self._load_configured_accounts()
        self.recovery = AccountRecoveryManager(
            self, backoff=tuple(recovery_backoff or DEFAULT_BACKOFF))
        self.streams: dict[str, PrivateOrderStream] = {}
        self._paper_task: Optional[asyncio.Task] = None
        self._conditional_task: Optional[asyncio.Task] = None
        self._started = False
        #: 已经尝试过挂保护单的订单（每笔只试一次，失败不无限重试）
        self._protection_attempted: set[str] = set()

    @staticmethod
    def _make_adapter(account_id: str, exchange: str, mode: str,
                      credentials: dict) -> CcxtAdapter:
        return CcxtAdapter(account_id, exchange, mode=mode,
                           credentials=credentials)

    @staticmethod
    def _storage_identity(repo) -> dict:
        """交易库身份：路径、是否可写、便携目录是否按预期挂载。

        便携目录（`FINPULSE_PORTABLE_DIR`，常见于外置盘）在未挂载时会静默回退到
        本地目录。对自选/资讯无所谓，但对交易库是**换了一本账**：订单历史、
        client_order_id 去重记录、对账基线全部不同。所以这里显式降级并可查询。
        """
        path = getattr(repo, "path", None)
        db_path = str(path) if path is not None else ":memory:"
        expected = portable_expected()
        missing = portable_missing()
        writable = True
        if db_path != ":memory:":
            try:
                target = Path(db_path)
                writable = target.parent.exists() and os.access(target.parent, os.W_OK) \
                    and (not target.exists() or os.access(target, os.W_OK))
            except OSError:
                writable = False
        reason = ""
        if missing:
            reason = (f"配置了便携数据目录 {expected} 但当前不可用（未挂载或缺 marker）；"
                      f"交易库实际是 {db_path}，与上一次运行不是同一本账")
        elif not writable:
            reason = f"交易库不可写：{db_path}"
        return {
            "db_path": db_path,
            "data_dir": str(data_dir()),
            "portable_expected": str(expected) if expected is not None else None,
            "portable_active": not missing,
            "writable": writable,
            "degraded": bool(missing or not writable),
            "reason": reason,
        }

    # ------------------------------------------------------------ accounts
    @staticmethod
    def _default_account_specs(price_provider=None) -> list[dict]:
        specs: list[dict] = []
        if (price_provider is not None
                and env("TRADING_PAPER", "1").lower() not in ("0", "false", "no", "off")):
            specs.append({"account_id": "paper", "exchange": "paper",
                          "mode": "paper", "label": "paper"})
        okx_mode = env("TRADING_OKX_MODE", "demo").lower()
        specs.append({"account_id": "okx-demo", "exchange": "okx",
                      "mode": okx_mode, "label": "okx-demo"})
        # 默认走币安 Demo Mode（用户要求 OMS 启动即模拟交易）。
        # demo 与 testnet 是两个不同环境，账户 id 必须区分，否则状态会串。
        binance_mode = env("TRADING_BINANCE_MODE", "demo").lower()
        binance_account = {
            "demo": "binance-demo",
            "testnet": "binance-testnet",
        }.get(binance_mode, "binance-readonly")
        specs.append({"account_id": binance_account, "exchange": "binance",
                      "mode": binance_mode, "label": binance_account})
        return specs

    def _load_configured_accounts(self) -> None:
        """Load configured accounts from the DB and seed the env defaults.

        A configured account stays visible even when its credentials cannot be
        read yet.  Accounts marked ``metadata.disabled`` are never recovered.
        """
        for row in self.repo.list_accounts():
            metadata = row.get("metadata_json") or {}
            if isinstance(metadata, str):
                try:
                    metadata = json.loads(metadata)
                except ValueError:
                    metadata = {}
            account_id = str(row.get("account_id") or "")
            if not account_id:
                continue
            self._configured[account_id] = {
                "account_id": account_id,
                "exchange": str(row.get("exchange") or ""),
                "mode": str(row.get("mode") or "readonly"),
                "label": str(row.get("label") or account_id),
            }
            if isinstance(metadata, dict) and metadata.get("disabled"):
                self._disabled.add(account_id)
            if isinstance(metadata, dict) and metadata.get("deleted"):
                self._deleted.add(account_id)
                self._disabled.add(account_id)
                self._configured.pop(account_id, None)
                continue
            self._ensure_state(account_id)
        for spec in self._default_account_specs(self.price_provider):
            account_id = spec["account_id"]
            if (account_id in self._configured or account_id in self._disabled
                    or account_id in self._deleted):
                continue
            self._configured[account_id] = dict(spec)
            self.repo.save_account(account_id, spec["exchange"],
                                   label=spec["label"], mode=spec["mode"],
                                   metadata={"configured": True})
            self._ensure_state(account_id)
        for account_id in self._configured:
            if account_id in self._disabled:
                state = self._ensure_state(account_id)
                state.touch(status=AccountStatus.DISABLED, trading_enabled=False,
                            credential_status="DISABLED")

    def _ensure_state(self, account_id: str) -> Optional[AccountState]:
        existing = self.account_states.get(account_id)
        if existing is not None:
            return existing
        spec = self._configured.get(account_id)
        if spec is None:
            return None
        state = AccountState(
            account_id=account_id,
            exchange=str(spec.get("exchange") or ""),
            mode=str(spec.get("mode") or "readonly"),
            read_only=str(spec.get("mode") or "readonly") not in ("demo", "testnet", "paper"),
            status=(AccountStatus.DISABLED if account_id in self._disabled
                    else AccountStatus.WAITING_CREDENTIALS),
            credential_status="UNKNOWN",
            capabilities=capabilities_for(str(spec.get("exchange") or ""),
                                          str(spec.get("mode") or "readonly")),
        )
        self.account_states[account_id] = state
        return state

    def configured_account_ids(self) -> list[str]:
        return list(self._configured.keys())

    def account_state(self, account_id: str) -> Optional[AccountState]:
        return self.account_states.get(account_id)

    def is_account_disabled(self, account_id: str) -> bool:
        return account_id in self._disabled

    def register_adapter(self, adapter: CcxtAdapter) -> None:
        """Register an already-initialized adapter (paper and tests)."""
        account_id = adapter.account_id
        self.adapters[account_id] = adapter
        self._configured[account_id] = {
            "account_id": account_id,
            "exchange": adapter.exchange,
            "mode": adapter.mode,
            "label": account_id,
        }
        self._disabled.discard(account_id)
        self.repo.save_account(account_id, adapter.exchange,
                               label=account_id, mode=adapter.mode)
        state = self._ensure_state(account_id)
        if state is not None:
            state.touch(
                status=AccountStatus.READY,
                credential_status="NOT_REQUIRED" if isinstance(adapter, PaperAdapter) else "OK",
                connection_status="connected",
                sync_status="ready",
                read_only=bool(getattr(adapter, "read_only", False)),
                trading_enabled=not bool(getattr(adapter, "read_only", False)),
                last_success_at=int(time.time() * 1000),
                next_retry_at=None,
                last_error_code="",
                last_error="",
            )
            state.capabilities = self._capabilities_for(state)

    @classmethod
    def from_env(cls, price_provider=None, **kwargs) -> "TradingService":
        svc = cls(price_provider=price_provider, **kwargs)
        if (price_provider is not None
                and not svc.is_account_disabled("paper")
                and env("TRADING_PAPER", "1").lower() not in ("0", "false", "no", "off")):
            svc.register_adapter(PaperAdapter(
                svc.repo, price_provider,
                initial_balance=Decimal(env("TRADING_PAPER_BALANCE", "100000")),
            ))
        # Exchange adapters are created asynchronously by AccountRecoveryManager.
        # Never block startup on the OS keyring: it may still be locked.
        return svc

    # ---------------------------------------------------- account lifecycle
    @staticmethod
    def _env_prefix(exchange: str, account_id: str = "") -> str:
        """凭据环境变量前缀。

        模拟盘与实盘必须是两套 key（币安 Demo 的 key 在 demo.binance.com 单独创建），
        只按交易所取前缀会让两者互相覆盖——用错环境下单是灾难级事故。
        """
        if account_id == "binance-demo":
            return "BINANCE_DEMO"
        if account_id == "binance-testnet":
            return "BINANCE_TESTNET"
        return {"okx": "OKX", "binance": "BINANCE",
                "binanceusdm": "BINANCE"}.get(exchange, "")

    def _capabilities_for(self, state: AccountState) -> dict:
        cap = capabilities_for(state.exchange, state.mode)
        usable = state.status in (AccountStatus.READY, AccountStatus.DEGRADED)
        read_only = state.read_only or not usable
        for key in ("rest_order", "edit_order", "cancel_all", "batch_order"):
            cap[key] = bool(cap.get(key)) and not read_only
        cap["native_trigger"] = bool(cap.get("native_trigger")) and not read_only \
            and bool(state.trading_enabled)
        cap["trading_enabled"] = bool(state.trading_enabled)
        cap["account_status"] = state.status
        cap["mode"] = state.mode
        cap["read_only"] = bool(state.read_only)
        return cap

    def _publish_account(self, state: AccountState) -> None:
        try:
            from .events import TradingEvent
            self.bus.publish(TradingEvent("account.status", state.to_dict()))
        except Exception as exc:  # noqa: BLE001 - events must not break recovery
            log.debug("account event publish failed: %s", exc)

    @staticmethod
    def _looks_like_auth_error(exc: BaseException) -> bool:
        name = type(exc).__name__.lower()
        text = str(exc).lower()
        if "authentication" in name or "permission" in name or "auth" in name:
            return True
        return any(token in text for token in (
            "401", "403", "invalid api", "api key", "apikey", "signature",
            "unauthorized", "forbidden", "passphrase", "invalid key"))

    @staticmethod
    def _credential_status(state: str) -> str:
        mapping = {
            "KEYRING_LOCKED": AccountStatus.KEYRING_LOCKED,
            "SERVICE_UNAVAILABLE": AccountStatus.KEYRING_LOCKED,
            "TOOL_MISSING": AccountStatus.CREDENTIAL_ERROR,
            "TIMEOUT": AccountStatus.KEYRING_LOCKED,
            "ERROR": AccountStatus.CREDENTIAL_ERROR,
            "MISSING": AccountStatus.CREDENTIALS_MISSING,
            "MALFORMED": AccountStatus.CREDENTIAL_ERROR,
        }
        return mapping.get(state, AccountStatus.CREDENTIAL_ERROR)

    async def recover_account(self, account_id: str) -> Optional[AccountState]:
        state = self._ensure_state(account_id)
        if state is None:
            return None
        if self.is_account_disabled(account_id):
            state.touch(status=AccountStatus.DISABLED, trading_enabled=False,
                        credential_status="DISABLED")
            return state
        if account_id in self.adapters and state.status == AccountStatus.READY:
            return state
        lock = self._account_locks.setdefault(account_id, asyncio.Lock())
        async with lock:
            # Another attempt may have completed while we waited.
            if account_id in self.adapters and state.status == AccountStatus.READY:
                return state
            if self.is_account_disabled(account_id):
                state.touch(status=AccountStatus.DISABLED, trading_enabled=False)
                return state
            if state.status == AccountStatus.DEGRADED and account_id in self.adapters:
                # Rebuild the transport; a degraded account must not stay
                # degraded merely because the old adapter is still registered.
                await self.reset_account(account_id)
            state.attempts += 1
            state.touch(status=AccountStatus.INITIALIZING,
                        credential_status=state.credential_status or "UNKNOWN",
                        connection_status="connecting", sync_status="pending",
                        next_retry_at=None, last_error_code="", last_error="")
            self._publish_account(state)
            if self.credentials is None:
                state.touch(status=AccountStatus.CREDENTIAL_ERROR,
                            credential_status="UNAVAILABLE",
                            last_error_code="CREDENTIAL_BACKEND_UNAVAILABLE",
                            last_error="OS credential backend unavailable")
                self._publish_account(state)
                return state
            result: CredentialResult = await self.credentials.resolve(
                account_id, env_prefix=self._env_prefix(state.exchange, account_id))
            state.credential_status = result.state.value
            if not result.ok:
                state.touch(status=self._credential_status(result.state.value),
                            trading_enabled=False,
                            last_error_code=result.state.value,
                            last_error=self._credential_hint(state, result.detail))
                self._publish_account(state)
                return state
            return await self._initialize_account(account_id, result.credentials, state)

    async def _initialize_account(self, account_id: str, creds: CredentialSet,
                                  state: AccountState) -> AccountState:
        adapter = None
        stream = None
        spec = self._configured.get(account_id) or {
            "exchange": state.exchange, "mode": state.mode}
        try:
            state.touch(status=AccountStatus.CONNECTING,
                        connection_status="connecting", sync_status="pending")
            self._publish_account(state)
            adapter = self._adapter_factory(
                account_id, str(spec.get("exchange") or state.exchange),
                str(spec.get("mode") or state.mode), creds.to_dict())
            await asyncio.wait_for(adapter.load_markets(), timeout=30)
            permissions: dict = {}
            if hasattr(adapter, "fetch_permissions"):
                try:
                    permissions = await asyncio.wait_for(
                        adapter.fetch_permissions(), timeout=15) or {}
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    if self._looks_like_auth_error(exc):
                        raise
                    permissions = {}
            perm_error = str(permissions.get("error") or "")
            if perm_error and self._looks_like_auth_error(RuntimeError(perm_error)):
                raise RuntimeError(perm_error)
            # Must be evaluated after fetch_permissions(): _trade_permission is
            # only known once the exchange permission payload has been parsed.
            read_only = bool(getattr(adapter, "read_only", False))

            state.touch(status=AccountStatus.SYNCING, sync_status="syncing")
            self._publish_account(state)
            snapshot = await asyncio.wait_for(adapter.fetch_account(), timeout=30)
            self.repo.record_balance(snapshot)
            self.repo.save_positions(account_id, adapter.exchange, snapshot.positions)
            # Make the adapter visible to reconciliation/native conditional sync,
            # but keep orders blocked: _adapter rejects non-READY states.
            self.adapters[account_id] = adapter
            try:
                reconciler = self.reconciler or ReconciliationEngine(
                    self.repo, self.adapters, self.risk, self.bus, interval_s=30)
                await asyncio.wait_for(reconciler.reconcile_account(account_id),
                                       timeout=45)
            except Exception as exc:  # noqa: BLE001
                if self._looks_like_auth_error(exc):
                    raise
                # Reconciliation is a prerequisite for new risk: never mark
                # the account READY (and trading) on a partial snapshot.
                log.warning("[%s] initial reconcile failed: %s", account_id, exc)
                raise RuntimeError(
                    f"initial reconciliation failed: {type(exc).__name__}") from exc
            try:
                await asyncio.wait_for(
                    self._sync_fills_adapter(account_id, adapter, limit=50),
                    timeout=45)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                if self._looks_like_auth_error(exc):
                    raise
                log.debug("[%s] initial fill sync failed: %s", account_id, exc)
            native_ok = True
            native_error = ""
            try:
                await asyncio.wait_for(self.sync_native_conditionals(), timeout=45)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                native_ok = False
                native_error = type(exc).__name__
                log.warning("[%s] native conditional sync failed: %s", account_id, exc)

            ws_ok = True
            ws_error = ""
            # Read-only accounts do not need a private trading stream.  REST
            # reconciliation is sufficient and avoids a permanent DEGRADED
            # state for accounts whose keys intentionally lack futures perms.
            if (not read_only
                    and env("TRADING_PRIVATE_WS", "1").lower() not in ("0", "false", "no", "off")):
                try:
                    stream = self._stream_factory(adapter, self._on_private_order,
                                                  self._on_private_positions)
                    await asyncio.wait_for(stream.start(), timeout=20)
                    wait_ready = getattr(stream, "wait_ready", None)
                    if wait_ready is not None:
                        received = await wait_ready(timeout=10.0)
                        if not received:
                            ws_ok = False
                            ws_error = "private stream started but no data received in 10s"
                    self.streams[account_id] = stream
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    ws_ok = False
                    ws_error = f"{type(exc).__name__}: {exc}"
                    log.warning("[%s] private stream init failed: %s",
                                account_id, exc)

            no_futures = (permissions.get("enableFutures") is False
                          and state.mode not in ("readonly",))
            permission_ok = read_only or not perm_error
            healthy = permission_ok and native_ok and (ws_ok or read_only)
            trading_enabled = ((not read_only) and not no_futures
                               and permission_ok and native_ok and ws_ok)
            if not permission_ok:
                error_code, error_text = "PERMISSIONS_UNKNOWN", perm_error
            elif not ws_ok:
                error_code, error_text = "PRIVATE_WS_FAILED", ws_error
            elif not native_ok:
                error_code = "NATIVE_SYNC_FAILED"
                error_text = f"native conditional sync failed: {native_error}"
            else:
                error_code, error_text = "", ""
            state.touch(
                status=AccountStatus.READY if healthy else AccountStatus.DEGRADED,
                credential_status="OK",
                connection_status=("rest-only" if read_only
                                   else "connected" if ws_ok else "degraded"),
                sync_status="ready" if native_ok else "partial",
                read_only=read_only,
                trading_enabled=trading_enabled,
                last_success_at=int(time.time() * 1000),
                next_retry_at=None,
                last_error_code=error_code,
                last_error=error_text,
            )
            state.capabilities = self._capabilities_for(state)
            self.repo.record_audit("trading.account.ready", target=account_id,
                                   detail="account initialized",
                                   payload={"status": state.status,
                                            "trading_enabled": trading_enabled})
            self._publish_account(state)
            return state
        except asyncio.CancelledError:
            await self._rollback_account(account_id, adapter, stream)
            raise
        except Exception as exc:  # noqa: BLE001
            await self._rollback_account(account_id, adapter, stream)
            auth = self._looks_like_auth_error(exc)
            log.warning("[%s] account init failed: %s%s", account_id,
                        type(exc).__name__, " (auth)" if auth else "")
            state.touch(
                status=AccountStatus.AUTH_FAILED if auth else AccountStatus.DISCONNECTED,
                trading_enabled=False,
                connection_status="auth_failed" if auth else "disconnected",
                sync_status="failed",
                last_error_code="AUTH_FAILED" if auth else "INIT_FAILED",
                # Never echo raw exchange errors on auth failures: they may
                # contain account identifiers.  The code is enough for the UI.
                last_error=("authentication failed; check API key permissions"
                            if auth else f"{type(exc).__name__}: {exc}"),
            )
            state.capabilities = self._capabilities_for(state)
            self.repo.record_audit(
                "trading.account.init_failed", target=account_id,
                detail="auth failed" if auth else "initialization failed",
                payload={"error": type(exc).__name__})
            self._publish_account(state)
            return state

    async def _rollback_account(self, account_id: str, adapter, stream) -> None:
        if stream is not None:
            try:
                await stream.stop()
            except Exception:  # noqa: BLE001
                pass
        if self.streams.get(account_id) is stream:
            self.streams.pop(account_id, None)
        if adapter is not None:
            if self.adapters.get(account_id) is adapter:
                self.adapters.pop(account_id, None)
            close = getattr(adapter, "close", None)
            if close is not None:
                try:
                    await close()
                except Exception:  # noqa: BLE001
                    pass

    async def reset_account(self, account_id: str) -> None:
        """Tear down adapter/stream so credentials can be reloaded safely."""
        stream = self.streams.pop(account_id, None)
        if stream is not None:
            try:
                await stream.stop()
            except Exception:  # noqa: BLE001
                pass
        adapter = self.adapters.pop(account_id, None)
        if adapter is not None:
            close = getattr(adapter, "close", None)
            if close is not None:
                try:
                    await close()
                except Exception:  # noqa: BLE001
                    pass
        state = self.account_state(account_id)
        if state is not None:
            state.touch(status=AccountStatus.WAITING_CREDENTIALS,
                        credential_status="UNKNOWN", connection_status="disconnected",
                        sync_status="pending", trading_enabled=False,
                        last_success_at=None, next_retry_at=None)
            state.capabilities = self._capabilities_for(state)

    async def reconnect_account(self, account_id: str, *,
                                wait: bool = True) -> Optional[AccountState]:
        state = self._ensure_state(account_id)
        if state is None:
            raise TradingServiceError(f"unknown account: {account_id}")
        if self.is_account_disabled(account_id):
            return state
        self.recovery.cancel(account_id)
        lock = self._account_locks.setdefault(account_id, asyncio.Lock())
        async with lock:
            await self.reset_account(account_id)
        if not wait:
            # HTTP 端不等待完整初始化（可能数十秒），状态通过事件/轮询回传。
            self.recovery.schedule(account_id, immediate=True)
            return self.account_state(account_id)
        return await self.recovery.reconnect(account_id)

    def _save_account_metadata(self, account_id: str, **updates: Any) -> None:
        rows = [r for r in self.repo.list_accounts() if r.get("account_id") == account_id]
        if not rows:
            return
        row = rows[0]
        metadata = row.get("metadata_json") or {}
        if isinstance(metadata, str):
            try:
                metadata = json.loads(metadata)
            except ValueError:
                metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        metadata.update(updates)
        self.repo.save_account(account_id, str(row.get("exchange") or ""),
                               label=str(row.get("label") or account_id),
                               mode=str(row.get("mode") or "readonly"),
                               metadata=metadata)

    async def disable_account(self, account_id: str) -> Optional[AccountState]:
        self._disabled.add(account_id)
        self._save_account_metadata(account_id, disabled=True)
        self.recovery.cancel(account_id)
        lock = self._account_locks.setdefault(account_id, asyncio.Lock())
        async with lock:
            await self.reset_account(account_id)
        state = self._ensure_state(account_id)
        if state is not None:
            state.touch(status=AccountStatus.DISABLED, trading_enabled=False,
                        credential_status="DISABLED", connection_status="disabled",
                        sync_status="disabled", next_retry_at=None)
            state.capabilities = self._capabilities_for(state)
            self._publish_account(state)
        return state

    async def delete_account(self, account_id: str) -> None:
        self._disabled.add(account_id)
        self._deleted.add(account_id)
        self._save_account_metadata(account_id, disabled=True, deleted=True)
        self.recovery.cancel(account_id)
        lock = self._account_locks.setdefault(account_id, asyncio.Lock())
        async with lock:
            await self.reset_account(account_id)
        self._configured.pop(account_id, None)
        self.account_states.pop(account_id, None)
        self.repo.record_audit("trading.account.delete", target=account_id,
                               detail="account removed from OMS")

    async def enable_account(self, account_id: str) -> Optional[AccountState]:
        self._disabled.discard(account_id)
        self._deleted.discard(account_id)
        self._save_account_metadata(account_id, disabled=False, deleted=False)
        if account_id not in self._configured:
            rows = [r for r in self.repo.list_accounts() if r.get("account_id") == account_id]
            if rows:
                row = rows[0]
                self._configured[account_id] = {
                    "account_id": account_id,
                    "exchange": str(row.get("exchange") or ""),
                    "mode": str(row.get("mode") or "readonly"),
                    "label": str(row.get("label") or account_id),
                }
        state = self._ensure_state(account_id)
        if state is not None:
            state.touch(status=AccountStatus.WAITING_CREDENTIALS,
                        credential_status="UNKNOWN", trading_enabled=False,
                        next_retry_at=None)
            state.capabilities = self._capabilities_for(state)
        self.recovery.schedule(account_id, immediate=True)
        return state

    async def delete_credentials(self, account_id: str) -> None:
        if self.credentials is None:
            raise TradingServiceError("OS credential backend unavailable")
        await asyncio.to_thread(self.credentials.delete, account_id)
        self.recovery.cancel(account_id)
        lock = self._account_locks.setdefault(account_id, asyncio.Lock())
        async with lock:
            await self.reset_account(account_id)
        state = self.account_state(account_id)
        if state is not None:
            state.touch(status=AccountStatus.CREDENTIALS_MISSING,
                        credential_status="MISSING", trading_enabled=False,
                        last_error_code="MISSING",
                        last_error="credentials removed")
            state.capabilities = self._capabilities_for(state)
            self._publish_account(state)
        self.repo.record_audit("trading.credentials.delete", target=account_id)

    async def start(self) -> None:
        if self._started:
            return
        try:
            # Uvicorn reads the unprefixed WEB_CONCURRENCY; also accept the
            # FINPULSE_ prefixed form used by the rest of the project.
            workers = int(os.environ.get("WEB_CONCURRENCY")
                          or env("WEB_CONCURRENCY", "1") or 1)
        except ValueError:
            workers = 1
        if workers > 1:
            # The app is deployed with one uvicorn worker.  Recovery, private
            # streams and the paper matching loop are per-process, so a
            # multi-worker deployment would initialize an account more than
            # once.  Refuse to guess: keep the service disabled rather than
            # risk duplicate orders.
            log.error("交易 V1 需要单 worker 运行，当前 WEB_CONCURRENCY=%s", workers)
            raise TradingServiceError(
                "trading v1 requires a single uvicorn worker (WEB_CONCURRENCY=1)")
        # 启动时把「这次到底在用哪个库」写进日志：事后复盘重复下单/丢单时，
        # 第一个要确认的就是它。降级时用 error 级别，保证不会被日志级别过滤掉。
        if self.storage.get("degraded"):
            log.error("交易库降级：%s | db=%s", self.storage.get("reason"), self.storage["db_path"])
        else:
            log.info("交易库就绪：%s", self.storage["db_path"])
        await self.bus.start()
        self.reconciler = ReconciliationEngine(
            self.repo, self.adapters, self.risk, self.bus, interval_s=30)
        await self.reconciler.start()
        if env("TRADING_PRIVATE_WS", "1").lower() not in ("0", "false", "no", "off"):
            for adapter in self.adapters.values():
                if not isinstance(adapter, CcxtAdapter):
                    continue
                if adapter.account_id in self.streams:
                    continue
                try:
                    stream = self._stream_factory(adapter, self._on_private_order,
                                                  self._on_private_positions)
                    await stream.start()
                    self.streams[adapter.account_id] = stream
                except Exception as exc:  # noqa: BLE001
                    log.warning("private stream %s 启动失败: %s", adapter.account_id, exc)
        if any(isinstance(a, PaperAdapter) for a in self.adapters.values()):
            self._paper_task = asyncio.create_task(self._paper_loop(), name="paper-matching")
        if self.price_provider is not None:
            self._conditional_task = asyncio.create_task(
                self._conditional_loop(), name="conditional-monitor")
        self._started = True
        self.repo.record_audit("trading_service.start", detail="trading v1 started")
        # Non-blocking: exchange accounts recover in the background, so a
        # locked keyring or slow exchange never delays application startup.
        await self.recovery.start()

    async def stop(self) -> None:
        if not self._started:
            return
        await self.recovery.stop()
        for stream in self.streams.values():
            await stream.stop()
        self.streams.clear()
        if self._paper_task is not None:
            self._paper_task.cancel()
            await asyncio.gather(self._paper_task, return_exceptions=True)
            self._paper_task = None
        if self._conditional_task is not None:
            self._conditional_task.cancel()
            await asyncio.gather(self._conditional_task, return_exceptions=True)
            self._conditional_task = None
        if self.reconciler is not None:
            await self.reconciler.stop()
            self.reconciler = None
        await self.bus.stop()
        for adapter in list(self.adapters.values()):
            close = getattr(adapter, "close", None)
            if close is not None:
                try:
                    await close()
                except Exception:  # noqa: BLE001
                    pass
        self.adapters.clear()
        self.repo.close()
        self._started = False

    def audit_log(self, limit: int = 200, action: str = "") -> list[dict]:
        return self.repo.list_audit(limit, action)

    def risk_events(self, account_id: Optional[str] = None,
                    limit: int = 200) -> list[dict]:
        return self.repo.list_risk_events(account_id, limit)

    def _refresh_account_health(self) -> None:
        """Never keep READY when the private stream is down.

        The account may still expose cached REST data, but writes are blocked
        until a reconnect succeeds.
        """
        for account_id, state in self.account_states.items():
            if state.status not in (AccountStatus.READY, AccountStatus.DEGRADED):
                continue
            stream = self.streams.get(account_id)
            if stream is None:
                continue
            if stream.status.get("connected"):
                # A stream that recovered after a transport loss can restore
                # readiness only if the previous loss was the reason for DEGRADED.
                if (state.status == AccountStatus.DEGRADED
                        and state.last_error_code in ("PRIVATE_WS_DOWN", "PRIVATE_WS_SILENT")):
                    state.touch(status=AccountStatus.READY,
                                connection_status="connected",
                                trading_enabled=not state.read_only,
                                last_error_code="", last_error="")
                elif state.status == AccountStatus.READY and self._stream_silent(account_id):
                    # 「连上过」不等于「数据在动」：私有流静默且 REST 对账也停摆时，
                    # 订单/持仓就是两份都靠不住的旧快照。此时禁止开仓，但仍然允许平仓。
                    state.touch(
                        status=AccountStatus.DEGRADED,
                        trading_enabled=False,
                        connection_status="silent",
                        last_error_code="PRIVATE_WS_SILENT",
                        last_error="private stream silent and reconciliation stale",
                    )
                    self.recovery.schedule(account_id)
                continue
            if state.status == AccountStatus.READY:
                state.touch(
                    status=AccountStatus.DEGRADED,
                    trading_enabled=False,
                    connection_status="disconnected",
                    last_error_code="PRIVATE_WS_DOWN",
                    last_error="private stream disconnected; reconnect required",
                )
                self.recovery.schedule(account_id)

    def _stream_silent(self, account_id: str) -> bool:
        """私有流长时间没有任何私有推送，且 REST 对账也没有近期成功记录。

        只看「流静默」会误判：仓位没有变化时 OKX 本来就不会推消息。所以必须
        叠加「对账也停摆」这个条件——那才说明本地账本真的没人更新了。
        """
        stream = self.streams.get(account_id)
        if stream is None or self.reconciler is None:
            return False
        last_msg = int(stream.status.get("last_message_ms") or 0)
        if last_msg <= 0:
            return False
        if time.time() * 1000 - last_msg < PRIVATE_SILENCE_MS:
            return False
        report = self.reconciler.last_report or {}
        last_run = int(report.get("last_run_ts") or 0)
        reconcile_age = (time.time() * 1000 - last_run) if last_run else None
        if reconcile_age is not None and reconcile_age < RECONCILE_STALE_MS:
            return False
        quality = ((report.get("accounts") or {}).get(account_id) or {}).get("quality")
        return quality in (None, "", "error")

    def status(self) -> dict:
        self._refresh_account_health()
        order = {"binance-demo": 0, "paper": 1, "okx-demo": 2,
                 "binance-testnet": 3, "binance-readonly": 3}
        states = sorted(self.account_states.values(),
                        key=lambda s: (order.get(s.account_id, 9), s.account_id))
        accounts = []
        for state in states:
            state.capabilities = self._capabilities_for(state)
            accounts.append(state.to_dict())
        # "enabled" means the OMS is configured; per-account readiness is
        # reported by each account's status/trading_enabled fields.
        enabled = bool(states)
        return {
            "quality": "ok",
            "enabled": enabled,
            "accounts": accounts,
            "risk_limits": self.limits.to_dict(),
            "emergency_stop": self.limits.emergency_stop,
            "repository": self.repo.health(),
            "storage": self.storage,
            "event_bus": self.bus.stats(),
            "reconciliation": self.reconciler.last_report if self.reconciler else None,
            "credentials": self.credentials.status() if self.credentials else
            {"backend": "unavailable", "available": False, "env_fallback": True},
            "streams": {aid: {
                **s.status,
                "last_message_age_s": (
                    None if not s.status.get("last_message_ms")
                    else int((time.time() * 1000 - s.status["last_message_ms"]) / 1000)),
                "silent": (bool(s.status.get("last_message_ms"))
                           and time.time() * 1000 - s.status["last_message_ms"] > PRIVATE_SILENCE_MS),
            } for aid, s in self.streams.items()},
            "recovery": self.recovery.status(),
        }

    @staticmethod
    def _credential_hint(state: AccountState, detail: str) -> str:
        """把"取不到密钥"翻译成能照做的动作。

        原来直接把 `secret-tool exit 1; keyring may be locked` 甩给用户，
        但绝大多数情况只是**还没配**——提示应该给出环境变量名与文档入口。
        """
        prefix = TradingService._env_prefix(state.exchange, state.account_id)
        if not prefix:
            return detail or "缺少 API 凭据"
        names = f"{prefix}_API_KEY / {prefix}_API_SECRET"
        tail = f"（底层错误：{detail}）" if detail else ""
        return (f"未配置密钥：设置 {names}，或在系统密钥环写入账户 "
                f"{state.account_id}；详见 docs/BINANCE-DEMO.md{tail}")

    def _public_adapter(self, account_id: str) -> CcxtAdapter:
        """只读的公开客户端：给"还没配密钥"的账户用。

        盘口/成交/交易规则都是公开接口，不需要签名。账户没就绪就不给看行情，
        会让人在配置密钥前完全看不到价——这不合常理。
        """
        cached = self._public_adapters.get(account_id)
        if cached is not None:
            return cached
        state = self.account_states.get(account_id)
        exchange = getattr(state, "exchange", "") or ""
        if exchange in ("", "paper"):
            raise TradingServiceError(f"no public market data for: {account_id}")
        adapter = CcxtAdapter(account_id, exchange,
                              mode=getattr(state, "mode", "demo"), credentials=None)
        self._public_adapters[account_id] = adapter
        return adapter

    def _adapter(self, account_id: str) -> CcxtAdapter:
        adapter = self.adapters.get(account_id)
        state = self.account_states.get(account_id)
        if adapter is None:
            status = state.status if state is not None else "UNKNOWN"
            raise TradingServiceError(f"account not ready: {account_id} ({status})")
        if state is not None and not state.usable:
            raise TradingServiceError(f"account not ready: {account_id} ({state.status})")
        return adapter

    def _require_trading(self, account_id: str, *, reduce_only: bool = False) -> CcxtAdapter:
        self._refresh_account_health()
        # 数据目录/交易库身份不符时只允许平仓：新开仓会写进另一本账，
        # 回头对账、去重、统计全部对不上。
        if not reduce_only and self.storage.get("degraded"):
            raise TradingServiceError(
                f"trading storage degraded: {self.storage.get('reason') or 'trading db not usable'}")
        adapter = self._adapter(account_id)
        state = self.account_states.get(account_id)
        if state is None:
            raise TradingServiceError(f"account state unavailable: {account_id}")
        if adapter.read_only:
            raise TradingServiceError(f"account is read-only: {account_id}")
        if not reduce_only and not state.trading_enabled:
            raise TradingServiceError(
                f"trading not enabled: {account_id} ({state.status})")
        return adapter

    async def consistency(self, account_id: str) -> dict:
        adapter = self._adapter(account_id)
        local = self.repo.list_orders(
            account_id=account_id,
            statuses=["CREATED", "VALIDATING", "SUBMITTING", "ACKNOWLEDGED", "OPEN",
                      "PARTIALLY_FILLED", "CANCEL_PENDING", "UNKNOWN"], limit=500)
        local_ids = {o.exchange_order_id for o in local if o.exchange_order_id}
        try:
            exchange = await adapter.fetch_open_orders(None)
        except Exception as exc:  # noqa: BLE001
            return {"quality": "error", "account_id": account_id,
                    "error": f"{type(exc).__name__}: {exc}"}
        exchange_ids = {str(o.get("id") or o.get("orderId") or "") for o in exchange}
        exchange_ids.discard("")
        unknown_local = sorted(local_ids - exchange_ids)
        external = sorted(exchange_ids - local_ids)
        return {
            "quality": "ok", "account_id": account_id,
            "local_open": len(local), "exchange_open": len(exchange_ids),
            "local_not_on_exchange": unknown_local,
            "exchange_not_local": external,
            "consistent": not unknown_local and not external,
            "note": "read-only comparison; reconciliation is the resolver",
        }

    async def live_readiness(self) -> dict:
        checks = []
        blockers = []
        checks.append({"name": "live_adapter", "ok": False,
                       "detail": "no live adapter is constructed by TradingService"})
        blockers.append("live adapter not enabled")
        authorized = env("TRADING_LIVE_AUTHORIZED", "0").lower() in (
            "1", "true", "yes", "on")
        checks.append({"name": "explicit_authorization", "ok": authorized,
                       "detail": "TRADING_LIVE_AUTHORIZED"})
        if not authorized:
            blockers.append("explicit live authorization flag missing")
        checks.append({"name": "emergency_stop_off", "ok": not self.limits.emergency_stop,
                       "detail": "emergency stop must be off only after review"})
        if self.limits.emergency_stop:
            blockers.append("emergency stop is on")
        checks.append({"name": "reconciliation", "ok": self.reconciler is not None,
                       "detail": "reconciliation engine"})
        if self.reconciler is None:
            blockers.append("reconciliation not started")
        checks.append({"name": "credentials", "ok": bool(self.credentials),
                       "detail": "OS credential backend"})
        if self.credentials is None:
            blockers.append("credential backend unavailable")
        # Permissions are advisory: live readiness must not be inferred from a key alone.
        for account_id, adapter in self.adapters.items():
            if getattr(adapter, "allow_live", False):
                blockers.append(f"live adapter present: {account_id}")
        return {"quality": "ok", "ready": False, "blockers": blockers,
                "checks": checks,
                "note": "Live order submission is intentionally not implemented; "
                        "this endpoint never enables trading."}

    async def test_credentials(self, account_id: str) -> dict:
        adapter = self._adapter(account_id)
        snapshot = await adapter.fetch_account()
        permissions = await adapter.fetch_permissions() if hasattr(adapter, "fetch_permissions") else {}
        warnings = []
        perm = str(permissions.get("perm") or "")
        if "withdraw" in perm:
            warnings.append("API key has withdraw permission; remove it")
        if permissions.get("enableWithdrawals"):
            warnings.append("API key has withdrawal permission; remove it")
        if permissions.get("enableFutures") is False:
            warnings.append("Binance API key has no futures trading permission")
        if self.credentials is None:
            warnings.append("OS credential backend unavailable; using env fallback")
        return {
            "quality": "ok", "account_id": account_id,
            "exchange": adapter.exchange, "mode": adapter.mode,
            "read_only": adapter.read_only,
            "total_equity": str(snapshot.total_equity),
            "available_balance": str(snapshot.available_balance),
            "permissions": permissions, "warnings": warnings,
        }

    async def portfolio_risk(self, account_id: str) -> dict:
        adapter = self._adapter(account_id)
        snapshot = await adapter.fetch_account()
        await adapter.load_markets()
        positions = []
        tiers: dict[str, list[dict]] = {}
        marks: dict[str, Decimal] = {}
        for pos in snapshot.positions:
            if not pos.symbol:
                continue
            try:
                market = adapter.market(pos.symbol)
                contract = dec(market.get("contractSize") or 1)
            except Exception:  # noqa: BLE001
                contract = Decimal("1")
            qty_base = pos.qty * contract
            mark = pos.mark_price or pos.entry_price
            marks[pos.symbol] = mark
            positions.append({"symbol": pos.symbol, "qty": str(pos.qty),
                              "qty_base": str(qty_base), "mark_price": str(mark)})
            if isinstance(adapter, CcxtAdapter):
                try:
                    tiers[pos.symbol] = await adapter.fetch_position_tiers(
                        pos.symbol, pos.margin_mode.value)
                except Exception:  # noqa: BLE001
                    tiers[pos.symbol] = []
        aggregated = aggregate_maintenance(positions, tiers, marks)
        ratio = margin_ratio(aggregated["maintenance_margin"], snapshot.total_equity)
        by_symbol = {p["symbol"]: p for p in positions}
        total_mm = aggregated["maintenance_margin"]
        for row in aggregated["positions"]:
            pos = by_symbol.get(row["symbol"])
            if pos is None:
                continue
            own = dec(row["maintenance_margin"])
            try:
                estimate = estimate_cross_portfolio_shock(
                    dec(pos["mark_price"]), dec(pos["qty_base"]),
                    snapshot.total_equity, max(Decimal("0"), total_mm - own),
                    dec(row["mmr"]))
                row["liquidation_estimate"] = None if estimate is None else str(estimate)
                row["liquidation_method"] = (
                    "cross-portfolio-shock (other positions held constant; "
                    "fees/funding excluded)")
            except Exception:  # noqa: BLE001
                row["liquidation_estimate"] = None
                row["liquidation_method"] = "unavailable"
        return {
            "quality": "ok" if aggregated["complete"] else "partial",
            "account_id": account_id, "equity": str(snapshot.total_equity),
            "maintenance_margin": str(total_mm),
            "margin_ratio": None if ratio is None else str(ratio),
            "positions": aggregated["positions"],
            "missing": aggregated["missing"],
            "note": "maintenance margin from exchange tiers; fees/funding excluded; "
                    "per-position liquidation is a one-symbol shock estimate",
        }

    async def portfolio(self) -> dict:
        rows = []
        total_equity = Decimal("0")
        available = Decimal("0")
        used = Decimal("0")
        unrealized = Decimal("0")
        for account_id, adapter in self.adapters.items():
            try:
                snapshot = await asyncio.wait_for(adapter.fetch_account(), timeout=20)
                self.repo.record_balance(snapshot)
                self.repo.save_positions(account_id, adapter.exchange, snapshot.positions)
                positions = [self._position_dict(p) for p in snapshot.positions]
                rows.append({
                    "account_id": account_id, "exchange": adapter.exchange,
                    "mode": adapter.mode, "quality": "ok",
                    "total_equity": str(snapshot.total_equity),
                    "wallet_balance": str(snapshot.wallet_balance),
                    "available_balance": str(snapshot.available_balance),
                    "used_margin": str(snapshot.used_margin),
                    "maintenance_margin": str(snapshot.maintenance_margin),
                    "margin_ratio": None if snapshot.margin_ratio is None
                    else str(snapshot.margin_ratio),
                    "unrealized_pnl": str(snapshot.unrealized_pnl),
                    "positions": positions,
                })
                total_equity += snapshot.total_equity
                available += snapshot.available_balance
                used += snapshot.used_margin
                unrealized += snapshot.unrealized_pnl
            except Exception as exc:  # noqa: BLE001
                rows.append({"account_id": account_id, "exchange": adapter.exchange,
                             "mode": adapter.mode, "quality": "error",
                             "error": f"{type(exc).__name__}: {exc}", "positions": []})
        return {
            "quality": "ok" if all(r.get("quality") == "ok" for r in rows) else "partial",
            "ts": int(time.time() * 1000), "accounts": rows,
            "totals": {"total_equity": str(total_equity),
                       "available_balance": str(available),
                       "used_margin": str(used),
                       "unrealized_pnl": str(unrealized),
                       "positions": sum(len(r.get("positions") or []) for r in rows)},
        }

    async def account(self, account_id: str) -> dict:
        adapter = self._adapter(account_id)
        snap = await adapter.fetch_account()
        self.repo.record_balance(snap)
        self.repo.save_positions(account_id, adapter.exchange, snap.positions)
        # 口径透明化：交易所的「账户权益」和我们算的可能不是一个东西，
        # 把来源与组成一起返回，界面才能解释差异，而不是让用户怀疑算错了。
        raw = snap.raw or {}
        equity_detail = None
        if isinstance(raw, dict) and raw.get("data"):
            row = (raw.get("data") or [{}])[0] or {}
            equity_detail = {
                "source": str(raw.get("_equity_source") or ""),
                "totalEq": row.get("totalEq"), "adjEq": row.get("adjEq"),
                "availEq": row.get("availEq"), "uTime": row.get("uTime"),
                "usdt": next(({"eq": d.get("eq"), "cashBal": d.get("cashBal"),
                               "availBal": d.get("availBal"), "eqUsd": d.get("eqUsd")}
                              for d in (row.get("details") or [])
                              if str(d.get("ccy") or "").upper() == "USDT"), None),
            }
        return {"quality": "ok", "account_id": account_id,
                "exchange": adapter.exchange, "mode": adapter.mode,
                "equity_detail": equity_detail,
                "total_equity": str(snap.total_equity),
                "available_balance": str(snap.available_balance),
                "used_margin": str(snap.used_margin),
                "maintenance_margin": str(snap.maintenance_margin),
                "margin_ratio": None if snap.margin_ratio is None else str(snap.margin_ratio),
                "unrealized_pnl": str(snap.unrealized_pnl),
                "positions": [self._position_dict(p) for p in snap.positions]}

    @staticmethod
    def _position_dict(p) -> dict:
        mark = p.mark_price or p.entry_price
        notional = abs(p.qty) * (p.contract_size or Decimal("1")) * mark
        margin = notional / max(Decimal("1"), p.leverage)
        pnl = p.unrealized_pnl
        roe = None
        if pnl is not None and margin > 0:
            roe = pnl / margin
        return {"symbol": p.symbol, "qty": str(p.qty), "entry_price": str(p.entry_price),
                "mark_price": None if p.mark_price is None else str(p.mark_price),
                "contract_size": str(p.contract_size),
                "position_side": p.position_side,
                "leverage": str(p.leverage), "margin_mode": p.margin_mode.value,
                "notional": str(notional), "margin": str(margin),
                "roe": None if roe is None else str(roe),
                "unrealized_pnl": None if p.unrealized_pnl is None else str(p.unrealized_pnl),
                "liquidation_price": None if p.liquidation_price is None else str(p.liquidation_price)}

    async def positions(self, account_id: str) -> list[dict]:
        adapter = self._adapter(account_id)
        rows = await adapter.fetch_positions()
        self.repo.save_positions(account_id, adapter.exchange, rows)
        return [self._position_dict(p) for p in rows]

    async def orders(self, account_id: str, limit: int = 100, *,
                     symbol: Optional[str] = None, since: Optional[int] = None,
                     until: Optional[int] = None) -> list[dict]:
        return [self._order_dict(o) for o in self.repo.list_orders(
            account_id=account_id, limit=limit, symbol=symbol,
            since=since, until=until)]

    @staticmethod
    def _order_dict(order) -> dict:
        return {
            "local_id": order.local_id, "account_id": order.account_id,
            "exchange": order.exchange, "symbol": order.symbol,
            "client_order_id": order.client_order_id,
            "exchange_order_id": order.exchange_order_id,
            "side": order.side.value, "type": order.order_type.value,
            "status": order.status.value, "qty": str(order.qty),
            "price": None if order.price is None else str(order.price),
            "filled_qty": str(order.filled_qty),
            "avg_price": None if order.avg_price is None else str(order.avg_price),
            "leverage": str(order.leverage), "margin_mode": order.margin_mode.value,
            "reduce_only": order.reduce_only,
            "strategy_tag": order.strategy_tag,
            "reason": order.reason,
            "stop_loss": None if order.stop_loss is None else str(order.stop_loss),
            "take_profit": None if order.take_profit is None else str(order.take_profit),
            "created_at": order.created_at, "updated_at": order.updated_at,
        }

    def _parse_intent(self, payload: dict) -> tuple[CcxtAdapter, OrderIntent]:
        account_id = str(payload.get("account_id") or "okx-demo")
        adapter = self._adapter(account_id)
        try:
            side = Side(str(payload.get("side") or "").lower())
            order_type = OrderType(str(payload.get("type") or "limit").lower())
            qty = dec(payload.get("qty"))
            price = dec(payload.get("price")) if payload.get("price") not in (None, "") else None
            leverage = dec(payload.get("leverage") or 1)
            margin_mode = MarginMode(str(payload.get("margin_mode") or "cross"))
            position_side = PositionSide(str(payload.get("position_side") or "both").lower())
            stop_loss = dec(payload.get("stop_loss")) if payload.get("stop_loss") not in (None, "") else None
            take_profit = dec(payload.get("take_profit")) if payload.get("take_profit") not in (None, "") else None
        except ValueError as exc:
            raise TradingServiceError(f"invalid order parameter: {exc}") from exc
        if not payload.get("symbol"):
            raise TradingServiceError("symbol required")
        intent = OrderIntent(
            account_id=account_id, exchange=adapter.exchange,
            symbol=str(payload["symbol"]), side=side, order_type=order_type,
            qty=qty, price=price, leverage=leverage, margin_mode=margin_mode,
            position_side=position_side,
            reduce_only=bool(payload.get("reduce_only", False)),
            time_in_force=TimeInForce(str(payload.get("time_in_force") or "GTC")),
            stop_loss=stop_loss, take_profit=take_profit,
            client_order_id=str(payload.get("client_order_id") or ""),
            strategy_tag=str(payload.get("strategy_tag") or ""),
            reason=str(payload.get("reason") or ""),
        )
        self._require_trading(account_id, reduce_only=intent.reduce_only)
        return adapter, intent

    async def _risk_context(self, adapter: CcxtAdapter, intent: OrderIntent) -> RiskContext:
        # 分段打点：一笔下单要等 5 秒，必须能看出是哪一步慢（历史上这里混着
        # 交易库查询与交易所请求，出问题只能靠猜）。
        _t = {"start": time.monotonic()}
        await adapter.load_markets()
        _t["markets"] = time.monotonic()
        market = adapter.market(intent.symbol)
        if market.get("contract") and not market.get("contractSize"):
            raise TradingServiceError("contract size unavailable")
        intent.metadata["contract_size"] = str(market.get("contractSize") or 1)
        account = await self._account_snapshot(adapter)
        _t["snapshot"] = time.monotonic()
        positions = account.positions
        # 尽量带 symbol：币安不支持"查全部挂单"，不带会走异常路径。
        # 适配器签名可能没有这个参数（测试替身/旧实现），按签名自适应。
        try:
            params = inspect.signature(adapter.fetch_open_orders).parameters
            accepts_symbol = len([p for p in params.values()
                                  if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD,
                                                p.VAR_POSITIONAL)]) >= 2
        except (TypeError, ValueError):
            accepts_symbol = False
        open_orders = (await adapter.fetch_open_orders(intent.symbol)
                       if accepts_symbol else await adapter.fetch_open_orders())
        _t["open_orders"] = time.monotonic()
        quote_price = intent.price
        quote_ts = None
        if quote_price is None:
            price_fn = getattr(adapter, "last_price", None)
            ticker = (await price_fn(intent.symbol) if price_fn is not None
                      else await adapter.fetch_ticker(intent.symbol))
            quote_price = dec(ticker.get("last"))
            quote_ts = ticker.get("timestamp")
            if quote_ts is None:
                raise TradingServiceError("quote timestamp unavailable")
        _t["ticker"] = time.monotonic()
        today_start = int((time.time() // 86400) * 86400 * 1000)
        try:
            today_fills = [f for f in self.repo.list_account_fills(
                intent.account_id, limit=5000) if int(f.get("ts") or 0) >= today_start]
            realized_today = sum((leg["pnl"] for leg in closed_legs(today_fills)),
                                 Decimal("0"))
        except Exception as exc:
            raise TradingServiceError("daily risk history unavailable") from exc
        try:
            balances = [b for b in self.repo.list_balances(intent.account_id, limit=5000)
                        if int(b.get("ts") or 0) >= today_start]
            day_start_equity = (dec(balances[0]["total_equity"]) if balances
                                else account.total_equity)
            daily_loss = max(Decimal("0"), day_start_equity - account.total_equity)
        except Exception:  # noqa: BLE001
            daily_loss = Decimal("0")
        _t["db"] = time.monotonic()
        if _t["db"] - _t["start"] > 2.0:
            log.info("风控分段：markets %.2fs / snapshot %.2fs / open_orders %.2fs / "
                     "ticker %.2fs / 本地库 %.2fs",
                     _t["markets"] - _t["start"], _t["snapshot"] - _t["markets"],
                     _t["open_orders"] - _t["snapshot"], _t["ticker"] - _t["open_orders"],
                     _t["db"] - _t["ticker"])
        return RiskContext(account=account, quote_price=quote_price,
                           quote_ts=quote_ts, open_orders=len(open_orders),
                           positions=positions, realized_pnl_today=realized_today,
                           daily_loss=daily_loss)

    async def market_depth(self, account_id: str, symbol: str, limit: int = 15) -> dict:
        try:
            try:
                adapter = self._adapter(account_id)
            except TradingServiceError:
                # 没密钥也能看盘口（公开接口）；下单仍会被 _require_trading 拦住
                adapter = self._public_adapter(account_id)
            await adapter.load_markets()
            # 新上市品种（如 OKX 的 ANTHROPIC-USDT-SWAP）不在进程级市场表里，
            # 先让适配器刷新一次再下结论，避免误报"该账户没有此合约"。
            resolve = getattr(adapter, "resolve_symbol", None)
            if resolve is not None:
                symbol = await resolve(symbol)
            book = await adapter.fetch_order_book(symbol, limit=limit)
            trades = await adapter.fetch_recent_trades(symbol, limit=min(limit, 30))
            market = adapter.market(symbol)
            return {
                "quality": "ok", "account_id": account_id, "symbol": symbol,
                "contract_size": str(market.get("contractSize") or 1),
                "bids": [[str(level[0]), str(level[1])]
                         for level in (book.get("bids") or [])[:limit]],
                "asks": [[str(level[0]), str(level[1])]
                         for level in (book.get("asks") or [])[:limit]],
                "trades": [{"price": str(t.get("price")), "amount": str(t.get("amount")),
                            "side": t.get("side"), "ts": t.get("timestamp")}
                           for t in (trades or [])[:30]],
                "ts": max(int(book.get("timestamp") or 0), int((trades[0] if trades else {}).get("timestamp") or 0)) or None,
            }
        except Exception as exc:  # noqa: BLE001
            return {"quality": "unsupported", "account_id": account_id,
                    "symbol": symbol, "error": f"{type(exc).__name__}: {exc}"}

    async def preview(self, payload: dict) -> dict:
        adapter, intent = self._parse_intent(payload)
        ctx = await self._risk_context(adapter, intent)
        price_for_max = intent.price or ctx.quote_price or intent.reference_price
        decision = self.risk.check(intent, ctx)
        fee_rate = Decimal("0.0005")
        stop_loss_risk = None
        if intent.stop_loss is not None and ctx.quote_price is not None:
            contract_size = dec(intent.metadata.get("contract_size") or 1)
            stop_loss_risk = str(abs(ctx.quote_price - intent.stop_loss)
                                 * intent.qty * contract_size)
        liquidation_price = None
        liquidation_method = ""
        mmr_rate = None
        if (decision.allowed and ctx.quote_price is not None
                and getattr(adapter, "exchange", "") == "okx"):
            try:
                contract_size = dec(intent.metadata.get("contract_size") or 1)
                tiers = await adapter.fetch_position_tiers(
                    intent.symbol, intent.margin_mode.value)
                tier = pick_tier(tiers, intent.qty)
                if tier is not None:
                    mmr_rate = dec(tier.get("mmr"))
                    if intent.margin_mode == MarginMode.ISOLATED:
                        liquidation_price = str(estimate_isolated_liquidation(
                            ctx.quote_price, intent.qty, contract_size, intent.leverage,
                            intent.side.value, mmr_rate))
                        liquidation_method = "isolated-tier-mm-estimate (fees/funding excluded)"
                    elif not ctx.positions:
                        qty_base = intent.qty * contract_size
                        cross = estimate_cross_liquidation(
                            ctx.quote_price, qty_base, ctx.account.total_equity,
                            intent.side.value, mmr_rate)
                        liquidation_price = None if cross is None else str(cross)
                        liquidation_method = ("cross-tier-mm-estimate (one position; "
                                              "fees/funding/other positions excluded)"
                                              if cross is not None
                                              else "no liquidation at this leverage")
                    else:
                        liquidation_method = ("unavailable: cross margin with existing "
                                              "positions requires full portfolio model")
            except Exception as exc:  # noqa: BLE001
                liquidation_method = f"unavailable: {type(exc).__name__}"
        if liquidation_price is None and not liquidation_method:
            liquidation_method = "unavailable: maintenance-margin tier/cross-margin model required"
        # 服务端给出"当前还能开多少张"：前端点百分比时直接用这个数，
        # 而不是拿 30 秒才刷新一次的账户余额自己算（会算出一个必然被拒的张数）。
        contract_size = dec(intent.metadata.get("contract_size") or 1)
        max_qty = (max_affordable_qty(ctx.account.available_balance, price_for_max,
                                      contract_size, intent.leverage, fee_rate)
                   if price_for_max is not None else None)
        return {"quality": "ok", "decision": decision.to_dict(),
                "max_qty": max_qty,
                "symbol": intent.symbol, "side": intent.side.value,
                "qty": str(intent.qty), "price": None if intent.price is None else str(intent.price),
                "quote_price": None if ctx.quote_price is None else str(ctx.quote_price),
                "open_orders": ctx.open_orders,
                "positions": len(ctx.positions),
                "estimated_taker_fee": str(decision.notional * fee_rate),
                "estimated_stop_loss": stop_loss_risk,
                "available_balance": str(ctx.account.available_balance),
                "used_margin": str(ctx.account.used_margin),
                "maintenance_margin": str(ctx.account.maintenance_margin),
                "margin_ratio": None if ctx.account.margin_ratio is None
                else str(ctx.account.margin_ratio),
                "liquidation_price": liquidation_price,
                "liquidation_method": liquidation_method,
                "maintenance_margin_rate": None if mmr_rate is None else str(mmr_rate),
                "realized_pnl_today": str(ctx.realized_pnl_today),
                "daily_loss": str(ctx.daily_loss),
                "max_daily_loss": str(
                    (ctx.account.total_equity * self.limits.max_daily_loss_pct)
                    if self.limits.max_daily_loss_pct > 0 and ctx.account.total_equity > 0
                    else self.limits.max_daily_loss),
                "max_daily_loss_pct": str(self.limits.max_daily_loss_pct)}

    @staticmethod
    def _intent_fingerprint(intent: OrderIntent) -> str:
        return "|".join(str(x) for x in (
            intent.exchange, intent.symbol, intent.side.value,
            intent.order_type.value, intent.qty, intent.price,
            int(intent.reduce_only)))

    async def _claim_intent(self, intent: OrderIntent) -> None:
        """原子占位：同一账户、同一内容在窗口期内只允许一笔在途。

        这是进程内的第一道闸；DB 的 UNIQUE(account_id, client_order_id) 是第二道。
        两道的检查时机都很早，不会因为后面的风控/对账耗时而被绕过。
        """
        try:
            window_s = max(0.0, int(env("TRADING_DUPLICATE_WINDOW_MS", "2000")) / 1000)
        except ValueError:
            window_s = 2.0
        if window_s <= 0:
            return
        key = (intent.account_id, self._intent_fingerprint(intent))
        async with self._intent_lock:
            now = time.monotonic()
            for stale in [k for k, ts in self._intent_slots.items() if now - ts > window_s]:
                self._intent_slots.pop(stale, None)
            if key in self._intent_slots:
                raise TradingServiceError(
                    "duplicate order blocked: 相同的订单刚提交过，"
                    f"{int(window_s * 1000)}ms 内不允许重复下单（如确需，请修改数量或稍后再试）")
            self._intent_slots[key] = now

    async def _release_intent(self, intent: OrderIntent) -> None:
        """释放占位，但**保留时间戳**。

        如果直接删掉，慢单（币安 demo 一笔 3~8s）完成后窗口已过，
        用户在"点了没反应"时再点一次就会真的下两笔。
        这里改成完成后重新计时，往后 2 秒内仍视为重复。
        """
        async with self._intent_lock:
            key = (intent.account_id, self._intent_fingerprint(intent))
            if key in self._intent_slots:
                self._intent_slots[key] = time.monotonic()

    def _check_duplicate(self, intent: OrderIntent) -> None:
        try:
            window_ms = int(env("TRADING_DUPLICATE_WINDOW_MS", "2000"))
        except ValueError:
            window_ms = 2000
        if window_ms <= 0:
            return
        now = int(time.time() * 1000)
        # 必须把**已终态**也算进来：市价单从提交到 FILLED 只要几百毫秒，
        # 只盯"在途"状态等于放行双击 —— 实测第二笔照样成交，直接开双倍仓。
        rows = self.repo.list_orders(account_id=intent.account_id, limit=100)
        for row in rows:
            if now - row.created_at > window_ms:
                continue
            if row.status == OrderStatus.REJECTED:
                # 被拒的不算重复（用户可能改参数后立刻重试）
                continue
            if (row.symbol == intent.symbol and row.side == intent.side
                    and row.order_type == intent.order_type
                    and row.qty == intent.qty and row.price == intent.price
                    and row.reduce_only == intent.reduce_only):
                raise TradingServiceError(
                    "duplicate order blocked: identical order was just submitted "
                    f"({window_ms}ms 内)；如确需再下一笔，请稍候或修改数量")

    async def submit(self, payload: dict) -> dict:
        adapter, intent = self._parse_intent(payload)
        # 先占位再干活：风控/对账要几秒，晚一步就等于放行双击。
        await self._claim_intent(intent)
        try:
            return await self._submit_claimed(adapter, intent)
        finally:
            await self._release_intent(intent)
            # 成交会改变持仓/余额，缓存的快照立即失效——否则紧接着的平仓
            # 会拿着"开仓前"的仓位算可平数量，直接判"数量不符"拒单。
            self._snapshot_cache.pop((adapter.account_id, adapter.exchange), None)

    async def _submit_claimed(self, adapter: CcxtAdapter, intent: OrderIntent) -> dict:
        # 分段计时：下单是用户能直接感知的延迟，慢在哪必须能在日志里看见。
        t0 = time.monotonic()
        ctx = await self._risk_context(adapter, intent)
        t_risk = time.monotonic()
        if self._adapter(intent.account_id) is not adapter:
            raise TradingServiceError("account changed during risk evaluation")
        if not self.repo.get_by_client_id(intent.account_id, intent.client_order_id):
            self._check_duplicate(intent)
        # 交易规则前置校验：精度/最小名义/市价单上限不合法就别发出去，
        # 否则用户只会看到交易所的 -1013 / -4164 英文错误码。
        rule_problems = await self._check_trading_rules(adapter, intent, ctx)
        if rule_problems:
            return self._reject_by_rules(intent, rule_problems)
        t_pre = time.monotonic()
        om = OrderManager(self.repo, adapter, self.risk, self.bus)
        order = await om.submit(intent, ctx)
        total = time.monotonic() - t0
        if total > 2.0:
            log.info("下单耗时 %.2fs（风控前置 %.2fs，发送/确认 %.2fs）%s %s %s",
                     total, t_risk - t0, time.monotonic() - t_risk,
                     intent.account_id, intent.symbol, intent.side.value)
        quality = ("rejected" if order.status == OrderStatus.REJECTED
                   else "unknown" if order.status == OrderStatus.UNKNOWN else "ok")
        return {"quality": quality, "order": self._order_dict(order)}

    async def _account_snapshot(self, adapter):
        """账户快照短缓存（1.5s）。

        风控与提交前后都要读账户，而币安 demo 一次 fetch_account 约 1.3s
        （余额 + 持仓两个请求）。1.5 秒内复用同一份快照，避免同一笔下单重复等两次。
        超过 TTL 一定重新拉，风险判断不能拿旧数据。
        """
        key = (adapter.account_id, adapter.exchange)
        now = time.monotonic()
        cached = self._snapshot_cache.get(key)
        if cached and now - cached[0] <= 1.5:
            return cached[1]
        account = await adapter.fetch_account()
        self._snapshot_cache[key] = (now, account)
        return account

    async def _check_trading_rules(self, adapter, intent, ctx) -> list[str]:
        """按交易所元数据校验订单参数；拿不到规则时放行（不能因元数据缺失拦死交易）。"""
        rules_fn = getattr(adapter, "trading_rules", None)
        if rules_fn is None:
            return []
        try:
            raw = await rules_fn(intent.symbol)
        except Exception:  # noqa: BLE001 - 取不到规则不阻断，交给交易所判定
            return []
        from .rules import TradingRules

        rules = TradingRules(
            symbol=raw.get("symbol") or intent.symbol,
            tick_size=raw.get("tick_size"), step_size=raw.get("step_size"),
            min_qty=raw.get("min_qty"), max_qty=raw.get("max_qty"),
            market_max_qty=raw.get("market_max_qty"),
            min_notional=raw.get("min_notional"),
            price_min=raw.get("price_min"), price_max=raw.get("price_max"),
            contract_size=raw.get("contract_size") or Decimal("1"),
            active=raw.get("active", True),
        )
        reference = None
        try:
            reference = getattr(ctx, "quote_price", None)
        except Exception:  # noqa: BLE001
            reference = None
        return rules.validate(
            qty=intent.qty, price=intent.price,
            order_type=intent.order_type.value, reference_price=reference)

    def _reject_by_rules(self, intent, problems: list[str]) -> dict:
        """规则不通过：落库一条 REJECTED 订单（可审计），不发送请求。"""
        from .models import OrderState

        order = OrderState(
            local_id=f"ord-{uuid.uuid4().hex[:20]}",
            account_id=intent.account_id, exchange=intent.exchange,
            symbol=intent.symbol, client_order_id=intent.ensure_client_id(),
            side=intent.side, order_type=intent.order_type, qty=intent.qty,
            price=intent.price, leverage=intent.leverage,
            margin_mode=intent.margin_mode, reduce_only=intent.reduce_only,
            status=OrderStatus.REJECTED, reason="；".join(problems),
        )
        self.repo.save_order(order)
        self.repo.record_risk_event(intent.account_id, intent.symbol, False,
                                    "trading_rules", "；".join(problems), {})
        return {"quality": "rejected", "order": self._order_dict(order)}

    def capabilities(self) -> list[dict]:
        rows = []
        for state in self.account_states.values():
            state.capabilities = self._capabilities_for(state)
            rows.append(dict(state.capabilities))
        return rows

    async def modify_order(self, account_id: str, local_id: str, payload: dict) -> dict:
        adapter = self._require_trading(account_id)
        order = self.repo.get_order(local_id)
        if order is None or order.account_id != account_id:
            raise TradingServiceError("order not found")
        try:
            price = dec(payload.get("price") or order.price)
            qty = dec(payload.get("qty") or order.qty)
        except ValueError as exc:
            raise TradingServiceError("price/qty must be numeric") from exc
        intent = OrderIntent(
            account_id=account_id, exchange=adapter.exchange, symbol=order.symbol,
            side=order.side, order_type=order.order_type, qty=qty, price=price,
            leverage=order.leverage, margin_mode=order.margin_mode,
            reduce_only=order.reduce_only, time_in_force=order.time_in_force,
            client_order_id=f"modify-{order.local_id}", reason="modify",
        )
        ctx = await self._risk_context(adapter, intent)
        decision = self.risk.check(intent, ctx)
        self.repo.record_risk_event(account_id, order.symbol, decision.allowed,
                                    decision.rule, decision.detail, decision.to_dict())
        if not decision.allowed:
            raise TradingServiceError(f"risk rejected: {decision.detail}")
        om = OrderManager(self.repo, adapter, self.risk, self.bus)
        updated = await om.modify(local_id, price=price, qty=qty)
        return {"quality": "ok", "order": self._order_dict(updated)}

    async def cancel_all(self, account_id: str, symbol: Optional[str] = None) -> dict:
        adapter = self._adapter(account_id)
        rows = []
        try:
            rows = await adapter.cancel_all_orders(symbol)
        except Exception as exc:  # noqa: BLE001 - fall back to per-order cancel
            log.info("exchange cancel_all unsupported, using per-order: %s", exc)
        local_orders = self.repo.list_orders(
            account_id=account_id,
            symbol=symbol, statuses=["ACKNOWLEDGED", "OPEN", "PARTIALLY_FILLED", "CANCEL_PENDING"])
        om = OrderManager(self.repo, adapter, self.risk, self.bus)
        for order in local_orders:
            if order.exchange_order_id:
                try:
                    await om.cancel(order.local_id)
                except Exception as exc:  # noqa: BLE001
                    log.warning("cancel all local %s: %s", order.local_id, exc)
        return {"quality": "ok", "canceled": len(rows or [])}

    async def close_position(self, payload: dict) -> dict:
        account_id = str(payload.get("account_id") or "okx-demo")
        symbol = str(payload.get("symbol") or "")
        adapter = self._adapter(account_id)
        await adapter.load_markets()
        positions = await adapter.fetch_positions()
        requested_side = str(payload.get("position_side") or "").lower()

        def _match(name: str):
            return next((p for p in positions if p.symbol == name
                         and (not requested_side
                              or (p.position_side or "both") == requested_side)), None)

        pos = _match(symbol)
        if pos is None:
            # 用户/接口常按交易所代码平仓（BTCUSDT），而持仓用的是统一符号
            # （BTC/USDT:USDT）。别名解析一次再报"没有持仓"，否则会误以为仓位没了。
            try:
                market = adapter.market(symbol) or {}
                unified = str(market.get("symbol") or "")
                if unified and unified != symbol:
                    pos = _match(unified)
                    if pos is not None:
                        symbol = unified
            except Exception:  # noqa: BLE001 - 解析失败按原样报错
                pass
        if pos is None or pos.qty == 0:
            raise TradingServiceError(
                f"no open position: {symbol}"
                + (f"（当前持仓：{'、'.join(p.symbol for p in positions) or '无'}）" if positions else ""))
        total = abs(pos.qty)
        try:
            fraction = dec(payload.get("fraction", 1))
            explicit = payload.get("qty")
            qty = dec(explicit) if explicit not in (None, "") else total * fraction
        except ValueError as exc:
            raise TradingServiceError("qty/fraction must be numeric") from exc
        if qty <= 0 or qty > total:
            raise TradingServiceError(f"close qty must be in (0,{total}]")
        side = Side.SELL if pos.qty > 0 else Side.BUY
        close_intent = {
            "account_id": account_id, "symbol": symbol, "side": side.value,
            "type": "market", "qty": str(qty), "leverage": str(pos.leverage),
            "margin_mode": pos.margin_mode.value, "reduce_only": True,
            "position_side": pos.position_side,
            "client_order_id": str(payload.get("client_order_id") or ""),
            "reason": "close_position" + ("" if qty == total else " partial"),
        }
        return await self.submit(close_intent)

    async def cancel(self, account_id: str, local_id: str) -> dict:
        adapter = self._adapter(account_id)
        om = OrderManager(self.repo, adapter, self.risk, self.bus)
        order = await om.cancel(local_id)
        return {"quality": "ok", "order": self._order_dict(order)}

    async def _on_private_order(self, account_id: str, raw: dict) -> None:
        exchange_id = str(raw.get("id") or raw.get("orderId") or "")
        if not exchange_id:
            return
        local = self.repo.get_by_exchange_id(account_id, exchange_id)
        adapter = self.adapters.get(account_id)
        if adapter is None:
            return
        if local is not None:
            manager = OrderManager(self.repo, adapter, self.risk, self.bus)
            manager.apply_exchange_order(local, raw, reason="private websocket")
            return
        # An order created outside FinPulse: import via REST reconciliation.
        # The periodic reconciler imports external orders in one account snapshot.

    async def _on_private_positions(self, account_id: str, rows: list[dict]) -> None:
        adapter = self.adapters.get(account_id)
        if adapter is None:
            return
        valid_rows = [row for row in rows if row.get("symbol")
                      and row.get("contracts", row.get("amount")) not in (None, "")]
        positions = positions_from_ccxt(account_id, adapter.exchange, valid_rows)
        self.repo.save_positions(account_id, adapter.exchange, positions,
                                 updated_symbols={row["symbol"] for row in valid_rows})

    def _ensure_external_order(self, account_id: str, trade: dict) -> Optional[str]:
        exchange_id = str(trade.get("order") or "")
        if not exchange_id:
            return None
        local = self.repo.get_by_exchange_id(account_id, exchange_id)
        if local is not None:
            return local.local_id
        adapter = self.adapters.get(account_id)
        if adapter is None:
            return None
        symbol = str(trade.get("symbol") or "")
        amount = dec(trade.get("amount"))
        price = dec(trade.get("price"))
        side = Side(str(trade.get("side") or "buy").lower())
        order = OrderState(
            local_id=f"ext-{uuid.uuid4().hex}", account_id=account_id,
            exchange=adapter.exchange, symbol=symbol,
            client_order_id=f"external-{exchange_id}", exchange_order_id=exchange_id,
            side=side, order_type=OrderType("market"),
            qty=amount, price=price, status=OrderStatus.FILLED,
            filled_qty=amount, avg_price=price,
            strategy_tag="external", reason="external fill import", raw=trade,
        )
        self.repo.save_order(order)
        self.repo.add_event(order.local_id, None, OrderStatus.FILLED.value,
                            reason="external fill imported", data={"trade_id": trade.get("id")})
        self.repo.record_audit("trading.external_fill", target=order.local_id,
                               payload={"exchange_id": exchange_id, "symbol": symbol})
        return order.local_id

    async def sync_fills(self, account_id: str, limit: int = 100) -> int:
        return await self._sync_fills_adapter(account_id, self._adapter(account_id), limit)

    async def _sync_fills_adapter(self, account_id: str, adapter, limit: int = 100) -> int:
        await adapter.load_markets()
        # OKX accepts limit <= 100; callers may ask for more local fills.
        trades = await adapter.fetch_my_trades(limit=max(1, min(int(limit), 100)))
        written = 0
        for trade in trades:
            order_id = str(trade.get("order") or "")
            if not order_id:
                continue
            local_id = self._ensure_external_order(account_id, trade)
            if local_id is None:
                continue
            local = self.repo.get_order(local_id)
            if local is None:
                continue
            fee = trade.get("fee") or {}
            qty = dec(trade.get("amount"))
            price = dec(trade.get("price"))
            try:
                market = adapter.market(str(trade.get("symbol") or local.symbol))
                contract_size = dec(market.get("contractSize") or 1)
            except Exception:  # noqa: BLE001
                contract_size = Decimal("1")
            fill = Fill(
                order_local_id=local.local_id,
                exchange_fill_id=str(trade.get("id") or ""),
                qty=qty, price=price,
                fee=dec(fee.get("cost") or 0),
                fee_currency=str(fee.get("currency") or ""),
                contract_size=contract_size,
                notional=qty * contract_size * price,
                ts=int(trade.get("timestamp") or 0),
                raw=trade,
            )
            if fill.exchange_fill_id and self.repo.add_fill(fill):
                written += 1
        return written

    def tag_performance(self, account_id: Optional[str] = None) -> dict:
        notes_by_order = {n["local_id"]: n for n in self.repo.list_notes(limit=2000)}
        fill_notes = {n["exchange_fill_id"]: n for n in self.repo.list_fill_notes(limit=5000)}
        orders = self.repo.list_orders(account_id=account_id, limit=5000)
        order_by_id = {o.local_id: o for o in orders}
        if account_id:
            fills = self.repo.list_account_fills(account_id, limit=5000)
        else:
            fills = []
            for order in orders:
                for fill in self.repo.list_fills(order.local_id):
                    fill["local_id"] = order.local_id
                    fill["account_id"] = order.account_id
                    fill["symbol"] = order.symbol
                    fill["side"] = fill.get("side") or order.side.value
                    fills.append(fill)
        tags: dict[str, dict] = {}
        order_sets: dict[str, set] = {}

        def tags_for(fill: dict) -> list[str]:
            direct = fill_notes.get(str(fill.get("exchange_fill_id") or ""))
            if direct is not None:
                return [str(t) for t in direct.get("tags") or []]
            note = notes_by_order.get(str(fill.get("local_id") or ""))
            return [str(t) for t in (note.get("tags") if note else []) or []]

        for fill in fills:
            order = order_by_id.get(str(fill.get("local_id") or ""))
            if order is None:
                continue
            notional = (dec(fill["notional"]) if fill.get("notional")
                        and dec(fill["notional"]) > 0
                        else dec(fill["qty"]) * dec(fill["price"]))
            fee = abs(dec(fill.get("fee") or 0)) if fill.get("fee_currency") == "USDT" else Decimal("0")
            for tag in tags_for(fill):
                slot = tags.setdefault(tag, {
                    "tag": tag, "orders": 0, "fills": 0,
                    "volume_usdt": Decimal("0"), "fees_usdt": Decimal("0"),
                    "realized_pnl": Decimal("0"), "wins": 0, "losses": 0,
                    "symbols": set(),
                })
                slot["fills"] += 1
                slot["volume_usdt"] += notional
                slot["fees_usdt"] += fee
                slot["symbols"].add(order.symbol)
                order_sets.setdefault(tag, set()).add(order.local_id)

        for leg in closed_legs(fills):
            fill = next((f for f in fills
                         if f.get("exchange_fill_id") == leg.get("exchange_fill_id")), None)
            if fill is None:
                continue
            pnl = leg["pnl"]
            for tag in tags_for(fill):
                slot = tags.get(tag)
                if slot is None:
                    continue
                slot["realized_pnl"] += pnl
                if pnl > 0:
                    slot["wins"] += 1
                elif pnl < 0:
                    slot["losses"] += 1

        rows = []
        for tag, slot in tags.items():
            slot["orders"] = len(order_sets.get(tag, set()))
            slot["symbols"] = sorted(slot["symbols"])
            slot["volume_usdt"] = str(slot["volume_usdt"])
            slot["fees_usdt"] = str(slot["fees_usdt"])
            slot["realized_pnl"] = str(slot["realized_pnl"])
            closed = slot["wins"] + slot["losses"]
            slot["win_rate"] = (slot["wins"] / closed) if closed else None
            rows.append(slot)
        rows.sort(key=lambda r: (r["fills"], r["orders"]), reverse=True)
        return {"quality": "ok", "tags": rows, "count": len(rows),
                "note": "fill-level tags override order-level tags; PnL on closing leg"}

    def fill_note(self, exchange_fill_id: str) -> Optional[dict]:
        return self.repo.get_fill_note(exchange_fill_id)

    def save_fill_note(self, exchange_fill_id: str, payload: dict) -> dict:
        if self.repo.get_fill(exchange_fill_id) is None:
            raise TradingServiceError("fill not found")
        tags = payload.get("tags") or []
        if not isinstance(tags, list):
            tags = [str(tags)]
        self.repo.save_fill_note(exchange_fill_id,
                                note=str(payload.get("note") or ""),
                                tags=[str(t) for t in tags])
        return self.repo.get_fill_note(exchange_fill_id) or {}

    def stats(self, account_id: str) -> dict:
        orders = self.repo.list_orders(account_id=account_id, limit=5000)
        fills = self.repo.list_account_fills(account_id, limit=5000)
        balances = self.repo.list_balances(account_id, limit=5000)
        by_status: dict[str, int] = {}
        for o in orders:
            by_status[o.status.value] = by_status.get(o.status.value, 0) + 1
        volume = Decimal("0")
        fees = Decimal("0")
        buy_volume = Decimal("0")
        sell_volume = Decimal("0")
        for f in fills:
            notional = dec(f.get("notional") or 0)
            if notional <= 0:
                notional = dec(f["qty"]) * dec(f["price"])
            volume += notional
            if f["fee_currency"] == "USDT":
                fees += abs(dec(f["fee"]))
            if f["side"] == "buy":
                buy_volume += notional
            else:
                sell_volume += notional
        first_equity = dec(balances[0]["total_equity"]) if balances else None
        last_equity = dec(balances[-1]["total_equity"]) if balances else None
        positions = self.repo.list_positions(account_id)
        pnl = realized_pnl(fills)
        equities = [dec(b["total_equity"]) for b in balances]
        dd = max_drawdown(equities) if equities else Decimal("0")
        return {
            "quality": "ok", "account_id": account_id,
            "orders": len(orders), "orders_by_status": by_status,
            "fills": len(fills),
            "volume_usdt": str(volume),
            "fees_usdt": str(fees),
            "buy_volume_usdt": str(buy_volume),
            "sell_volume_usdt": str(sell_volume),
            "positions": len(positions),
            "equity_first": None if first_equity is None else str(first_equity),
            "equity_last": None if last_equity is None else str(last_equity),
            "equity_change": None if first_equity is None or last_equity is None
            else str(last_equity - first_equity),
            "equity_points": len(balances),
            "latest_balance_ts": balances[-1]["ts"] if balances else None,
            "realized_pnl": str(pnl["realized_pnl"]),
            "closed_trades": pnl["closed_trades"],
            "wins": pnl["wins"], "losses": pnl["losses"],
            "win_rate": pnl["win_rate"],
            "profit_factor": None if pnl["profit_factor"] is None else str(pnl["profit_factor"]),
            "avg_win": None if pnl["avg_win"] is None else str(pnl["avg_win"]),
            "avg_loss": None if pnl["avg_loss"] is None else str(pnl["avg_loss"]),
            "equity_max_drawdown": str(dd),
            "note": "equity_change is not cash-flow adjusted; PnL uses average-cost fills",
        }

    async def fills(self, account_id: str, limit: int = 100, *,
                    symbol: Optional[str] = None, since: Optional[int] = None,
                    until: Optional[int] = None) -> list[dict]:
        try:
            await self.sync_fills(account_id, limit=max(limit, 100))
        except Exception as exc:  # noqa: BLE001 - local fills remain readable
            log.warning("sync fills %s failed: %s", account_id, exc)
        return self.repo.list_account_fills(account_id, limit=limit, symbol=symbol,
                                            since=since, until=until)

    def export(self, account_id: str, kind: str = "orders", fmt: str = "csv",
               *, symbol: Optional[str] = None, since: Optional[int] = None,
               until: Optional[int] = None, limit: int = 5000) -> tuple[str, str, str]:
        if kind == "orders":
            rows = [self._order_dict(o) for o in self.repo.list_orders(
                account_id=account_id, limit=limit, symbol=symbol,
                since=since, until=until)]
        elif kind == "fills":
            rows = self.repo.list_account_fills(
                account_id, limit=limit, symbol=symbol, since=since, until=until)
        else:
            raise TradingServiceError("kind must be orders or fills")
        stem = f"finpulse-{account_id}-{kind}"
        if fmt == "json":
            import json
            return json.dumps(rows, ensure_ascii=False, indent=2), "application/json", f"{stem}.json"
        if fmt != "csv":
            raise TradingServiceError("format must be csv or json")
        fields = (["local_id", "account_id", "exchange", "symbol", "client_order_id",
                   "exchange_order_id", "side", "type", "status", "qty", "price",
                   "filled_qty", "avg_price", "leverage", "margin_mode", "reduce_only",
                   "stop_loss", "take_profit", "created_at", "updated_at"]
                  if kind == "orders" else
                  ["exchange_fill_id", "qty", "price", "fee", "fee_currency",
                   "contract_size", "notional", "ts", "local_id", "account_id",
                   "exchange", "symbol", "side", "order_type"])
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
        return out.getvalue(), "text/csv; charset=utf-8", f"{stem}.csv"

    def credentials_status(self) -> dict:
        if self.credentials is None:
            return {"backend": "unavailable", "available": False, "env_fallback": True}
        return self.credentials.status()

    async def set_credentials(self, account_id: str, payload: dict) -> None:
        if self.credentials is None:
            raise TradingServiceError("OS credential backend unavailable")
        creds = CredentialSet(str(payload.get("api_key") or ""),
                              str(payload.get("secret") or ""),
                              str(payload.get("passphrase") or ""))
        await asyncio.to_thread(self.credentials.set, account_id, creds)
        self._disabled.discard(account_id)
        self._deleted.discard(account_id)
        self._save_account_metadata(account_id, disabled=False, deleted=False,
                                    configured=True)
        self._ensure_state(account_id)
        self.recovery.cancel(account_id)
        lock = self._account_locks.setdefault(account_id, asyncio.Lock())
        async with lock:
            await self.reset_account(account_id)
        state = self.account_state(account_id)
        if state is not None:
            state.touch(status=AccountStatus.WAITING_CREDENTIALS,
                        credential_status="OK", trading_enabled=False,
                        last_error_code="", last_error="", next_retry_at=None)
        self.recovery.schedule(account_id, immediate=True)
        self.repo.record_audit("trading.credentials.set", target=account_id,
                               detail="stored in OS credential backend")

    def notes(self, limit: int = 100) -> list[dict]:
        return self.repo.list_notes(limit)

    def note(self, local_id: str) -> Optional[dict]:
        return self.repo.get_note(local_id)

    def save_note(self, local_id: str, payload: dict) -> dict:
        order = self.repo.get_order(local_id)
        if order is None:
            raise TradingServiceError("order not found")
        tags = payload.get("tags") or []
        if not isinstance(tags, list):
            tags = [str(tags)]
        self.repo.save_note(local_id, note=str(payload.get("note") or ""),
                            reason=str(payload.get("reason") or ""),
                            tags=[str(t) for t in tags],
                            screenshot=str(payload.get("screenshot") or ""))
        return self.repo.get_note(local_id) or {}

    def set_emergency_stop(self, enabled: bool) -> dict:
        self.limits.emergency_stop = bool(enabled)
        self.repo.set_meta("emergency_stop", "1" if enabled else "0")
        self.repo.record_audit("trading.emergency_stop",
                               detail="enabled" if enabled else "disabled")
        return {"quality": "ok", "emergency_stop": self.limits.emergency_stop}

    def chart_snapshot(self, symbol: str, account_id: Optional[str] = None) -> dict:
        """
        图表上的持仓/委托/条件单。

        account_id 为 None 时返回所有账户（老行为）；给定时只返回该账户。
        前端应传当前选中的账户：否则「当前委托」里空空如也，K 线上却画着
        另一个账户（比如纸交易）的挂单，用户会以为图上的线是幽灵。
        """
        def keep_dict(row: dict) -> bool:
            return (row.get("symbol") == symbol
                    and (account_id is None or row.get("account_id") == account_id))

        def keep_order(row) -> bool:
            # 注意：list_orders 返回的是 OrderState 对象，不是 dict。
            return (row.symbol == symbol
                    and (account_id is None or row.account_id == account_id))

        positions = [p for p in self.repo.list_positions() if keep_dict(p)]
        open_statuses = ["CREATED", "VALIDATING", "SUBMITTING", "ACKNOWLEDGED",
                         "OPEN", "PARTIALLY_FILLED", "CANCEL_PENDING", "UNKNOWN"]
        orders = [o for o in self.repo.list_orders(statuses=open_statuses, limit=500)
                  if keep_order(o)]
        conditionals = [c for c in self.repo.list_conditionals(statuses=["ARMED", "TRIGGERING"])
                        if keep_dict(c)]
        return {"quality": "ok", "symbol": symbol,
                "positions": [{"account_id": p["account_id"], "symbol": p["symbol"],
                               "qty": p["qty"],
                               "entry_price": p["entry_price"], "mark_price": p["mark_price"],
                               "liquidation_price": p["liquidation_price"],
                               "leverage": p["leverage"]} for p in positions],
                "orders": [self._order_dict(o) for o in orders],
                # symbol/status 一起给：图表要按方向把条件单标成「止损」还是「止盈」，
                # 只有 trigger_price 时前端得自己猜。
                "conditionals": [{"id": c["id"], "account_id": c["account_id"],
                                  "symbol": c["symbol"], "side": c["side"],
                                  "trigger_price": c["trigger_price"],
                                  "direction": c["trigger_direction"],
                                  "kind": c["kind"], "native": c["native"],
                                  "status": c.get("status"),
                                  "created_at": c.get("created_at")}
                                 for c in conditionals]}

    async def _paper_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            for adapter in self.adapters.values():
                if isinstance(adapter, PaperAdapter):
                    try:
                        await adapter.poll_fills()
                    except Exception as exc:  # noqa: BLE001
                        log.warning("paper matching failed: %s", exc)

    async def _conditional_loop(self) -> None:
        while True:
            await asyncio.sleep(1)
            try:
                await self.attach_protection()
                await self.check_conditionals()
                await self.sync_native_conditionals()
                await self.cancel_orphan_protection()
            except Exception as exc:  # noqa: BLE001
                log.warning("conditional monitor failed: %s", exc)

    async def attach_protection(self) -> int:
        """
        成交后把订单上的 stop_loss / take_profit 落成真正的条件单。

        此前这两个字段只存在订单行里，从来没人去交易所挂单：用户下单时设了 -10%
        止损，成交后既看不到保护、也没有任何东西在交易所等他触发。这里补上，
        并且**每笔订单只尝试一次**，失败就留到通知/审计里，不无限重试。
        """
        created = 0
        for order in self.repo.list_orders(statuses=["FILLED", "PARTIALLY_FILLED"], limit=200):
            if not (order.stop_loss or order.take_profit):
                continue
            key = f"{order.account_id}:{order.local_id}"
            if key in self._protection_attempted:
                continue
            # 只给「最近成交」的订单补保护单：历史订单早就该有自己的处理，
            # 每次重启都给几个月前的单重新挂一遍，只会堆一堆失败记录。
            filled_at = int(order.updated_at or order.created_at or 0)
            if filled_at and int(time.time() * 1000) - filled_at > 6 * 3_600_000:
                self._protection_attempted.add(key)
                continue
            adapter = self.adapters.get(order.account_id)
            if adapter is None:
                continue
            try:
                await adapter.load_markets()
            except Exception:  # noqa: BLE001
                continue
            qty = order.filled_qty if order.filled_qty > 0 else order.qty
            if qty <= 0:
                continue
            long = order.side == Side.BUY
            close_side = "sell" if long else "buy"
            caps = getattr(adapter, "capabilities", {}) or {}
            native = bool(caps.get("native_trigger")) and isinstance(adapter, CcxtAdapter)
            # 去重范围必须是「同账户同标的的全部保护单」，不能只看 linked_local_id：
            # 用户在持仓页手动改止损时新单没有 linked_local_id，若只看它，
            # 下一轮循环就会把订单原来那 -10% 又挂回来 —— 交易所上出现两条止损。
            existing = [c for c in self.repo.list_conditionals(
                account_id=order.account_id, statuses=["ARMED", "TRIGGERING"])
                if c.get("symbol") == order.symbol and c.get("reduce_only")]
            entry = order.avg_price or order.price or Decimal("0")

            def kind_of(row: dict) -> str:
                """按「触发价在入场价的哪一侧」判定是止损还是止盈（与前端同一规则）。"""
                trigger = dec(row.get("trigger_price") or 0)
                if entry > 0:
                    return "stop" if ((trigger < entry) == long) else "take"
                return "stop" if (row.get("trigger_direction") == ("below" if long else "above")) else "take"

            have_stop = any(kind_of(c) == "stop" for c in existing)
            have_tp = any(kind_of(c) == "take" for c in existing)
            plans = []
            if order.stop_loss and not have_stop:
                plans.append(("stop", dec(order.stop_loss)))
            if order.take_profit and not have_tp:
                plans.append(("take", dec(order.take_profit)))
            if not plans:
                self._protection_attempted.add(key)
                continue
            for kind, trigger in plans:
                if trigger <= 0:
                    continue
                direction = "below" if (kind == "stop") == long else "above"
                try:
                    row = await self.create_conditional({
                        "account_id": order.account_id, "symbol": order.symbol,
                        "side": close_side, "type": "market", "qty": str(qty),
                        "trigger_price": str(trigger), "direction": direction,
                        "reduce_only": True, "leverage": str(order.leverage),
                        "margin_mode": order.margin_mode.value,
                        "native": native, "kind": "trigger",
                        "linked_local_id": order.local_id,
                        "client_order_id": f"{order.client_order_id or order.local_id}-{kind}",
                    })
                    if row.get("status") == "ARMED":
                        created += 1
                except TradingServiceError as exc:
                    log.warning("保护单挂出失败 %s %s: %s", order.local_id, kind, exc)
                    self.repo.record_audit(
                        "trading.protection.failed", target=order.local_id,
                        detail=str(exc)[:200], payload={"kind": kind, "trigger": str(trigger)})
                    self._protection_attempted.add(key)
                    break
            else:
                self._protection_attempted.add(key)
        return created

    async def check_conditionals(self) -> int:
        triggered = 0
        rows = [r for r in self.repo.list_conditionals(statuses=["ARMED"])
                if not r.get("native")]
        for row in rows:
            try:
                result = self.price_provider(row["symbol"])
                if asyncio.iscoroutine(result):
                    result = await result
                price = dec(result[0] if isinstance(result, (tuple, list)) else result)
                if not price.is_finite() or price <= 0:
                    continue
                trigger = dec(row["trigger_price"])
                hit = (row["trigger_direction"] == "above" and price >= trigger) or (
                    row["trigger_direction"] == "below" and price <= trigger)
                if not hit:
                    continue
                self.repo.update_conditional(row["id"], status="TRIGGERING")
                payload = {
                    "account_id": row["account_id"], "symbol": row["symbol"],
                    "side": row["side"], "type": row["order_type"],
                    "qty": row["qty"],
                    "price": row.get("limit_price") or None,
                    "reduce_only": bool(row["reduce_only"]),
                    "reason": f"conditional {row['id']}",
                    "client_order_id": row["id"],
                }
                order_result = await self.submit(payload)
                order = order_result.get("order") or {}
                rejected = order.get("status") in ("REJECTED", "EXPIRED", "CANCELED")
                status = "FAILED" if rejected or not order.get("local_id") else "TRIGGERED"
                if order.get("status") == "UNKNOWN":
                    status = "UNKNOWN"
                self.repo.update_conditional(
                    row["id"], status=status,
                    linked_local_id=order.get("local_id"),
                    error=("triggered order not created" if not order.get("local_id")
                           else f"triggered order {order.get('status')}" if rejected else ""),
                    triggered_at=int(time.time() * 1000))
                triggered += 1
            except Exception as exc:  # noqa: BLE001
                self.repo.update_conditional(row["id"], status="FAILED",
                                             error=f"{type(exc).__name__}: {exc}",
                                             triggered_at=int(time.time() * 1000))
        return triggered

    async def _cancel_same_kind(self, account_id: str, symbol: str, side: str,
                                direction: str, reduce_only: bool) -> int:
        """
        撤掉「同账户 + 同标的 + 同方向 + 同 side」的已有保护单。

        同一仓位的止损/止盈方向必然相反（多头止损在下、止盈在上），
        所以 (side, direction) 就能唯一区分是止损还是止盈，不需要猜。
        撤单失败直接抛出：调用方据此中止创建，避免留下两条。
        """
        rows = [c for c in self.repo.list_conditionals(
            account_id=account_id, statuses=["ARMED", "TRIGGERING"])
            if c.get("symbol") == symbol and c.get("side") == side
            and c.get("trigger_direction") == direction
            and bool(c.get("reduce_only")) == reduce_only]
        canceled = 0
        for row in rows:
            await self.cancel_conditional(row["id"])
            canceled += 1
        return canceled

    async def cancel_orphan_protection(self, grace_ms: int = 60_000) -> int:
        """
        仓位没了就把保护单撤掉。

        为什么需要：OKX 的算法单在部分账户上不接受 reduceOnly（51205），我们只能
        退回不带 reduceOnly 的写法。此时若仓位已经平掉，触发时会**反手开一笔新仓**。
        所以只要该标的已经没有任何持仓，就把还挂着的保护单撤掉。
        60 秒宽限：刚建仓时持仓同步可能还没到，不能误撤。
        """
        canceled = 0
        now = int(time.time() * 1000)
        for row in self.repo.list_conditionals(statuses=["ARMED"]):
            if not row.get("reduce_only"):
                continue
            created = int(row.get("created_at") or 0)
            if created and now - created < grace_ms:
                continue
            positions = self.repo.list_positions(row["account_id"])
            same = [p for p in positions
                    if p.get("symbol") == row["symbol"] and abs(dec(p.get("qty") or 0)) > 0]
            if same:
                continue
            try:
                await self.cancel_conditional(row["id"])
                canceled += 1
                self.repo.record_audit("trading.protection.orphan_canceled",
                                       target=row["id"],
                                       detail="no position left; protecting order canceled")
            except Exception as exc:  # noqa: BLE001
                log.warning("孤儿保护单撤销失败 %s: %s", row["id"], exc)
        return canceled

    async def sync_native_conditionals(self) -> int:
        rows = [r for r in self.repo.list_conditionals(statuses=["ARMED", "TRIGGERING", "UNKNOWN"])
                if r.get("native")]
        if not rows:
            return 0
        by_account: dict[str, list[dict]] = {}
        for row in rows:
            by_account.setdefault(row["account_id"], []).append(row)
        pending_ids: set[tuple[str, str]] = set()
        for account_id in by_account:
            adapter = self.adapters.get(account_id)
            if not isinstance(adapter, CcxtAdapter) or adapter.exchange != "okx":
                continue
            for ord_type in ("trigger", "move_order_stop"):
                try:
                    for raw in await adapter.fetch_native_algo_orders(ord_type):
                        pending_ids.add((account_id, str(raw.get("algoId") or "")))
                except Exception as exc:  # noqa: BLE001
                    log.debug("native algo sync %s %s: %s", account_id, ord_type, exc)
        for row in rows:
            adapter = self.adapters.get(row["account_id"])
            if not isinstance(adapter, CcxtAdapter):
                continue
            if not row.get("algo_id"):
                try:
                    raw = await adapter.fetch_native_by_client_id(row["id"])
                except Exception:
                    # 交易所查不到 = 这单从来没建成。超过 2 分钟仍没有 algo_id 就判失败，
                    # 否则会永远挂在「未知」里，和真正生效的止损混在一起看不清。
                    age = int(time.time() * 1000) - int(row.get("created_at") or 0)
                    if row["status"] == "UNKNOWN" and age > 120_000:
                        self.repo.update_conditional(
                            row["id"], status="FAILED",
                            error=row.get("error") or "exchange never accepted this order")
                        log.info("条件单 %s 交易所查不到且有 2 分钟，判定失效", row["id"])
                    continue
                row["algo_id"] = str(raw["algoId"])
                self.repo.update_conditional(row["id"], algo_id=row["algo_id"])
            if (row["account_id"], row["algo_id"]) in pending_ids:
                if row["status"] == "UNKNOWN":
                    self.repo.update_conditional(row["id"], status="ARMED", error="")
                continue
            state = ""
            if isinstance(adapter, CcxtAdapter):
                try:
                    history = await adapter.fetch_native_algo_history(
                        "move_order_stop" if row.get("kind") == "trailing" else "trigger",
                        row["algo_id"])
                    match = next((item for item in history if str(item.get("algoId")) == row["algo_id"]), {})
                    state = str(match.get("state") or "")
                except Exception as exc:  # noqa: BLE001
                    log.debug("algo history %s: %s", row["algo_id"], exc)
            if state in ("effective", "partially_effective"):
                self.repo.update_conditional(row["id"], status="TRIGGERED",
                                             error="", triggered_at=int(time.time() * 1000))
            elif state in ("canceled", "order_failed"):
                self.repo.update_conditional(
                    row["id"], status="CANCELED" if state == "canceled" else "FAILED",
                    error="" if state == "canceled" else "exchange order failed",
                    triggered_at=int(time.time() * 1000))
            elif not state:
                self.repo.update_conditional(
                    row["id"], status="UNKNOWN",
                    error="native algo no longer pending; history not found")
        return len(rows)

    async def create_conditional(self, payload: dict) -> dict:
        account_id = str(payload.get("account_id") or "okx-demo")
        adapter = self._require_trading(account_id)
        side = str(payload.get("side") or "").lower()
        if side not in ("buy", "sell"):
            raise TradingServiceError("side must be buy or sell")
        native = bool(payload.get("native", False))
        kind = str(payload.get("kind") or "trigger").lower()
        if kind not in ("trigger", "trailing"):
            raise TradingServiceError("kind must be trigger or trailing")
        if native and not isinstance(adapter, CcxtAdapter):
            raise TradingServiceError("native conditional requires an exchange adapter")
        if native and adapter.exchange != "okx":
            raise TradingServiceError("native conditional/trailing currently supports OKX only")
        try:
            qty = dec(payload.get("qty"))
            trigger = dec(payload.get("trigger_price") or 0)
        except ValueError as exc:
            raise TradingServiceError("qty/trigger_price must be numeric") from exc
        if qty <= 0:
            raise TradingServiceError("qty must be positive")
        direction = str(payload.get("direction") or "below").lower()
        if direction not in ("above", "below"):
            raise TradingServiceError("direction must be above or below")
        order_type = str(payload.get("type") or "market").lower()
        if order_type not in ("market", "limit"):
            raise TradingServiceError("type must be market or limit")
        limit_price = payload.get("limit_price")
        if order_type == "limit" and not limit_price:
            raise TradingServiceError("limit_price required for limit conditional")
        callback_ratio = payload.get("trailing_percent")
        if kind == "trailing":
            try:
                callback = float(callback_ratio or 0)
            except (TypeError, ValueError) as exc:
                raise TradingServiceError("trailing_percent invalid") from exc
            if callback <= 0 or callback >= 1:
                raise TradingServiceError("trailing_percent must be 0..1 (e.g. 0.01 = 1%)")
            trigger = trigger or Decimal("0")
        elif trigger <= 0:
            raise TradingServiceError("trigger_price must be positive")
        request_id = str(payload.get("client_order_id") or "")
        cid = (f"cond-{CcxtAdapter.exchange_client_id(account_id, request_id)}"
               if request_id else f"cond-{uuid.uuid4().hex}")
        existing = self.repo.get_conditional(cid)
        if existing:
            return existing
        row = {
            "id": cid, "account_id": account_id,
            "symbol": str(payload.get("symbol") or ""), "side": side,
            "qty": str(qty), "trigger_price": str(trigger),
            "trigger_direction": direction, "order_type": order_type,
            "limit_price": str(limit_price) if limit_price else None,
            "reduce_only": bool(payload.get("reduce_only", False)),
            "status": "ARMED", "error": "", "created_at": int(time.time() * 1000),
            "triggered_at": None, "native": 1 if native else 0,
            "algo_id": None, "kind": kind,
            "linked_local_id": payload.get("linked_local_id") or None,
            "callback_ratio": str(callback_ratio) if callback_ratio else None,
        }
        if not row["symbol"]:
            raise TradingServiceError("symbol required")
        if payload.get("replace_existing"):
            # 「修改止损」= 替换，不是追加。旧的那条撤不掉就不要建新的，
            # 否则交易所上会同时存在两条止损（此前正是这个原因出现两个）。
            await self._cancel_same_kind(account_id, row["symbol"], side,
                                         direction, bool(row["reduce_only"]))
        if native:
            intent = OrderIntent(
                account_id=account_id, exchange=adapter.exchange,
                symbol=row["symbol"], side=Side(side),
                order_type=OrderType(order_type), qty=qty,
                price=dec(limit_price) if limit_price else None,
                leverage=dec(payload.get("leverage") or 1),
                reduce_only=row["reduce_only"],
                stop_loss=None,
                reference_price=trigger, client_order_id=row["id"],
            )
            ctx = await self._risk_context(adapter, intent)
            decision = self.risk.check(intent, ctx)
            self.repo.record_risk_event(account_id, row["symbol"], decision.allowed,
                                        decision.rule, decision.detail, decision.to_dict())
            if not decision.allowed:
                raise TradingServiceError(f"risk rejected: {decision.detail}")
            if kind != "trailing" and not intent.reduce_only:
                await adapter.set_leverage(intent.symbol, intent.leverage, intent.margin_mode.value)
            existing = self.repo.get_conditional(cid)
            if existing:
                return existing
            row["status"] = "UNKNOWN"
            self.repo.save_conditional(row)
            try:
                if kind == "trailing":
                    raw = await adapter.create_native_trailing(intent, float(callback_ratio))
                else:
                    raw = await adapter.create_native_trigger(intent)
            except Exception as exc:
                # 交易所拒绝时必须让调用方看到失败：此前只把状态存成 UNKNOWN 就返回，
                # 前端拿到"没有 error"的响应便提示「已设置」，用户以为挂上了，实际没有。
                message = str(exc) or type(exc).__name__
                # 明确的拒绝（带交易所错误码/InvalidOrder）→ FAILED；
                # 只有超时/网络这类"不知道有没有成功"才留在 UNKNOWN。
                definitive = _is_definitive_rejection(message)
                self.repo.update_conditional(
                    row["id"], error=message[:200],
                    status="FAILED" if definitive else "UNKNOWN")
                saved = self.repo.get_conditional(row["id"]) or row
                raise TradingServiceError(
                    f"交易所拒绝该条件单：{message[:160]}") from exc
            algo_id = str((raw or {}).get("id") or ((raw or {}).get("info") or {}).get("algoId") or "")
            if not algo_id:
                # 返回里没有 algoId = 交易所没真正接单，同样要报错，别当成功。
                self.repo.update_conditional(row["id"], error="no algo id in exchange response")
                raise TradingServiceError("交易所未返回条件单编号，条件单未生效")
            row["status"] = "ARMED"
            row["algo_id"] = algo_id
        self.repo.save_conditional(row)
        self.repo.record_audit("trading.conditional.create", target=row["id"],
                               payload={k: row[k] for k in ("symbol", "side", "trigger_price",
                                                             "native", "kind")})
        return row

    async def cancel_all_conditionals(self, account_id: str) -> dict:
        rows = [c for c in self.repo.list_conditionals(account_id=account_id,
                                                       statuses=["ARMED", "TRIGGERING"])]
        canceled, errors = 0, []
        for row in rows:
            try:
                await self.cancel_conditional(row["id"])
                canceled += 1
            except Exception as exc:  # noqa: BLE001
                errors.append({"id": row["id"], "error": str(exc)})
        return {"quality": "ok" if not errors else "partial",
                "canceled": canceled, "errors": errors}

    def conditionals(self, account_id: Optional[str] = None) -> list[dict]:
        return self.repo.list_conditionals(account_id=account_id)

    async def cancel_conditional(self, cid: str) -> dict:
        row = self.repo.get_conditional(cid)
        if row is None:
            raise TradingServiceError("conditional not found")
        if row["status"] != "ARMED":
            raise TradingServiceError("only ARMED conditional can be canceled")
        if row.get("native"):
            adapter = self._adapter(row["account_id"])
            if not isinstance(adapter, CcxtAdapter):
                raise TradingServiceError("native algo adapter unavailable")
            if not row.get("algo_id"):
                raise TradingServiceError("该条件单缺少交易所 algoId，无法在交易所撤销")
            await adapter.cancel_native_algo(
                adapter.market(row["symbol"])["id"], row["algo_id"])
        else:
            # 本地条件单只在内存/库里，但**历史订单**可能在交易所上还挂着附带的
            # 止盈止损（attachAlgoOrds）。只更新本地状态就会出现"FP 说撤了、
            # OKX 网页还在"。这里把它一并撤掉，撤不掉就报错、不改状态。
            await self._cancel_attached_algo(row)
        self.repo.update_conditional(cid, status="CANCELED")
        self.repo.record_audit("trading.conditional.cancel", target=cid)
        return self.repo.get_conditional(cid) or row

    async def _cancel_attached_algo(self, row: dict) -> None:
        """撤掉订单在交易所上附带的止盈/止损（如有）。"""
        order = (self.repo.get_order(row["linked_local_id"])
                 if row.get("linked_local_id") else None)
        if order is None or not order.exchange_order_id:
            return
        adapter = self.adapters.get(row["account_id"])
        if adapter is None or not hasattr(adapter, "cancel_order_attached_algo"):
            return
        kind = "stop" if row.get("trigger_direction") == (
            "below" if row.get("side") == "sell" else "above") else "take"
        try:
            await adapter.cancel_order_attached_algo(
                row["symbol"], order.exchange_order_id, kind)
        except TradingServiceError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise TradingServiceError(
                f"交易所附带的条件单撤销失败：{exc}") from exc

    async def reconcile_accounts(self, account_id: Optional[str] = None) -> dict:
        if self.reconciler is None:
            raise TradingServiceError("reconciliation engine unavailable")
        if account_id:
            return await self.reconciler.reconcile_account(account_id)
        return await self.reconciler.reconcile_all()

    async def reconcile(self, account_id: str, local_id: str) -> dict:
        adapter = self._adapter(account_id)
        om = OrderManager(self.repo, adapter, self.risk, self.bus)
        order = await om.reconcile(local_id)
        return {"quality": "ok", "order": self._order_dict(order)}
