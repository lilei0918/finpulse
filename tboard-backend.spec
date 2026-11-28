# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller onedir spec for the Tboard FastAPI backend.

Build (Windows):
    uv run pyinstaller tboard-backend.spec --noconfirm --clean \
        --distpath backend-dist --workpath build/pyinstaller
"""
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(os.path.abspath(SPECPATH))

datas = [
    (str(ROOT / "web" / "dist"), "web/dist"),
    (str(ROOT / "config"), "config"),
]

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("websockets")
    + collect_submodules("anyio")
)

a = Analysis(
    ["run_backend.py"],
    pathex=[str(ROOT)],
    binaries=[],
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
    name="tboard-backend",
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
    name="tboard-backend",
)
