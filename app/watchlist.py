"""用户自选：持久化到 ~/.config/tboard/watchlist.json（600）。

结构：
{
  "binance": [{"ticker": "BABA", "name": "阿里巴巴"}],
  "futu":    [{"code": "US.BABA", "name": "阿里巴巴", "sec_type": "STOCK"}]
}

只保存用户主动添加的标；内置清单（config/*.yaml）不在这里。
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
_EMPTY: dict[str, list] = {"binance": [], "futu": []}


def path() -> Path:
    return Path(os.environ.get("TBOARD_WATCHLIST_PATH", str(DEFAULT_PATH))).expanduser()


def load() -> dict:
    p = path()
    if not p.exists():
        return {"binance": [], "futu": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        log.warning("读取自选失败 %s: %s", p, exc)
        return {"binance": [], "futu": []}
    out = {"binance": [], "futu": []}
    for kind in ("binance", "futu"):
        rows = data.get(kind)
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    out[kind].append(row)
    return out


def _save(data: dict) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(p)
    os.chmod(p, 0o600)


def add(kind: str, entry: dict) -> dict:
    """添加一条自选；重复时返回原有记录。"""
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
        _save(data)
        return True


def has(kind: str, value: str) -> bool:
    key_field = "ticker" if kind == "binance" else "code"
    value = str(value or "").upper().strip()
    return any(str(r.get(key_field) or "").upper() == value for r in load()[kind])
