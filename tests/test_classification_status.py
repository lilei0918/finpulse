"""分类元数据中的上市状态与港股代码映射。"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _symbols() -> dict:
    payload = json.loads((ROOT / "web/src/classification.generated.json").read_text(encoding="utf-8"))
    return payload["symbols"]


def test_named_contracts_are_marked_listed():
    symbols = _symbols()
    for base in ("ANT", "SPCX", "SPCXUSD1", "ZHIPU", "UNITREE"):
        assert symbols[base]["listing_status"] == "listed", base


def test_only_private_companies_remain_pre_ipo():
    symbols = _symbols()
    for base in ("OPENAI", "MINIMAX", "MOONSHOT"):
        assert symbols[base]["listing_status"] == "pre_ipo", base


def test_hk_five_digit_codes_map_to_four_digit_classification():
    symbols = _symbols()
    assert symbols["0700"]["underlying_market"] == "HK"
    assert symbols["9988"]["underlying_market"] == "HK"
