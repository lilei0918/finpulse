"""用户自选：持久化到 ~/.config/tboard/watchlist.json（600）。

结构：
{
  "binance": [{"ticker": "ACN", "name": "埃森哲", "source": "tradifi", "tag": "美股"}],
  "futu":    [{"code": "US.ABNB", "name": "爱彼迎", "sec_type": "STOCK", "tag": "美股"}],
  "refs":    ["NVDAUSDT.PERP", "BTCUSDT.PERP"],
  "order":   ["NVDAUSDT.PERP", "ACNUSDT.WATCH", "BTCUSDT.PERP"]
}

- binance/futu：新增标的，会创建 *.WATCH 展示项；
- refs：引用内置看板已有的 key，不重复订阅，仅加入「自选」分组；
- order：自选区显示顺序（跨来源）。
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_PATH = Path.home() / ".config" / "tboard" / "watchlist.json"
_LOCK = threading.Lock()


def path() -> Path:
    return Path(os.environ.get("TBOARD_WATCHLIST_PATH", str(DEFAULT_PATH))).expanduser()


def load() -> dict:
    p = path()
    out = {"binance": [], "futu": [], "refs": [], "order": []}
    if not p.exists():
        return out
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        log.warning("读取自选失败 %s: %s", p, exc)
        return out
    for kind in ("binance", "futu"):
        rows = data.get(kind)
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    out[kind].append(row)
    refs = data.get("refs")
    if isinstance(refs, list):
        out["refs"] = [str(x) for x in refs if x]
    order = data.get("order")
    if isinstance(order, list):
        out["order"] = [str(x) for x in order if x]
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
    value = str(value or "").upper().strip()
    return f"{value}USDT.WATCH" if kind == "binance" else f"{value}.WATCH"


def _append_order(data: dict, key: str) -> None:
    order = data.setdefault("order", [])
    if key not in order:
        order.append(key)


def add(kind: str, entry: dict) -> dict:
    """添加一条自选（新建 *.WATCH 展示项）；重复时返回原有记录。"""
    if kind not in ("binance", "futu"):
        raise ValueError("invalid kind")
    with _LOCK:
        data = load()
        key_field = "ticker" if kind == "binance" else "code"
        value = str(entry.get(key_field) or "").upper().strip()
        if not value:
            raise ValueError(f"missing {key_field}")
        for row in data[kind]:
            if str(row.get(key_field) or "").upper() == value:
                return row
        row = dict(entry)
        row[key_field] = value
        data[kind].append(row)
        _append_order(data, key_for(kind, value))
        _save(data)
        return row


def remove(kind: str, value: str) -> bool:
    if kind not in ("binance", "futu"):
        raise ValueError("invalid kind")
    key_field = "ticker" if kind == "binance" else "code"
    value = str(value or "").upper().strip()
    with _LOCK:
        data = load()
        before = len(data[kind])
        data[kind] = [
            row for row in data[kind]
            if str(row.get(key_field) or "").upper() != value
        ]
        if len(data[kind]) == before:
            return False
        key = key_for(kind, value)
        data["order"] = [k for k in data.get("order", []) if k != key]
        _save(data)
        return True


def has(kind: str, value: str) -> bool:
    key_field = "ticker" if kind == "binance" else "code"
    value = str(value or "").upper().strip()
    return any(str(r.get(key_field) or "").upper() == value for r in load()[kind])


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
        known += [f"{r.get('code')}.WATCH" for r in data.get("futu", []) if r.get("code")]
        known += list(data.get("refs", []))
        for key in known:
            if key and key not in seen:
                seen.add(key)
                cleaned.append(key)
        data["order"] = cleaned
        _save(data)
        return cleaned
