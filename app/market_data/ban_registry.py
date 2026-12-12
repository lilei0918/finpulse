"""Binance 限频/封禁的分域登记与持久化。

## 为什么不能只有一个 `ban_until_ms`

原来的 `binance_ban.json` 只有 `{"ban_until_ms": N}`：没有分域、没有原因、
没有首次/最近发生时间。后果：

- 现货被限频，合约也跟着停（实际官方两个域是分开计量的）
- 451（地域限制）和 418（IP 封禁）混为一谈，处理方式完全不同
- 重启后只剩一个数字，不知道是哪个接口被封、为什么被封

## 分域口径

按**官方实际计量域**划分，不自己发明：

| scope | 对应 |
|---|---|
| `spot` | 现货 REST（/api/v3/*） |
| `futures` | U 本位合约 REST（/fapi/*） |
| `coinm` | 币本位合约 REST（/dapi/*） |
| `ws` | WebSocket 连接/订阅 |
| `orders` | 下单类接口（权重更高，通常单独限） |

分域不等于"互不影响"——418 是 IP 级封禁，会同时命中多个域，所以
`record()` 在 418 时会**同时**把相关域都标记上，而不是只标当前域。

## 落盘

原子写（tmp + `os.replace`），并发安全（进程内锁）。
文件格式 v2；读到旧格式（裸 `ban_until_ms`）会自动迁移。
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

log = logging.getLogger(__name__)

VENUE = "binance"

#: 官方文档里相互独立计量的请求域。
SCOPES = ("spot", "futures", "coinm", "ws", "orders")

#: IP 级封禁：命中时所有 REST 域一起停。
IP_WIDE_KINDS = ("ip_ban",)

#: 状态码 → 类型。5xx 是服务端抖动，只做短冷却，不当封禁持久化。
KIND_BY_STATUS = {
    429: "rate_limit",
    418: "ip_ban",
    403: "forbidden",
    451: "legal",
    500: "server",
    502: "server",
    503: "server",
    504: "server",
}

#: 默认冷却：没有 Retry-After / banned until 时的保守值（毫秒）。
DEFAULT_COOLDOWN_MS = {
    "rate_limit": 60_000,
    "ip_ban": 120_000,
    "forbidden": 300_000,
    "legal": 0,          # 451 不冷却：换通道，不是等
    "server": 15_000,
}

_BAN_UNTIL_RE = re.compile(r"banned until\s+(\d{10,})", re.IGNORECASE)

#: 状态文件损坏时的保守冷却窗口：有界、自动到期，不需要人工干预。
CONSERVATIVE_COOLDOWN_MS = 600_000


@dataclass
class BanRecord:
    scope: str
    kind: str
    status: int
    first_seen_ms: int
    last_seen_ms: int
    until_ms: int
    retry_after_s: float = 0.0
    reason: str = ""
    venue: str = VENUE

    def active(self, now_ms: int) -> bool:
        return self.until_ms > now_ms


@dataclass
class BanRegistry:
    """按 (venue, scope) 记录限频与封禁，可持久化。"""

    path: Optional[Path] = None
    clock: Any = field(default=time.time)
    _bans: dict[str, BanRecord] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        if self.path is not None:
            self.load()

    # ---------------- 记录 ----------------

    def record(self, status: int, scope: str = "futures", *,
               headers: Any = None, text: str = "") -> Optional[BanRecord]:
        """记一次响应。返回新建/更新的封禁记录；不需要冷却时返回 None。"""
        kind = KIND_BY_STATUS.get(int(status))
        if kind is None:
            return None
        now_ms = int(self.clock() * 1000)

        retry_after_s = 0.0
        if headers is not None:
            raw = headers.get("Retry-After") if hasattr(headers, "get") else None
            if raw:
                try:
                    retry_after_s = float(raw)
                except (TypeError, ValueError):
                    retry_after_s = 0.0

        until_ms = 0
        match = _BAN_UNTIL_RE.search(text or "")
        if match:
            until_ms = int(match.group(1))          # 币安正文给的是毫秒时间戳
        if retry_after_s:
            until_ms = max(until_ms, now_ms + int(retry_after_s * 1000))
        if until_ms <= now_ms:
            until_ms = now_ms + DEFAULT_COOLDOWN_MS.get(kind, 60_000)

        # 418 是 IP 级：所有 REST 域一起标；其余只标当前域。
        targets: Iterable[str] = (SCOPES if kind in IP_WIDE_KINDS else (scope,))

        last: Optional[BanRecord] = None
        with self._lock:
            for target in targets:
                key = f"{VENUE}:{target}"
                prev = self._bans.get(key)
                rec = BanRecord(
                    scope=target, kind=kind, status=int(status),
                    first_seen_ms=prev.first_seen_ms if prev else now_ms,
                    last_seen_ms=now_ms,
                    until_ms=max(until_ms, prev.until_ms if prev else 0),
                    retry_after_s=retry_after_s,
                    reason=(text or "")[:200].replace("\n", " "),
                )
                self._bans[key] = rec
                last = rec
            self._save_locked()

        if kind == "legal":
            # 451 是地域/合规限制：记录事实，但不做时间冷却（等待无用）
            log.warning("[ban] HTTP %d 地域限制（scope=%s），应改用其他通道", status, scope)
        else:
            log.warning("[ban] HTTP %d %s（scope=%s），冷却至 %d",
                        status, kind, scope, until_ms)
        return last

    # ---------------- 查询 ----------------

    def clear_legal(self, scope: str = "futures") -> None:
        """清除 451 事实记录：探测到行情恢复后立即回切，不继续压制 10 分钟。"""
        with self._lock:
            key = f"{VENUE}:{scope}"
            rec = self._bans.get(key)
            if rec and rec.kind == "legal":
                self._bans.pop(key, None)
                self._save_locked()

    def legal_blocked(self, scope: str = "futures", window_s: float = 600) -> bool:
        """近期是否收到过 451/403 地域限制。

        451 不做时间冷却（等不会恢复），但也不能让 cryptofeed 每 5 秒重试；
        用“最近一次 legal 记录”做长探测窗口，避免把地域限制当成短断线。
        """
        now_ms = int(self.clock() * 1000)
        with self._lock:
            rec = self._bans.get(f"{VENUE}:{scope}")
            return bool(rec and rec.kind == "legal"
                        and now_ms - rec.last_seen_ms <= int(window_s * 1000))

    def blocked(self, scope: str = "futures") -> bool:
        now_ms = int(self.clock() * 1000)
        with self._lock:
            rec = self._bans.get(f"{VENUE}:{scope}")
            return bool(rec and rec.active(now_ms) and rec.kind != "legal")

    def active_kind(self, scope: str = "futures") -> Optional[str]:
        """当前生效的限制类型；没有则 None。

        单独给一个方法是因为 `blocked()` 把 429 也算"阻断"，
        而状态机需要区分 429（限频，等一会儿）和 418（IP 封禁，必须停）。
        """
        now_ms = int(self.clock() * 1000)
        with self._lock:
            rec = self._bans.get(f"{VENUE}:{scope}")
            if rec and rec.active(now_ms) and rec.kind != "legal":
                return rec.kind
            return None

    def until_ms(self, scope: str = "futures") -> int:
        with self._lock:
            rec = self._bans.get(f"{VENUE}:{scope}")
            return rec.until_ms if rec else 0

    def remaining_s(self, scope: str = "futures") -> float:
        until = self.until_ms(scope)
        if not until:
            return 0.0
        return max(0.0, (until - int(self.clock() * 1000)) / 1000)

    def snapshot(self) -> dict:
        now_ms = int(self.clock() * 1000)
        with self._lock:
            return {
                "venue": VENUE,
                "bans": {
                    key: dict(asdict(rec), active=rec.active(now_ms),
                              remaining_s=round(max(0, rec.until_ms - now_ms) / 1000, 1))
                    for key, rec in self._bans.items()
                },
            }

    def clear(self, scope: Optional[str] = None) -> None:
        with self._lock:
            if scope is None:
                self._bans.clear()
            else:
                self._bans.pop(f"{VENUE}:{scope}", None)
            self._save_locked()

    # ---------------- 持久化 ----------------

    def load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.warning("[ban] 状态文件损坏：%r", exc)
            self._conservative_recovery(exc)
            return
        bans = payload.get("bans")
        if not isinstance(bans, dict):
            # 旧格式 {"ban_until_ms": N}：当时是全局单值，迁移到 futures + spot
            legacy = int(payload.get("ban_until_ms") or 0)
            if legacy:
                now_ms = int(self.clock() * 1000)
                for scope in ("futures", "spot"):
                    self._bans[f"{VENUE}:{scope}"] = BanRecord(
                        scope=scope, kind="ip_ban", status=418,
                        first_seen_ms=now_ms, last_seen_ms=now_ms,
                        until_ms=legacy, reason="migrated from legacy format")
                log.info("[ban] 已从旧格式迁移封禁状态至 futures/spot")
            return
        for key, row in bans.items():
            try:
                self._bans[key] = BanRecord(**row)
            except TypeError:      # 字段对不上就跳过，不要因为一条坏记录起不来
                log.warning("[ban] 跳过无法解析的记录 %s", key)

    def _conservative_recovery(self, exc: BaseException) -> None:
        """状态文件损坏时的保守处理：**不当作"没封禁"**。

        文件坏了就无法知道是否还有仍然生效的封禁。此时若无条件放行，
        很可能立刻撞上仍在生效的 418，并把封禁继续拖长。

        所以给自己一个有界冷却窗口（10 分钟）：期间只走 WebSocket、
        本地归档和 OKX 兜底（它们不受 REST 封禁影响），到期自动恢复，
        不需要人工介入。坏文件另存一份用于事后分析。
        """
        now_ms = int(self.clock() * 1000)
        until = now_ms + CONSERVATIVE_COOLDOWN_MS
        for scope in ("futures", "spot"):
            self._bans[f"{VENUE}:{scope}"] = BanRecord(
                scope=scope, kind="rate_limit", status=0,
                first_seen_ms=now_ms, last_seen_ms=now_ms, until_ms=until,
                reason=f"状态文件损坏，保守冷却 {CONSERVATIVE_COOLDOWN_MS // 60000}min"
                       f"（{type(exc).__name__}）")
        try:
            if self.path is not None and self.path.exists():
                self.path.replace(
                    self.path.with_suffix(self.path.suffix + f".corrupt-{now_ms}"))
        except OSError:
            pass
        with self._lock:
            self._save_locked()
        log.warning("[ban] 进入保守冷却 %d 分钟（避免拿未知状态去撞封禁）",
                    CONSERVATIVE_COOLDOWN_MS // 60000)

    def _save_locked(self) -> None:
        if self.path is None:
            return
        payload = {
            "version": 2,
            "saved_at_ms": int(self.clock() * 1000),
            "bans": {key: asdict(rec) for key, rec in self._bans.items()},
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), prefix=".ban-", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)     # 原子替换：不会留下半截文件
        except OSError as exc:
            log.warning("[ban] 状态写入失败：%r", exc)
