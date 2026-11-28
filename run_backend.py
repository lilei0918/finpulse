"""桌面版后端入口：供 PyInstaller / Electron 子进程调用。

开发时仍可用 `uv run uvicorn app.main:app --host 127.0.0.1 --port 8765`。
"""
from __future__ import annotations

import multiprocessing
import os

import uvicorn

from app.main import app


def main() -> None:
    # PyInstaller 在 Windows 上必须调用，避免子进程重复启动。
    multiprocessing.freeze_support()
    host = os.environ.get("TBOARD_HOST", "127.0.0.1")
    port = int(os.environ.get("TBOARD_PORT", "8765"))
    log_level = os.environ.get("TBOARD_LOG_LEVEL", "info")
    uvicorn.run(app, host=host, port=port, log_level=log_level)


if __name__ == "__main__":
    main()
