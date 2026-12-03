"""用户自选：持久化到 ~/.config/finpulse/watchlist.json（600；旧 tboard 目录自动兼容）。

结构：
{
  "binance": [{"ticker": "ACN", "name": "埃森哲", "source": "tradifi", "tag": "美股"}],
  "refs":    ["NVDAUSDT.PERP", "BTCUSDT.PERP"],
  "order":   ["NVDAUSDT.PERP", "ACNUSDT.WATCH", "BTCUSDT.PERP"],
  "stocks":  [{"key": "TSLA.US", "source": "global_stock", "symbol": "TSLA",
               "market": "us", "label": "特斯拉"}]
}

- binance：新增标的，会创建 *.WATCH 展示项；
- refs：引用内置看板已有的 key，不重复订阅，仅加入「自选」分组；
- order：自选区显示顺序（跨来源）。
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

from .paths import data_dir, env

log = logging.getLogger(__name__)

DEFAULT_PATH = data_dir() / "watchlist.json"
_LOCK = threading.Lock()


def path() -> Path:
    return Path(env("WATCHLIST_PATH", str(DEFAULT_PATH))).expanduser()


DEFAULT_FAVORITES = ("BTCUSDT.PERP", "ETHUSDT.PERP", "NVDAUSDT.PERP", "XAUUSDT.PERP")


def seed_defaults() -> None:
    """首次启动时给「收藏」放 4 个内置基准标的。

    用 marker 记录，用户之后清空收藏不会每次启动又被塞回来。
    """
    p = path()
    marker = p.with_name(p.name + ".seeded")
    if marker.exists() and p.exists():
        return
    try:
        data = load()
        if not data["binance"] and not data["refs"]:
            for key in DEFAULT_FAVORITES:
                add_ref(key)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("1\n", encoding="utf-8")
    except OSError as exc:  # noqa: BLE001
        log.warning("初始化默认收藏失败: %s", exc)


def load() -> dict:
    p = path()
    out = {"binance": [], "refs": [], "order": [], "stocks": []}
    if not p.exists():
        return out
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        log.warning("读取自选失败 %s: %s", p, exc)
        return out
    rows = data.get("binance")
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict):
                out["binance"].append(row)
    refs = data.get("refs")
    if isinstance(refs, list):
        out["refs"] = [str(x) for x in refs if x]
    order = data.get("order")
    if isinstance(order, list):
        out["order"] = [str(x) for x in order if x]
    stocks = data.get("stocks")
    if isinstance(stocks, list):
        out["stocks"] = [
            row for row in stocks
            if isinstance(row, dict) and row.get("key") and row.get("symbol")
        ]
    return out


def _save(data: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(p)
    os.chmod(p, 0o600)


def key_for(kind: str, value: str) -> str:
    if kind != "binance":
        raise ValueError("invalid kind")
    return f"{str(value or '').upper().strip()}USDT.WATCH"


def _append_order(data: dict, key: str) -> None:
    order = data.setdefault("order", [])
    if key not in order:
        order.append(key)


def add(kind: str, entry: dict) -> dict:
    """添加一条自选（新建 *.WATCH 展示项）；重复时返回原有记录。"""
    if kind != "binance":
        raise ValueError("invalid kind")
    with _LOCK:
        data = load()
        value = str(entry.get("ticker") or "").upper().strip()
        if not value:
            raise ValueError("missing ticker")
        for row in data["binance"]:
            if str(row.get("ticker") or "").upper() == value:
                return row
        row = dict(entry)
        row["ticker"] = value
        data["binance"].append(row)
        _append_order(data, key_for(kind, value))
        _save(data)
        return row


def remove(kind: str, value: str) -> bool:
    if kind != "binance":
        raise ValueError("invalid kind")
    value = str(value or "").upper().strip()
    with _LOCK:
        data = load()
        before = len(data["binance"])
        data["binance"] = [
            row for row in data["binance"]
            if str(row.get("ticker") or "").upper() != value
        ]
        if len(data["binance"]) == before:
            return False
        key = key_for(kind, value)
        data["order"] = [k for k in data.get("order", []) if k != key]
        _save(data)
        return True


def has(kind: str, value: str) -> bool:
    if kind != "binance":
        return False
    value = str(value or "").upper().strip()
    return any(str(r.get("ticker") or "").upper() == value for r in load()["binance"])


def add_ref(key: str) -> None:
    """把内置看板里的 key 加入自选分组（不重复订阅）。"""
    key = str(key or "").strip()
    if not key:
        return
    with _LOCK:
        data = load()
        if key not in data["refs"]:
            data["refs"].append(key)
        _append_order(data, key)
        _save(data)


def add_stock(entry: dict) -> dict:
    """新增一个动态现货自选（美股/港股/A股），按 key 去重。"""
    key = str(entry.get("key") or "").strip()
    if not key:
        raise ValueError("missing key")
    with _LOCK:
        data = load()
        existing = next((row for row in data["stocks"] if row.get("key") == key), None)
        if existing is not None:
            _append_order(data, key)
            _save(data)
            return existing
        row = {
            "key": key,
            "source": str(entry.get("source") or "global_stock"),
            "symbol": str(entry.get("symbol") or ""),
            "market": str(entry.get("market") or "us"),
            "label": str(entry.get("label") or key)[:80],
        }
        data["stocks"].append(row)
        _append_order(data, key)
        _save(data)
        return row


def remove_stock(key: str) -> bool:
    key = str(key or "").strip()
    with _LOCK:
        data = load()
        before = len(data["stocks"])
        data["stocks"] = [row for row in data["stocks"] if row.get("key") != key]
        data["order"] = [k for k in data.get("order", []) if k != key]
        if len(data["stocks"]) == before:
            return False
        _save(data)
        return True


def has_stock(key: str) -> bool:
    key = str(key or "").strip()
    return any(row.get("key") == key for row in load()["stocks"])


def remove_ref(key: str) -> bool:
    key = str(key or "").strip()
    with _LOCK:
        data = load()
        if key not in data["refs"]:
            return False
        data["refs"] = [k for k in data["refs"] if k != key]
        data["order"] = [k for k in data.get("order", []) if k != key]
        _save(data)
        return True


def has_ref(key: str) -> bool:
    return str(key or "").strip() in load()["refs"]


def set_order(order: list[str]) -> list[str]:
    """保存自选展示顺序（只保留字符串，去重）。"""
    with _LOCK:
        data = load()
        cleaned: list[str] = []
        seen: set[str] = set()
        for key in order:
            key = str(key or "").strip()
            if not key or key in seen:
                continue
            seen.add(key)
            cleaned.append(key)
        # 把文件中存在但本次顺序未包含的项补到末尾，避免丢项
        known = list(data.get("order", []))
        known += [f"{r.get('ticker')}USDT.WATCH" for r in data.get("binance", []) if r.get("ticker")]
        known += list(data.get("refs", []))
        for key in known:
            if key and key not in seen:
                seen.add(key)
                cleaned.append(key)
        data["order"] = cleaned
        _save(data)
        return cleaned
