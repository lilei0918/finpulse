"""Structural Sharing 时间字段回归（使用前端 Node 测试脚本）。"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


def test_snapshot_merge_keeps_latest_times_without_invalidating_quotes():
    node = shutil.which("node")
    if not node or not (WEB / "node_modules" / "typescript").exists():
        pytest.skip("Node/TypeScript 依赖不可用")
    result = subprocess.run(
        [node, "scripts/test-snapshot-merge.mjs"],
        cwd=WEB, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert "5 checks passed" in result.stdout
