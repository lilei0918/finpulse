"""跨平台路径：开发目录、PyInstaller 资源目录、用户数据目录。

Windows 使用 %APPDATA% / %LOCALAPPDATA%，macOS 使用 Application Support /
Caches，Linux 保持原来的 ~/.config/tboard 与 ~/.local/share/tboard。
Electron 打包版会通过 TBOARD_DATA_DIR / TBOARD_CACHE_DIR 显式传入。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value).expanduser() if value else None


def resource_dir() -> Path:
    """只读资源根目录：config / web/dist。"""
    override = _env_path("TBOARD_RESOURCE_DIR")
    if override is not None:
        return override
    # PyInstaller onedir: sys._MEIPASS 指向 _internal 目录。
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    # 源码运行：app/paths.py -> app -> 仓库根目录。
    return Path(__file__).resolve().parent.parent


def config_dir() -> Path:
    return resource_dir() / "config"


def web_dist() -> Path:
    return resource_dir() / "web" / "dist"


def data_dir() -> Path:
    """用户配置/密钥/自选/提醒。"""
    override = _env_path("TBOARD_DATA_DIR")
    if override is not None:
        return override
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Roaming") / "Tboard"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Tboard"
    return Path.home() / ".config" / "tboard"


def cache_dir() -> Path:
    """资讯库/归档等可重建数据。"""
    override = _env_path("TBOARD_CACHE_DIR")
    if override is not None:
        return override
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Local") / "Tboard"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "Tboard"
    return Path.home() / ".local" / "share" / "tboard"


def news_dir() -> Path:
    override = _env_path("TBOARD_NEWS_DIR")
    if override is not None:
        return override
    # Linux 保持原有的共享归档优先；Windows/macOS 直接用本地缓存目录。
    if sys.platform.startswith("linux"):
        shared = Path("/run/media/lilei/DATATB/TradingNews")
        if shared.exists():
            return shared
    return cache_dir() / "TradingNews"
