"""FinPulse 本地只读 MCP Server（stdio / JSON-RPC 2.0）。

## 为什么不用现成 SDK

MCP 的 stdio 传输就是「每行一个 JSON-RPC 消息」，握手三个方法
（initialize / tools/list / tools/call）。自己实现 60 行，换来：

- 零新依赖：不引入 mcp SDK，避免和现有 Python 3.13 / NixOS 环境打架
- 零网络：所有工具只读本地 SQLite（K 线库、衍生品库），不发任何外部请求
- 零写操作：没有下单、没有改自选、没有改配置 —— 审计面极小

## 安全边界

- **只读**：工具层不 import 任何交易/下单模块
- **不发网络**：全部走本地库，因此不会触发限频守卫或封禁
- **不伪造**：缺数据时返回 `null` / 空数组并注明原因，不用 0 或示例值填充

## 用法

    python -m app.mcp_server

Claude Code / Codex 侧配置（示例）：

    {
      "mcpServers": {
        "finpulse": {
          "command": "/home/lilei/Documents/finpulse/.venv/bin/python",
          "args": ["-m", "app.mcp_server"],
          "cwd": "/home/lilei/Documents/finpulse"
        }
      }
    }
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any, Callable, Optional

from .analysis.screener import Filters, candles_from_rows, scan, snapshot
from .analysis.volatility import regime as vol_regime
from .analysis.volatility import vol_cone
from .derivatives import DerivativeStore
from .kline_db import KlineStore
from .kline_integrity import analyze as analyze_integrity

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "finpulse", "version": "1.0.0"}

#: 单次返回的 K 线上限：MCP 客户端上下文有限，不能一次塞两万根。
MAX_BARS = 1500


# ---------------------------------------------------------------- 工具实现


def _store() -> KlineStore:
    return KlineStore()


def _candles(store: KlineStore, symbol: str, interval: str, market: str, limit: int):
    rows = store.load_bars(symbol.upper(), interval, market=market, last_n=limit)
    return candles_from_rows(rows.values()), rows


def tool_health(_args: dict) -> dict:
    """本地库健康概览：不是接口探活，而是"我手上有多少数据"。"""
    store = _store()
    try:
        markets = []
        for market in ("futures", "spot", "okx_swap"):
            symbols = store.list_symbols(market=market)
            markets.append({"market": market, "symbols": len(symbols)})
        return {
            "ok": True,
            "markets": markets,
            "note": "只统计本地 K 线库；实时行情请用 REST 网关",
        }
    finally:
        store.close()


def tool_symbols(args: dict) -> dict:
    market = str(args.get("market") or "futures")
    store = _store()
    try:
        return {"market": market, "symbols": store.list_symbols(market=market)[:500]}
    finally:
        store.close()


def tool_klines(args: dict) -> dict:
    symbol = str(args["symbol"])
    interval = str(args.get("interval") or "15m")
    market = str(args.get("market") or "futures")
    limit = max(1, min(int(args.get("limit") or 200), MAX_BARS))
    store = _store()
    try:
        candles, _ = _candles(store, symbol, interval, market, limit)
        if not candles:
            return {"symbol": symbol, "interval": interval, "market": market,
                    "bars": [], "note": "本地无该标的/周期的 K 线"}
        return {
            "symbol": symbol, "interval": interval, "market": market,
            "count": len(candles),
            "bars": [[c.ts, c.open, c.high, c.low, c.close, c.volume] for c in candles],
            "last_ts": candles[-1].ts,
            "source": "local-kline-db",
        }
    finally:
        store.close()


def tool_indicators(args: dict) -> dict:
    symbol = str(args["symbol"])
    interval = str(args.get("interval") or "15m")
    market = str(args.get("market") or "futures")
    store = _store()
    try:
        candles, _ = _candles(store, symbol, interval, market, 1200)
        snap = snapshot(symbol.upper(), candles, interval=interval)
        if snap is None:
            return {"symbol": symbol, "note": f"K 线不足（{len(candles)} 根），无法计算指标"}
        return {"symbol": symbol, "interval": interval, **snap.to_dict()}
    finally:
        store.close()


def tool_vol_regime(args: dict) -> dict:
    symbol = str(args["symbol"])
    interval = str(args.get("interval") or "15m")
    market = str(args.get("market") or "futures")
    store = _store()
    try:
        candles, _ = _candles(store, symbol, interval, market, 1200)
        if not candles:
            return {"symbol": symbol, "note": "本地无 K 线"}
        reg = vol_regime(candles)
        return {
            "symbol": symbol, "interval": interval, "bars": len(candles),
            "cone": [b.to_dict() for b in vol_cone(candles, interval=interval)],
            "regime": reg.to_dict() if reg else None,
            "note": "分位数口径：与自己历史比，不跨标的比绝对值",
        }
    finally:
        store.close()


def tool_screener(args: dict) -> dict:
    filters = Filters(
        rsi_min=args.get("rsi_min"), rsi_max=args.get("rsi_max"),
        atr_pct_min=args.get("atr_pct_min"), atr_pct_max=args.get("atr_pct_max"),
        rvol_min=args.get("rvol_min"),
        change_pct_min=args.get("change_pct_min"), change_pct_max=args.get("change_pct_max"),
        states=tuple(args.get("states") or ()),
        min_score=args.get("min_score"),
        sort=str(args.get("sort") or "score"),
        limit=int(args.get("limit") or 20),
    )
    store = _store()
    try:
        return scan(store, market=str(args.get("market") or "futures"),
                    interval=str(args.get("interval") or "15m"), filters=filters)
    finally:
        store.close()


def tool_derivatives(args: dict) -> dict:
    symbol = str(args["symbol"]).upper()
    since = int(time.time() * 1000) - int(args.get("hours") or 24) * 3_600_000
    store = DerivativeStore()
    try:
        return {
            "symbol": symbol,
            "oi_latest": store.oi_latest(symbol),
            "oi_series": store.oi_series(symbol, since_ms=since, limit=200),
            "funding": store.funding_series(symbol, limit=50),
            "liquidations": store.liquidation_stats(symbol, since_ms=since, bucket_ms=3_600_000),
            "note": "来源独立：OI/资金费率/清算各自采集，不跨交易所合并",
        }
    finally:
        store.close()


def tool_data_quality(args: dict) -> dict:
    symbol = str(args["symbol"]).upper()
    interval = str(args.get("interval") or "15m")
    market = str(args.get("market") or "futures")
    store = _store()
    try:
        rows = store.load_bars(symbol, interval, market=market, last_n=MAX_BARS)
        bars = list(rows.values())
        report = analyze_integrity(symbol, interval, bars, now_ts=int(time.time() * 1000))
        return {
            "symbol": symbol, "interval": interval,
            "count": report.count,
            "complete": report.complete,
            "missing_count": report.missing_count,
            "gaps": [list(g) for g in report.gaps[:50]],
            "duplicates": len(report.duplicates),
            "out_of_order": len(report.out_of_order),
            "bad_ohlc": len(report.bad_ohlc),
            "open_bars": report.open_bars[:10],
            "coverage": [report.coverage_start, report.coverage_end],
            "detail": report.detail,
        }
    finally:
        store.close()


# ---------------------------------------------------------------- 工具声明

TOOLS: list[dict] = [
    {
        "name": "fp_health",
        "description": "FinPulse 本地数据概览：各市场可用标的数量。只读，不探活外部接口。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "_fn": tool_health,
    },
    {
        "name": "fp_symbols",
        "description": "列出某市场下本地有 K 线的标的（最多 500 个）。",
        "inputSchema": {
            "type": "object",
            "properties": {"market": {"type": "string", "enum": ["futures", "spot", "okx_swap"]}},
            "additionalProperties": False,
        },
        "_fn": tool_symbols,
    },
    {
        "name": "fp_klines",
        "description": "读取本地历史 K 线（最多 1500 根），返回 [ts, open, high, low, close, volume]。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string", "description": "如 BTCUSDT"},
                "interval": {"type": "string", "description": "1m/5m/15m/1h/4h/1d 等"},
                "market": {"type": "string", "enum": ["futures", "spot", "okx_swap"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_BARS},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
        "_fn": tool_klines,
    },
    {
        "name": "fp_indicators",
        "description": "指标快照：RSI / ATR% / 相对成交量 / BOS / CHoCH / 波动状态。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "interval": {"type": "string"},
                "market": {"type": "string", "enum": ["futures", "spot", "okx_swap"]},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
        "_fn": tool_indicators,
    },
    {
        "name": "fp_vol_regime",
        "description": "波动锥（多持有期分位）+ 波动状态（SQUEEZE/NORMAL/EXPANSION）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "interval": {"type": "string"},
                "market": {"type": "string", "enum": ["futures", "spot", "okx_swap"]},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
        "_fn": tool_vol_regime,
    },
    {
        "name": "fp_screener",
        "description": "横截面选股/选币：按 RSI、ATR%、相对量、涨跌幅、波动状态筛选并排序。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "market": {"type": "string", "enum": ["futures", "spot", "okx_swap"]},
                "interval": {"type": "string"},
                "rsi_min": {"type": "number"}, "rsi_max": {"type": "number"},
                "atr_pct_min": {"type": "number"}, "atr_pct_max": {"type": "number"},
                "rvol_min": {"type": "number"},
                "change_pct_min": {"type": "number"}, "change_pct_max": {"type": "number"},
                "states": {"type": "array", "items": {"type": "string"}},
                "min_score": {"type": "number"},
                "sort": {"type": "string", "enum": ["score", "change_pct", "rvol", "atr_pct", "symbol"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "additionalProperties": False,
        },
        "_fn": tool_screener,
    },
    {
        "name": "fp_derivatives",
        "description": "衍生品数据：未平仓量序列、资金费率、清算统计（各来源独立）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "hours": {"type": "integer", "minimum": 1, "maximum": 168},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
        "_fn": tool_derivatives,
    },
    {
        "name": "fp_data_quality",
        "description": "K 线完整性检查：缺口、重复、乱序、坏 OHLC、未收盘根。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbol": {"type": "string"},
                "interval": {"type": "string"},
                "market": {"type": "string", "enum": ["futures", "spot", "okx_swap"]},
            },
            "required": ["symbol"],
            "additionalProperties": False,
        },
        "_fn": tool_data_quality,
    },
]

_BY_NAME: dict[str, dict] = {t["name"]: t for t in TOOLS}


def _public_tools() -> list[dict]:
    """对外声明时去掉内部字段 `_fn`。"""
    return [{k: v for k, v in t.items() if not k.startswith("_")} for t in TOOLS]


# ---------------------------------------------------------------- JSON-RPC


def _ok(msg_id: Any, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _err(msg_id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle(message: dict) -> Optional[dict]:
    """处理一条 JSON-RPC 消息。通知（无 id）返回 None，不产生响应。"""
    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}

    if method == "initialize":
        return _ok(msg_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        })
    if method in ("notifications/initialized", "initialized"):
        return None
    if method == "ping":
        return _ok(msg_id, {})
    if method == "tools/list":
        return _ok(msg_id, {"tools": _public_tools()})
    if method == "tools/call":
        name = params.get("name")
        spec = _BY_NAME.get(str(name))
        if spec is None:
            return _err(msg_id, -32602, f"未知工具：{name}")
        fn: Callable[[dict], Any] = spec["_fn"]
        try:
            payload = fn(params.get("arguments") or {})
            return _ok(msg_id, {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                "isError": False,
            })
        except KeyError as exc:
            return _ok(msg_id, {
                "content": [{"type": "text", "text": f"缺少参数：{exc}"}],
                "isError": True,
            })
        except Exception as exc:  # noqa: BLE001 - 工具层不能把异常抛给客户端
            return _ok(msg_id, {
                "content": [{"type": "text", "text": f"工具执行失败：{type(exc).__name__}: {exc}"}],
                "isError": True,
            })
    return _err(msg_id, -32601, f"未实现的方法：{method}")


def serve(stdin=None, stdout=None) -> None:
    """stdio 主循环：一行一条消息，逐条响应。"""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            stdout.write(json.dumps(_err(None, -32700, f"JSON 解析失败：{exc}")) + "\n")
            stdout.flush()
            continue
        response = handle(message)
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()


if __name__ == "__main__":
    serve()
