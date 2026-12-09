"""跨平台路径：开发目录、PyInstaller 资源目录、用户数据目录。

默认目录名已改为 FinPulse（Linux 小写 ``finpulse``）。旧版本留下的 ``Tboard``
目录如果存在，仍会继续读取，避免丢失既有自选、提醒、密钥和资讯缓存。

环境变量统一优先 ``FINPULSE_*``；``TBOARD_*`` 作为 legacy fallback 保留。
Electron 打包版会通过 FINPULSE_DATA_DIR / FINPULSE_CACHE_DIR 显式传入。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# 判断一个数据目录是否已经是新格式：只要存在任一用户文件就不再回退到旧目录。
_DATA_MARKERS = ("watchlist.json", "alerts.json", "telegram_bot_token", "1ms_key")
_CACHE_MARKERS = ("TradingNews",)


def env(name: str, default: str = "") -> str:
    """读取 FINPULSE_<name>，缺省时回退到 legacy TBOARD_<name>。

    Args:
        name: 不带前缀的变量名，例如 ``DATA_DIR``。
        default: 两个变量都未设置时的返回值。

    Returns:
        已解析的字符串值。
    """
    value = os.environ.get(f"FINPULSE_{name}")
    if value is None:
        value = os.environ.get(f"TBOARD_{name}")
    return default if value is None else value


def _env_path(name: str) -> Path | None:
    value = env(name)
    return Path(value).expanduser() if value else None


def portable_root() -> Path | None:
    """显式指定的可移动数据根；只有根目录存在 marker 且已承载自选时才启用。

    这样 U 盘/数据盘未挂载时会自动回退本地目录，不会因为路径存在就新建空数据。
    """
    candidate = _env_path("PORTABLE_DIR")
    if candidate is None:
        return None
    if not (candidate / "portable.json").exists():
        return None
    if not (candidate / "watchlist.json").exists():
        return None
    return candidate


def portable_expected() -> Path | None:
    """配置里「期望」的可移动数据根，不做可用性校验。

    与 :func:`portable_root` 的区别很关键：``portable_root`` 返回 None 可能是
    「没配置」，也可能是「配置了但盘没挂上」。交易库在便携盘上时，后者意味着
    **静默切换了数据目录**（订单历史、去重记录、对账基线全部换了一份），
    必须能被上层识别并降级，而不是当成「没配置」继续跑。
    """
    return _env_path("PORTABLE_DIR")


def portable_missing() -> bool:
    """配置了便携目录但当前不可用（盘未挂载 / marker 缺失）。"""
    expected = portable_expected()
    if expected is None:
        return False
    active = portable_root()
    return active is None or active != expected


def _prefer_legacy(new: Path, legacy: Path, markers: tuple[str, ...]) -> Path:
    """旧目录存在且新目录尚未承载用户数据时，继续沿用旧目录。"""
    if not legacy.exists() or new == legacy:
        return new
    if not new.exists():
        return legacy
    if any((new / marker).exists() for marker in markers):
        return new
    return legacy


def resource_dir() -> Path:
    """只读资源根目录：config / web/dist。"""
    override = _env_path("RESOURCE_DIR")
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
    override = _env_path("DATA_DIR")
    if override is not None:
        return override
    portable = portable_root()
    if portable is not None:
        return portable
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return _prefer_legacy(base / "FinPulse", base / "Tboard", _DATA_MARKERS)
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
        return _prefer_legacy(base / "FinPulse", base / "Tboard", _DATA_MARKERS)
    base = Path.home() / ".config"
    return _prefer_legacy(base / "finpulse", base / "tboard", _DATA_MARKERS)


def cache_dir() -> Path:
    """资讯库/归档等可重建数据。"""
    override = _env_path("CACHE_DIR")
    if override is not None:
        return override
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return _prefer_legacy(base / "FinPulse", base / "Tboard", _CACHE_MARKERS)
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
        return _prefer_legacy(base / "FinPulse", base / "Tboard", _CACHE_MARKERS)
    base = Path.home() / ".local" / "share"
    return _prefer_legacy(base / "finpulse", base / "tboard", _CACHE_MARKERS)


def news_dir() -> Path:
    override = _env_path("NEWS_DIR")
    if override is not None:
        return override
    # Linux 保持原有的共享归档优先；Windows/macOS 直接用本地缓存目录。
    if sys.platform.startswith("linux"):
        shared = Path("/run/media/lilei/DATATB/TradingNews")
        if shared.exists():
            return shared
    return cache_dir() / "TradingNews"
