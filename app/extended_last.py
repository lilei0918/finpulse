"""「最近一次扩展时段」行情的磁盘缓存。

数据源只在 pre/post/overnight 时段返回扩展行情；休市（regular/closed）时
接口拿不到任何数据，前端那一行就整块消失。用户希望在休市时仍能看到
最近一次盘前/盘后价格，因此这里把每次成功抓到的结果落盘，供
``/api/extended-batch`` 在无实时数据时兜底。

兜底数据是历史行情：展示时必须带日期并弱化样式，绝不能冒充实时。
"""
from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .paths import cache_dir

log = logging.getLogger(__name__)

VERSION = 1
FILENAME = "extended_last.json"
VALID_SESSIONS = frozenset(("pre", "post", "overnight"))
DEFAULT_MAX_AGE_DAYS = 7

# 后端会通过 asyncio.to_thread 并发调用读写，必须显式串行化文件访问。
_LOCK = threading.Lock()
_ET = ZoneInfo("America/New_York")


def _path():
    return cache_dir() / FILENAME


def _empty() -> dict:
    return {"version": VERSION, "items": {}}


def _num(value) -> float | None:
    """只接受有限数值；布尔、字符串、NaN/Inf 一律丢弃。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _quote_date(ts_ms: int) -> str:
    """行情时间戳（ms）按美东时区格式化为 ``MM-DD``。"""
    return datetime.fromtimestamp(ts_ms / 1000, tz=_ET).strftime("%m-%d")


def _normalize(raw: dict, now_ms: int) -> dict | None:
    """把数据源返回的一条行情收敛成落盘结构；无效则返回 None。"""
    if not isinstance(raw, dict):
        return None
    session = raw.get("session")
    if session not in VALID_SESSIONS:
        return None
    price = _num(raw.get("price"))
    change_pct = _num(raw.get("change_pct"))
    if price is None or price <= 0 or change_pct is None:
        return None
    ts = raw.get("ts", raw.get("quote_ts"))
    quote_ts = now_ms
    if isinstance(ts, (int, float)) and not isinstance(ts, bool):
        candidate = int(ts)
        # 数据源的 ts 是毫秒；秒级时间戳（< 10^11）按秒处理，避免算出 1970 年。
        if candidate > 0:
            quote_ts = candidate * 1000 if candidate < 100_000_000_000 else candidate
    regular_price = _num(raw.get("regular_price"))
    return {
        "session": session,
        "price": price,
        "change_pct": change_pct,
        "regular_price": regular_price if regular_price and regular_price > 0 else None,
        "quote_ts": quote_ts,
        "quote_date": _quote_date(quote_ts),
    }


def as_public(raw: dict, *, now: float | None = None) -> dict | None:
    """把一条行情收敛成接口输出结构（隐藏内部 ``quote_ts``）。"""
    row = _normalize(raw, int((now if now is not None else time.time()) * 1000))
    if row is None:
        return None
    return {key: row[key] for key in
            ("session", "price", "change_pct", "regular_price", "quote_date")}


def _load_locked() -> dict:
    """（已持锁）读取并校验文件；缺失或损坏返回空结构。"""
    try:
        raw = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _empty()
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        log.warning("扩展时段缓存读取失败: %r", exc)
        return _empty()
    if not isinstance(raw, dict):
        return _empty()
    items = raw.get("items")
    if not isinstance(items, dict):
        return _empty()
    clean: dict[str, dict] = {}
    for ticker, row in items.items():
        if not isinstance(ticker, str) or not isinstance(row, dict):
            continue
        normalized = _normalize(row, int(time.time() * 1000))
        if normalized is None:
            continue
        clean[ticker.upper()] = normalized
    return {"version": VERSION, "items": clean}


def _write_locked(payload: dict) -> None:
    """（已持锁）原子写：临时文件 + fsync + os.replace。失败只记日志。"""
    path = _path()
    tmp_name = ""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".extended-last-", suffix=".tmp",
                                        dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
        tmp_name = ""
    except OSError as exc:
        log.warning("扩展时段缓存写入失败: %r", exc)
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def load() -> dict:
    """读取整个缓存；文件不存在或损坏时返回空结构，不抛异常。"""
    with _LOCK:
        return _load_locked()


def put_many(quotes: dict[str, dict], *, now: float | None = None) -> None:
    """合并写入一批行情（后写覆盖同 ticker），失败只记日志。"""
    if not isinstance(quotes, dict) or not quotes:
        return
    now_ms = int((now if now is not None else time.time()) * 1000)
    try:
        with _LOCK:
            payload = _load_locked()
            items = payload["items"]
            changed = False
            for ticker, raw in quotes.items():
                if not isinstance(ticker, str) or not ticker:
                    continue
                normalized = _normalize(raw, now_ms)
                if normalized is None:
                    continue
                items[ticker.upper()] = normalized
                changed = True
            if changed:
                payload["version"] = VERSION
                payload["updated_at"] = now_ms
                _write_locked(payload)
    except Exception as exc:  # noqa: BLE001 - 缓存写入不能影响接口
        log.warning("扩展时段缓存合并失败: %r", exc)


def get(ticker: str, *, max_age_days: int = DEFAULT_MAX_AGE_DAYS,
        now: float | None = None) -> dict | None:
    """取一条最近行情；超过 ``max_age_days`` 视为过期返回 None。"""
    if not isinstance(ticker, str) or not ticker:
        return None
    now_ms = int((now if now is not None else time.time()) * 1000)
    with _LOCK:
        row = _load_locked()["items"].get(ticker.upper())
    if row is None:
        return None
    if now_ms - int(row["quote_ts"]) > max_age_days * 86_400_000:
        return None
    return dict(row)


def prune(*, max_age_days: int = DEFAULT_MAX_AGE_DAYS, now: float | None = None) -> int:
    """删除过期条目并写回，返回删除条数。"""
    now_ms = int((now if now is not None else time.time()) * 1000)
    cutoff = now_ms - max_age_days * 86_400_000
    with _LOCK:
        payload = _load_locked()
        items = payload["items"]
        expired = [ticker for ticker, row in items.items() if int(row["quote_ts"]) < cutoff]
        if not expired:
            return 0
        for ticker in expired:
            items.pop(ticker, None)
        payload["version"] = VERSION
        payload["updated_at"] = now_ms
        _write_locked(payload)
        return len(expired)
