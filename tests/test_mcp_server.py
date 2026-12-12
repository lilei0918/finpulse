"""MCP Server 的协议层与工具层测试。

分两类：
1. 协议层：initialize / tools/list / tools/call / 未知方法 / 坏 JSON —— 用纯内存
   stdin/stdout 走一遍，不启动进程。
2. 工具层：对着临时 SQLite 灌入合成 K 线，验证返回值结构与"缺数据不伪造"。

不碰生产库、不发网络请求。
"""
from __future__ import annotations

import io
import json
import math

import pytest

from app import mcp_server as mcp
from app.indicators.types import Candle
from app.kline_db import KlineStore


def _roundtrip(messages: list[dict]) -> list[dict]:
    stdin = io.StringIO("\n".join(json.dumps(m) for m in messages) + "\n")
    stdout = io.StringIO()
    mcp.serve(stdin=stdin, stdout=stdout)
    return [json.loads(line) for line in stdout.getvalue().strip().split("\n") if line]


def test_initialize_declares_protocol_and_server():
    (resp,) = _roundtrip([{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}])
    assert resp["result"]["protocolVersion"] == mcp.PROTOCOL_VERSION
    assert resp["result"]["serverInfo"]["name"] == "finpulse"
    assert "tools" in resp["result"]["capabilities"]


def test_notification_gets_no_response():
    out = _roundtrip([{"jsonrpc": "2.0", "method": "notifications/initialized"}])
    assert out == [], "通知不应产生响应"


def test_tools_list_is_declared_and_has_no_internal_fields():
    (resp,) = _roundtrip([{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}])
    tools = resp["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"fp_health", "fp_klines", "fp_indicators", "fp_screener",
            "fp_data_quality", "fp_derivatives"} <= names
    for tool in tools:
        assert not any(k.startswith("_") for k in tool), "内部字段不能暴露给客户端"
        assert tool["inputSchema"]["type"] == "object"


def test_unknown_method_returns_jsonrpc_error():
    (resp,) = _roundtrip([{"jsonrpc": "2.0", "id": 3, "method": "no/such"}])
    assert resp["error"]["code"] == -32601


def test_bad_json_returns_parse_error():
    stdout = io.StringIO()
    mcp.serve(stdin=io.StringIO("{not json\n"), stdout=stdout)
    resp = json.loads(stdout.getvalue())
    assert resp["error"]["code"] == -32700


def test_unknown_tool_is_an_error_not_a_crash():
    (resp,) = _roundtrip([{
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "nope", "arguments": {}},
    }])
    assert resp["error"]["code"] == -32602


# ---------------------------------------------------------------- 工具层


@pytest.fixture()
def store(tmp_path, monkeypatch):
    path = tmp_path / "kline.db"
    db = KlineStore(path)
    closes = [100 + math.sin(i / 6) * 3 for i in range(600)]
    rows = []
    for i, close in enumerate(closes):
        prev = closes[i - 1] if i else close
        rows.append([i * 900_000, prev, max(prev, close) * 1.001,
                     min(prev, close) * 0.999, close, 100.0])
    db.stage_bars("AAAUSDT", "15m", rows, source="test", closed=True, market="futures")
    db.flush()
    # 工具会在 finally 里 close() 自己那份 store；这里每次新建，
    # 与生产语义一致（每个工具调用独立连接），也避免共用实例被关掉。
    monkeypatch.setattr(mcp, "_store", lambda: KlineStore(path))
    yield db
    db.close()


def test_fp_klines_returns_rows(store):
    out = mcp.tool_klines({"symbol": "AAAUSDT", "interval": "15m", "limit": 50})
    assert out["count"] == 50
    assert len(out["bars"][0]) == 6
    assert out["source"] == "local-kline-db"


def test_fp_klines_missing_symbol_is_explicit(store):
    out = mcp.tool_klines({"symbol": "NOPEUSDT", "interval": "15m"})
    assert out["bars"] == []
    assert "本地无" in out["note"], "缺数据必须说明，不能返回伪造行"


def test_fp_indicators_and_regime(store):
    ind = mcp.tool_indicators({"symbol": "AAAUSDT", "interval": "15m"})
    assert ind["rsi"] is not None
    reg = mcp.tool_vol_regime({"symbol": "AAAUSDT", "interval": "15m"})
    assert reg["regime"]["state"] in ("SQUEEZE", "NORMAL", "EXPANSION")
    assert reg["cone"], "样本足够时应给出波动锥"


def test_fp_data_quality_reports_gaps(store):
    out = mcp.tool_data_quality({"symbol": "AAAUSDT", "interval": "15m"})
    assert out["count"] > 0
    assert "gaps" in out and "complete" in out


def test_fp_screener_filters(store):
    out = mcp.tool_screener({"market": "futures", "interval": "15m", "limit": 5})
    assert out["universe"] == 1
    assert out["rows"][0]["symbol"] == "AAAUSDT"


def test_tools_call_wraps_result_as_text_content(store):
    (resp,) = _roundtrip([{
        "jsonrpc": "2.0", "id": 9, "method": "tools/call",
        "params": {"name": "fp_klines", "arguments": {"symbol": "AAAUSDT", "limit": 5}},
    }])
    assert resp["result"]["isError"] is False
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["count"] == 5


def test_tools_call_reports_missing_argument_as_error(store):
    (resp,) = _roundtrip([{
        "jsonrpc": "2.0", "id": 10, "method": "tools/call",
        "params": {"name": "fp_klines", "arguments": {}},
    }])
    assert resp["result"]["isError"] is True
    assert "缺少参数" in resp["result"]["content"][0]["text"]
