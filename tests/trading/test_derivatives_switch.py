"""DERIVATIVES=0 必须同时关掉所有衍生品采集入口。

用户不用 OI / 资金费率 / 多空比 / 强平时，这些请求纯属浪费币安 REST 权重
（418 限频就是它们打出来的）。开关漏掉任何一个入口，都会继续偷偷轮询。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "app"


def _source(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_main_gates_collector_and_v2_scheduler():
    src = _source("main.py")
    assert 'derivatives_on = env("DERIVATIVES", "1")' in src, "缺少统一的衍生品开关"
    # V1 采集器
    assert "if derivatives_on:" in src, "V1 衍生品采集未被开关控制"
    # V2 调度器（OI / 多空比 / 资金费率）
    block = src[src.index("MarketDataV2Scheduler("):]
    assert "and derivatives_on" in src[:src.index("MarketDataV2Scheduler(")], \
        "V2 调度器未被衍生品开关控制"
    # 强平 WS 频道
    assert 'channels=["liquidations"] if (primary and derivatives_on)' in src, \
        "强平频道未被衍生品开关控制"


def test_quote_source_drops_derivative_channels():
    src = _source("market_data/quote_source.py")
    assert 'derivative_channels = env("DERIVATIVES", "1")' in src
    assert 'channels = ["trades", "ticker"]' in src
    # funding / open_interest 只在开关打开时才订阅（cryptofeed 会走 REST 轮询）
    assert 'if derivative_channels and self.exchange != "binance":' in src
