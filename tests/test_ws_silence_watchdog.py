"""WS 静默看门狗：连着但收不到数据时必须主动重连。

线上实测：报价源 `connected=True`、`reconnects=0`、`error_count=0`、
没有任何关闭/异常日志，但 20 秒 0 条消息 —— 循环永久挂住，行情"安静地断了"。
根因是 `async for raw in ws` 没有超时：连接看着开着就永远等下去。
"""
from __future__ import annotations

import asyncio

import pytest

from app.sources.binance_ws import BinanceWSConnection, ConnState


class _SilentWS:
    """永不返回数据的连接（模拟半死连接）。"""

    def __init__(self):
        self.closed = False

    async def recv(self):
        await asyncio.sleep(3600)

    async def send(self, *_a, **_k):
        return None


def test_silence_timeout_is_configurable_and_floored(monkeypatch):
    monkeypatch.setenv("FINPULSE_WS_SILENCE_S", "1")
    conn = BinanceWSConnection("t", "wss://x", [], lambda d: None, ConnState())
    assert conn.silence_timeout_s == 15.0, "下限 15s，避免抖动导致误重连"

    monkeypatch.setenv("FINPULSE_WS_SILENCE_S", "45")
    conn = BinanceWSConnection("t", "wss://x", [], lambda d: None, ConnState())
    assert conn.silence_timeout_s == 45.0


def test_zero_disables_watchdog_for_kline_streams(monkeypatch):
    """K 线流必须能关掉看门狗：4h/1d 冷门标的长达几十分钟没消息是正常的。"""
    monkeypatch.delenv("FINPULSE_WS_SILENCE_S", raising=False)
    conn = BinanceWSConnection("chart", "wss://x", [], lambda d: None, ConnState(),
                               silence_timeout_s=0)
    assert conn.silence_timeout_s == 0


def test_kline_connection_disables_watchdog():
    from pathlib import Path as _P
    src = _P("app/sources/futures_klines.py").read_text(encoding="utf-8")
    assert "silence_timeout_s=0" in src, "K 线连接必须显式关闭看门狗"


def test_default_silence_timeout_is_90s(monkeypatch):
    monkeypatch.delenv("FINPULSE_WS_SILENCE_S", raising=False)
    conn = BinanceWSConnection("t", "wss://x", [], lambda d: None, ConnState())
    assert conn.silence_timeout_s == 90.0


def test_loop_uses_timeout_instead_of_async_for():
    """必须用带超时的 recv：`async for` 在静默连接上会永久阻塞。"""
    from pathlib import Path
    src = Path("app/sources/binance_ws.py").read_text(encoding="utf-8")
    assert "asyncio.wait_for(ws.recv()" in src
    assert "except asyncio.TimeoutError:" in src
    assert "静默" in src
