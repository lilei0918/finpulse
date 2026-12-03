"""桌面版后端入口：供 PyInstaller / Electron 子进程调用。

开发时仍可用 `uv run uvicorn app.main:app --host 127.0.0.1 --port 8765`。

日志：
    * `LOG_LEVEL`（优先读 `FINPULSE_LOG_LEVEL`，兼容 `TBOARD_LOG_LEVEL`；
      也接受裸 `LOG_LEVEL`，默认 info）同时作用于根 logger；uvicorn 自己的
      `--log-level` 仍由 uvicorn.run 的同名参数控制，不在此改动。
    * `FINPULSE_LOG_JSON=1` 时把根 logger 的 Formatter 换成单行 JSON
      （ts / level / logger / msg），便于 journald / 日志管道检索。
"""
from __future__ import annotations

import json
import logging
import multiprocessing
import os
from datetime import datetime, timezone
from typing import Any

import uvicorn

from app.main import app
from app.paths import env


class JsonLogFormatter(logging.Formatter):
    """把日志记录序列化为单行 JSON，字段固定为 ts/level/logger/msg。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _log_level() -> str:
    """解析日志级别：FINPULSE_LOG_LEVEL > TBOARD_LOG_LEVEL > 裸 LOG_LEVEL。"""
    return env("LOG_LEVEL") or os.environ.get("LOG_LEVEL") or "info"


def configure_logging(log_level: str) -> None:
    """应用 LOG_LEVEL；FINPULSE_LOG_JSON=1 时启用 JSON 格式。

    仅调整标准库 logging 的根 logger / handler，不改变 uvicorn 启动参数，
    也不接管 uvicorn 自己的 LOGGING_CONFIG。
    """
    level = logging.getLevelNamesMapping().get(log_level.strip().upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    if _truthy(env("LOG_JSON")):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        root.handlers[:] = [handler]


def main() -> None:
    # PyInstaller 在 Windows 上必须调用，避免子进程重复启动。
    multiprocessing.freeze_support()
    host = env("HOST", "127.0.0.1")
    port = int(env("PORT", "8765"))
    log_level = _log_level()
    configure_logging(log_level)
    uvicorn.run(app, host=host, port=port, log_level=log_level)


if __name__ == "__main__":
    main()
