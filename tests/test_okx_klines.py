"""OKX 公共 K 线备用源。"""
from __future__ import annotations

import pytest

from app.sources import okx_klines


class Response:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return {"code": "0", "data": self._data, "msg": ""}


class FakeClient:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    async def get(self, url, params=None, timeout=None):
        params = params or {}
        self.calls.append((url, dict(params)))
        base = 1_800_000_000_000
        step = 60_000
        if url.endswith("/market/candles"):
            count = int(params["limit"])
            data = [[str(base - i * step), "1", "2", "0.5", "1.5", "10", "10", "15", "1"]
                    for i in range(count)]
            return Response(data)
        after = int(params["after"])
        count = int(params["limit"])
        data = [[str(after - (i + 1) * step), "1", "2", "0.5", "1.5", "10", "10", "15", "1"]
                for i in range(count)]
        return Response(data)


def test_inst_id_uses_swap_and_spot():
    assert okx_klines.inst_id("BTCUSDT", True) == "BTC-USDT-SWAP"
    assert okx_klines.inst_id("BTCUSDT", False) == "BTC-USDT"


@pytest.mark.asyncio
async def test_fetch_paginates_and_returns_ascending():
    client = FakeClient()
    rows = await okx_klines.fetch(client, "BTCUSDT", "1m", 350)
    assert len(rows) == 350
    assert [r[0] for r in rows] == sorted(r[0] for r in rows)
    assert any(call[0].endswith("history-candles") for call in client.calls)


@pytest.mark.asyncio
async def test_fetch_caps_okx_history():
    client = FakeClient()
    rows = await okx_klines.fetch(client, "BTCUSDT", "1m", 20_000)
    assert 0 < len(rows) <= okx_klines.MAX_BARS


@pytest.mark.asyncio
async def test_fetch_aggregates_unsupported_8h_from_4h():
    client = FakeClient()
    rows = await okx_klines.fetch(client, "BTCUSDT", "8h", 10)
    # 4H 数据聚合成 8H 后数量减半。
    assert 0 < len(rows) <= 5
    assert rows[-1][0] % (8 * 3_600_000) == 0


def test_parse_rows_uses_swap_base_volume():
    row = okx_klines._parse_rows(
        [["1800000000000", "1", "2", "0.5", "1.5", "99", "7", "10", "1"]],
        "1m", True,
    )[0]
    assert row[:6] == [1800000000000, 1.0, 2.0, 0.5, 1.5, 7.0]


@pytest.mark.asyncio
async def test_daily_and_above_are_refused_due_to_utc8_boundary():
    """OKX 日线按 UTC+8 分桶（实测 16:00 UTC 起），与项目 UTC 口径冲突。

    日线无法无损拆分成 UTC 日线，所以必须在源头拒绝，而不是悄悄混进 UTC 序列。
    """
    from app.sources import okx_klines

    calls = []

    class Client:
        async def get(self, url, params=None, timeout=None):
            calls.append(params)

            class R:
                status_code = 200

                @staticmethod
                def json():
                    return {"code": "0", "data": []}

            return R()

    for interval in ("1d", "3d", "1w", "1M", "1y"):
        assert await okx_klines.fetch(Client(), "BTCUSDT", interval, 10) == []
    assert calls == [], "日线及以上不应发出任何请求"
