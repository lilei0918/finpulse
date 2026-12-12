"""最近一次扩展时段缓存：落盘、过期、损坏容错与接口兜底，全程不联网。"""

from __future__ import annotations

import json
import time
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app import extended_last
from app import main as main_module


# 用"相对现在"的时间戳，而不是写死日期：
# `extended_last.DEFAULT_MAX_AGE_DAYS = 7`，写死 2026-12-04 的夹具在 12-11 之后
# 就会被判定过期 → 缓存不命中 → 断言 `calls == []` 失败。测试不该随时间腐烂。
QUOTE_TS = int((time.time() - 86_400) * 1000)  # 昨天同一时刻
# 日期按**美东**算：接口展示的是 ET 盘后日期，用本地时区会差一天（实测踩过）。
QUOTE_DATE = datetime.fromtimestamp(
    QUOTE_TS / 1000, ZoneInfo("America/New_York")).strftime("%m-%d")

NVIDIA_QUOTE = {
    "session": "post",
    "price": 133.63,
    "change_pct": -3.73,
    "regular_price": 138.81,
    "ts": QUOTE_TS,
}


@pytest.fixture()
def cache(tmp_path, monkeypatch):
    """把 cache_dir 指到临时目录：测试绝不能写真实用户数据。"""
    monkeypatch.setenv("FINPULSE_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("TBOARD_CACHE_DIR", raising=False)
    return tmp_path


def _item(key: str, symbol: str, source: str, market: str):
    return SimpleNamespace(key=key, symbol=symbol, source=source, market=market)


def _prepare_endpoint(monkeypatch, items: dict, *, session: str, quotes: dict,
                      yahoo=None):
    async def fake_extended(_client, _stubs, **_kwargs):
        return quotes

    calls: list = []

    async def fake_yahoo(_client, item):
        calls.append(str(item.symbol))
        return yahoo

    def fake_session(_market, _ts):
        return {"session": session}

    monkeypatch.setattr(main_module, "fetch_extended_quotes", fake_extended)
    monkeypatch.setattr(main_module, "fetch_yahoo_extended", fake_yahoo)
    monkeypatch.setattr(main_module, "session_for", fake_session)
    monkeypatch.setattr(main_module.app.state, "store",
                        SimpleNamespace(config=SimpleNamespace(items=items)), raising=False)
    monkeypatch.setattr(main_module.app.state, "http", object(), raising=False)
    return calls


def test_put_many_then_load_roundtrip(cache):
    extended_last.put_many({"NVDA": NVIDIA_QUOTE})

    payload = extended_last.load()
    assert payload["version"] == 1
    row = payload["items"]["NVDA"]
    assert row["session"] == "post"
    assert row["price"] == pytest.approx(133.63)
    assert row["change_pct"] == pytest.approx(-3.73)
    assert row["regular_price"] == pytest.approx(138.81)
    assert row["quote_ts"] == QUOTE_TS
    assert row["quote_date"] == QUOTE_DATE
    # 原子写：临时文件不得残留。
    assert [p.name for p in cache.iterdir()] == ["extended_last.json"]


def test_put_many_merges_and_overwrites(cache):
    extended_last.put_many({"NVDA": NVIDIA_QUOTE})
    extended_last.put_many({
        "AAPL": {"session": "pre", "price": 200.0, "change_pct": 1.0,
                 "regular_price": 198.0, "ts": QUOTE_TS},
        "NVDA": {"session": "pre", "price": 140.0, "change_pct": 0.5,
                 "regular_price": 139.3, "ts": QUOTE_TS},
    })

    items = extended_last.load()["items"]
    assert set(items) == {"AAPL", "NVDA"}
    assert items["NVDA"]["session"] == "pre"
    assert items["NVDA"]["price"] == pytest.approx(140.0)


def test_put_many_drops_invalid_quotes(cache):
    extended_last.put_many({
        "BAD": {"session": "regular", "price": 1.0, "change_pct": 0.0},
        "NOPRICE": {"session": "post", "change_pct": 1.0},
        "NAN": {"session": "post", "price": float("nan"), "change_pct": 1.0},
    })
    assert extended_last.load()["items"] == {}


def test_get_returns_none_beyond_max_age(cache):
    now = QUOTE_TS / 1000 + 8 * 86_400
    extended_last.put_many({"NVDA": NVIDIA_QUOTE})

    assert extended_last.get("NVDA", max_age_days=7, now=now) is None
    fresh = extended_last.get("NVDA", max_age_days=30, now=now)
    assert fresh is not None
    assert fresh["quote_date"] == QUOTE_DATE


def test_prune_removes_expired_entries(cache):
    extended_last.put_many({
        "NVDA": NVIDIA_QUOTE,
        "OLD": {"session": "post", "price": 10.0, "change_pct": 1.0,
                "ts": QUOTE_TS - 9 * 86_400_000},
    })
    now = QUOTE_TS / 1000 + 86_400

    assert extended_last.prune(max_age_days=7, now=now) == 1
    assert set(extended_last.load()["items"]) == {"NVDA"}
    assert extended_last.prune(max_age_days=7, now=now) == 0


def test_load_tolerates_corrupt_file(cache):
    (cache / "extended_last.json").write_text("{not json", encoding="utf-8")

    assert extended_last.load() == {"version": 1, "items": {}}
    assert extended_last.get("NVDA") is None
    # 损坏后仍能正常重写。
    extended_last.put_many({"NVDA": NVIDIA_QUOTE})
    assert "NVDA" in extended_last.load()["items"]


@pytest.mark.asyncio
async def test_extended_batch_returns_last_when_closed(cache, monkeypatch):
    items = {"NVDA.US": _item("NVDA.US", "NVDA", "global_stock", "us")}
    calls = _prepare_endpoint(monkeypatch, items, session="closed", quotes={},
                             yahoo=NVIDIA_QUOTE)
    # 缓存预置后应直接命中，不再打 Yahoo。
    extended_last.put_many({"NVDA": NVIDIA_QUOTE})

    data = json.loads((await main_module.api_extended_batch({"keys": ["NVDA.US"]})).body)

    assert data["session"] == "closed"
    assert data["items"] == {}
    # quality 只反映当前时段，不因为有历史兜底就变 ok。
    assert data["quality"] == "insufficient"
    assert data["last"]["NVDA.US"] == {
        "session": "post", "price": pytest.approx(133.63),
        "change_pct": pytest.approx(-3.73),
        "regular_price": pytest.approx(138.81), "quote_date": QUOTE_DATE,
    }
    assert calls == []


@pytest.mark.asyncio
async def test_extended_batch_yahoo_fallback_persists(cache, monkeypatch):
    items = {"NVDA.US": _item("NVDA.US", "NVDA", "global_stock", "us")}
    calls = _prepare_endpoint(monkeypatch, items, session="closed", quotes={},
                             yahoo=NVIDIA_QUOTE)

    data = json.loads((await main_module.api_extended_batch({"keys": ["NVDA.US"]})).body)

    assert calls == ["NVDA"]
    assert data["last"]["NVDA.US"]["quote_date"] == QUOTE_DATE
    # 兜底结果必须落盘，下次休市无需再打 Yahoo。
    assert extended_last.load()["items"]["NVDA"]["price"] == pytest.approx(133.63)


@pytest.mark.asyncio
async def test_extended_batch_no_last_during_regular_session(cache, monkeypatch):
    items = {"NVDA.US": _item("NVDA.US", "NVDA", "global_stock", "us")}
    calls = _prepare_endpoint(monkeypatch, items, session="regular", quotes={},
                             yahoo=NVIDIA_QUOTE)
    # 即使有历史缓存，盘中也不能返回 last：否则会显示昨天的「盘后」标签。
    extended_last.put_many({"NVDA": NVIDIA_QUOTE})

    data = json.loads((await main_module.api_extended_batch({"keys": ["NVDA.US"]})).body)

    assert data["session"] == "regular"
    assert data["last"] == {}
    assert calls == []


@pytest.mark.asyncio
async def test_extended_batch_last_only_contains_stock_keys(cache, monkeypatch):
    items = {
        "NVDA.US": _item("NVDA.US", "NVDA", "global_stock", "us"),
        "NVDAUSDT.PERP": _item("NVDAUSDT.PERP", "NVDAUSDT", "binance_tradifi", "us_perp"),
    }
    calls = _prepare_endpoint(monkeypatch, items, session="closed", quotes={},
                             yahoo=NVIDIA_QUOTE)
    extended_last.put_many({"NVDA": NVIDIA_QUOTE})

    data = json.loads((await main_module.api_extended_batch(
        {"keys": ["NVDA.US", "NVDAUSDT.PERP"]})).body)

    # 合约前端不读 last，不能白占载荷。
    assert set(data["last"]) == {"NVDA.US"}
    assert calls == []


@pytest.mark.asyncio
async def test_extended_batch_skips_yahoo_for_contracts(cache, monkeypatch):
    items = {
        "NVDAUSDT.PERP": _item("NVDAUSDT.PERP", "NVDAUSDT", "binance_tradifi", "us_perp"),
        "0700.HK": _item("0700.HK", "00700", "global_stock", "hk"),
    }
    calls = _prepare_endpoint(monkeypatch, items, session="closed", quotes={},
                             yahoo=NVIDIA_QUOTE)

    data = json.loads((await main_module.api_extended_batch(
        {"keys": ["NVDAUSDT.PERP", "0700.HK"]})).body)

    # 合约与港股都不做 Yahoo 兜底，避免上百个合约打爆数据源。
    assert calls == []
    assert data["last"] == {}


@pytest.mark.asyncio
async def test_extended_batch_keeps_quality_ok_during_post(cache, monkeypatch):
    items = {"NVDA.US": _item("NVDA.US", "NVDA", "global_stock", "us")}
    quote = {"session": "post", "price": 133.63, "change_pct": -3.73,
             "regular_price": 138.81, "ts": int(time.time() * 1000)}
    _prepare_endpoint(monkeypatch, items, session="post", quotes={"NVDA": quote})

    data = json.loads((await main_module.api_extended_batch({"keys": ["NVDA.US"]})).body)

    assert data["quality"] == "ok"
    assert data["last"] == {}
    assert data["items"]["NVDA.US"]["session"] == "post"
    # 实时结果也要写入缓存，供收盘后兜底。
    assert "NVDA" in extended_last.load()["items"]
