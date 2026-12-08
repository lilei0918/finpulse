# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir spec for the FinPulse FastAPI backend.

Build (Windows):
    uv run pyinstaller finpulse-backend.spec --noconfirm --clean \
        --distpath backend-dist --workpath build/pyinstaller
"""
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

ROOT = Path(os.path.abspath(SPECPATH))

datas = [
    (str(ROOT / "web" / "dist"), "web/dist"),
    (str(ROOT / "config"), "config"),
]
binaries = []
hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("websockets")
    + collect_submodules("anyio")
)

# yfinance / curl_cffi 有动态导入和原生库，显式收集，避免 Windows 打包后
# 首次打开 TradFi 溢价时报 ModuleNotFoundError。
# Windows 没有系统 tzdata，ZoneInfo("America/New_York") 会失败，
# 直接导致盘前/盘后扩展行情拿不到。必须把 tzdata 的 zoneinfo 数据一起打包。
datas += collect_data_files("tzdata")

# ccxt.pro / aiohttp are imported by the trading private streams module.
hiddenimports += collect_submodules("ccxt.pro")
for package in ("yfinance", "curl_cffi", "edge_tts", "ccxt", "aiohttp"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

# Windows Credential Manager backend (installed only on Windows).
try:
    pkg_datas, pkg_binaries, pkg_hidden = collect_all("keyring")
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden
except Exception:
    pass

# Cryptofeed 3.x is installed only on Python >=3.13 (Windows package / new Linux
# runtime).  Keep the spec buildable on older 3.12 test machines.
try:
    pkg_datas, pkg_binaries, pkg_hidden = collect_all("cryptofeed")
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden
except Exception:
    pass

a = Analysis(
    ["run_backend.py"],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "PIL"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="finpulse-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="finpulse-backend",
)
