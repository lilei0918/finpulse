"""测量启动器必须同时替换图表 feed 实际使用的 WS 地址。"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_bench_launcher_rewrites_chart_stream_address():
    env = dict(os.environ)
    env.update({
        "PYTHONPATH": str(ROOT),
        "T0_MOCK_BASE": "http://127.0.0.1:19876",
        "T0_MOCK_WS": "ws://127.0.0.1:19876",
    })
    code = "\n".join([
        "import scripts.bench.t0_backend as b",
        "want = 'ws://127.0.0.1:19876/market/stream'",
        "assert b.futures_mod.WS_MARKET == want, b.futures_mod.WS_MARKET",
        "assert b.fklines_mod.WS_MARKET == want, b.fklines_mod.WS_MARKET",
        "assert b.fklines_mod.ARCHIVE.startswith('http://127.0.0.1:19876/')",
        "print('ok')",
    ])
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=str(ROOT), env=env,
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ok"
