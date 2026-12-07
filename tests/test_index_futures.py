"""新浪外盘股指期货：解析口径、字段缺失跳过、请求异常降级。不联网。"""

from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app import main as main_module
from app.sources import sina_index_futures as sina

SAMPLE = (
    'var hq_str_hf_YM="50869.070,,50864.000,50867.000,50902.000,50746.000,'
    '08:14:12,50809.000,50863.000,0,1,2,2026-12-07,道琼斯指数期货,0";\n'
    'var hq_str_hf_NQ="27073.275,,27065.500,27067.250,27120.000,26858.500,'
    '08:14:12,26937.750,26923.750,0,1,1,2026-12-07,纳斯达克指数期货,0";\n'
    'var hq_str_hf_ES="7326.105,,7325.250,7325.500,7331.000,7288.250,'
    '08:14:12,7305.000,7300.000,0,1,5,2026-12-07,标普500指数期货,0";\n'
).encode("gbk")


class _FakeResponse:
    def __init__(self, content: bytes):
        self.content = content

    def raise_for_status(self) -> None:
        return None


class _FakeClient:
    def __init__(self, content: bytes = SAMPLE):
        self.content = content
        self.urls: list[str] = []

    async def get(self, url, **_kwargs):
        self.urls.append(url)
        return _FakeResponse(self.content)


class _BoomClient:
    async def get(self, url, **_kwargs):
        raise RuntimeError("sina down")


@pytest.fixture(autouse=True)
def _reset_cache(monkeypatch):
    monkeypatch.setattr(sina, "_CACHE", (0.0, {}))


@pytest.mark.asyncio
async def test_parse_three_contracts_with_settlement_pct():
    client = _FakeClient()
    data = await sina.fetch_index_futures(client)

    assert set(data) == {"YM", "NQ", "ES"}
    assert client.urls == [sina.SINA_HF + "hf_YM,hf_NQ,hf_ES"]

    assert data["YM"]["label"] == "道指期货"
    assert data["YM"]["name"] == "道琼斯指数期货"
    assert data["YM"]["prev_close"] == pytest.approx(50809.0)
    assert data["YM"]["change_pct"] == pytest.approx(0.118, abs=1e-3)
    assert data["NQ"]["change_pct"] == pytest.approx(0.503, abs=1e-3)
    assert data["ES"]["change_pct"] == pytest.approx(0.289, abs=1e-3)

    expected_ts = int(
        datetime(2026, 12, 7, 8, 14, 12, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp() * 1000
    )
    assert data["YM"]["ts"] == expected_ts
    assert data["YM"]["quote_date"] == "2026-12-07"
    assert data["YM"]["quote_time"] == "08:14:12"
    # 合理毫秒时间戳（2020 之后、2100 之前）
    assert 1_577_836_800_000 < data["ES"]["ts"] < 4_102_444_800_000


@pytest.mark.asyncio
async def test_missing_settlement_skips_only_that_row():
    lines = SAMPLE.decode("gbk").splitlines()
    lines[0] = lines[0].replace("08:14:12,50809.000,", "08:14:12,,", 1)
    client = _FakeClient("\n".join(lines).encode("gbk"))

    data = await sina.fetch_index_futures(client)

    assert "YM" not in data
    assert set(data) == {"NQ", "ES"}
    assert data["ES"]["change_pct"] == pytest.approx(0.289, abs=1e-3)


@pytest.mark.asyncio
async def test_request_failure_returns_empty_dict():
    data = await sina.fetch_index_futures(_BoomClient())
    assert data == {}


@pytest.mark.asyncio
async def test_cache_hit_skips_second_request():
    client = _FakeClient()
    await sina.fetch_index_futures(client)
    await sina.fetch_index_futures(client)
    assert len(client.urls) == 1


@pytest.mark.asyncio
async def test_api_endpoint_returns_three_items_in_order(monkeypatch):
    async def fake_fetch(_client):
        return sina.parse_index_futures(SAMPLE.decode("gbk"))

    monkeypatch.setattr(main_module, "fetch_index_futures", fake_fetch)
    monkeypatch.setattr(main_module.app.state, "http", object(), raising=False)

    response = await main_module.api_index_futures()
    body = json.loads(response.body)

    assert body["quality"] == "ok"
    assert body["source"] == "sina-hf"
    assert [item["id"] for item in body["items"]] == ["YM", "NQ", "ES"]
    assert body["server_ts"] > 0
