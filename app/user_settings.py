"""共享的轻量 UI 设置（当前只有自选分组）。

自选分组决定「收藏 / 我的分组」的内容，必须和 watchlist.json 一样放在
``data_dir()`` 里，才能让 NixOS 浏览器与 Windows Electron 看到同一组收藏。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .paths import data_dir

GROUPS_FILE = "ui-groups.json"
_MAX_GROUPS = 200
_MAX_ASSIGNMENTS = 10_000


def groups_path() -> Path:
    return data_dir() / GROUPS_FILE


def _validate(config: Any) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise ValueError("config 必须是对象")
    groups = config.get("groups")
    if not isinstance(groups, list) or not groups:
        raise ValueError("groups 必须是非空数组")
    if len(groups) > _MAX_GROUPS:
        raise ValueError("分组数量超限")
    seen: set[str] = set()
    clean_groups = []
    for group in groups:
        if not isinstance(group, dict):
            raise ValueError("分组必须是对象")
        gid = group.get("id")
        name = group.get("name")
        if not isinstance(gid, str) or not gid.strip() or not isinstance(name, str) or not name.strip():
            raise ValueError("分组 id/name 必须是非空字符串")
        if gid in seen:
            raise ValueError(f"重复分组 id: {gid}")
        seen.add(gid)
        clean_groups.append({"id": gid[:80], "name": name[:80]})
    assignments = config.get("assignments") or {}
    if not isinstance(assignments, dict) or len(assignments) > _MAX_ASSIGNMENTS:
        raise ValueError("assignments 非法或超限")
    clean_assignments: dict[str, str] = {}
    for key, value in assignments.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ValueError("assignments 必须是字符串映射")
        clean_assignments[key[:160]] = value[:80]
    def strings(name: str) -> list[str]:
        value = config.get(name) or []
        if not isinstance(value, list):
            raise ValueError(f"{name} 必须是数组")
        return [str(item)[:160] for item in value if isinstance(item, str)]
    # favorites 与「自选 / 分组」解耦，单独保存用户真正想盯的星标集合。
    # 缺省（旧文件没有该字段）保持 None，用于前端区分「未初始化」与「空收藏」。
    raw_favorites = config.get("favorites")
    favorites: list[str] | None
    if raw_favorites is None:
        favorites = None
    else:
        if not isinstance(raw_favorites, list):
            raise ValueError("favorites 必须是数组")
        favorites = []
        seen_fav: set[str] = set()
        for item in raw_favorites:
            if not isinstance(item, str):
                continue
            key = item[:160]
            if key and key not in seen_fav:
                seen_fav.add(key)
                favorites.append(key)
    return {
        "groups": clean_groups,
        "assignments": clean_assignments,
        "collapsed": strings("collapsed"),
        "pinned": strings("pinned"),
        "groupView": bool(config.get("groupView", True)),
        "favorites": favorites,
    }


def load() -> dict[str, Any] | None:
    path = groups_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return _validate(raw)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def save(config: Any) -> dict[str, Any]:
    clean = _validate(config)
    path = groups_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".ui-groups-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(clean, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
    return clean
