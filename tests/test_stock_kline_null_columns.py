"""股票 / OKX K 线缺列必须写 None，禁止 0 占位（AGENTS §3.2）。

腾讯与 Yahoo 的 K 线接口只提供 OHLCV，不提供币安 12 列里的
closeTime / quote_volume / trades / 主动买入基础币量 / 主动买入计价币量。
这些列以前被硬编码成 0，会让 CVD 用 ``2*taker-total`` 算出 ``-volume``
的假曲线，并把 quality 误报成 ok。

这里用假响应直接跑解析路径（不联网），校验：

1. 12 列布局不变；
2. 不可得列是 None 而不是 0；
3. volume 缺失是 None（无法与真实 0 区分时宁可 None）；
4. 下游 CVD 不会把缺列算成 ``-volume`` 假曲线。
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.indicators.cvd import cvd_result, cvd_series
from app.indicators.types import QUALITY_PARTIAL, Candle
from app.sources import okx_klines
from app.sources.stock_cn import _stock_row as cn_row
from app.sources.stock_cn import fetch_klines as fetch_cn_klines
from app.sources.stock_global import _stock_row as global_row
from app.sources.stock_global import fetch_klines as fetch_global_klines

CN_TZ = ZoneInfo("Asia/Shanghai")
# 币安 12 列中，股票/OKX 源不可得的第 6~11 列（closeTime、成交额、成交笔数、
# 主动买入基础币量、主动买入计价币量、ignore）。
NULL_TAIL = [None, None, None, None, None, None]


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return self._payload


class _CnClient:
    """假腾讯 K 线客户端：返回固定 ``data[symbol][period]`` 节点。"""

    def __init__(self, node: dict):
        self.node = node

    async def get(self, url, params=None, headers=None, timeout=None):
        symbol = (params or {}).get("param", "").split(",")[0]
        return _Response({"data": {symbol: self.node}})


class _YahooClient:
    """假 Yahoo chart 客户端。"""

    def __init__(self, chart: dict):
        self.chart = chart

    async def get(self, url, params=None, headers=None, timeout=None):
        return _Response({"chart": {"result": [self.chart]}})


# ---------------------------------------------------------------- 纯函数


def test_pure_row_helpers_keep_12_columns_and_none_tail():
    expected = [1, 2.0, 3.0, 1.0, 2.5, 10.0]
    assert cn_row(1, 2.0, 3.0, 1.0, 2.5, 10.0) == expected + NULL_TAIL
    assert global_row(1, 2.0, 3.0, 1.0, 2.5, 10.0) == expected + NULL_TAIL
    assert okx_klines._row(1, 2.0, 3.0, 1.0, 2.5, 10.0) == expected + NULL_TAIL


def test_pure_row_helpers_keep_missing_volume_none():
    assert cn_row(1, 2.0, 3.0, 1.0, 2.5, None) == [1, 2.0, 3.0, 1.0, 2.5, None] + NULL_TAIL
    assert okx_klines._row(1, 2.0, 3.0, 1.0, 2.5, None)[5] is None


# ---------------------------------------------------------------- A 股


@pytest.mark.asyncio
async def test_cn_daily_missing_columns_are_none_not_zero():
    client = _CnClient({"day": [["2024-01-02", "10.0", "10.5", "11.0", "9.5", "1000"]]})
    rows = await fetch_cn_klines(client, "600519", "1d", 10)

    assert len(rows) == 1
    row = rows[0]
    expected_ts = int(datetime(2024, 1, 2, tzinfo=CN_TZ).timestamp() * 1000)
    assert len(row) == 12
    assert row[:6] == [expected_ts, 10.0, 11.0, 9.5, 10.5, 1000.0]
    assert row[6:] == NULL_TAIL
    assert 0 not in row[6:]


@pytest.mark.asyncio
async def test_cn_missing_volume_is_none():
    # 腾讯行缺 volume 字段时不能把成交量补成 0。
    client = _CnClient({"day": [["2024-01-02", "10.0", "10.5", "11.0", "9.5"]]})
    rows = await fetch_cn_klines(client, "600519", "1d", 10)

    assert len(rows) == 1
    assert rows[0][5] is None
    assert rows[0][6:] == NULL_TAIL


@pytest.mark.asyncio
async def test_cn_grouped_rows_keep_none_columns_and_sum_known_volume():
    minute_rows = [
        ["202401020930", "10.0", "10.1", "10.2", "9.9", "100"],
        ["202401020931", "10.1", "10.2", "10.3", "10.0", "200"],
    ]
    client = _CnClient({"m1": minute_rows})
    rows = await fetch_cn_klines(client, "600519", "3m", 10)

    assert len(rows) == 1
    assert len(rows[0]) == 12
    assert rows[0][5] == 300.0
    assert rows[0][6:] == NULL_TAIL


@pytest.mark.asyncio
async def test_cn_grouped_volume_missing_stays_none():
    # 任一分根成交量缺失时无法得到聚合总量，保持 None，不能当 0 或部分和。
    minute_rows = [
        ["202401020930", "10.0", "10.1", "10.2", "9.9"],
        ["202401020931", "10.1", "10.2", "10.3", "10.0", "200"],
    ]
    client = _CnClient({"m1": minute_rows})
    rows = await fetch_cn_klines(client, "600519", "3m", 10)

    assert len(rows) == 1
    assert rows[0][5] is None
    assert rows[0][6:] == NULL_TAIL


# ---------------------------------------------------------------- 美股 / 港股


@pytest.mark.asyncio
async def test_global_missing_columns_are_none_not_zero():
    chart = {
        "timestamp": [1_700_000_000],
        "indicators": {"quote": [{
            "open": [10.0], "high": [11.0], "low": [9.5], "close": [10.5],
            "volume": [1234],
        }]},
    }
    item = SimpleNamespace(symbol="AAPL", market="us")
    rows = await fetch_global_klines(_YahooClient(chart), item, "1d", 10)

    assert len(rows) == 1
    row = rows[0]
    assert len(row) == 12
    assert row[:6] == [1_700_000_000_000, 10.0, 11.0, 9.5, 10.5, 1234.0]
    assert row[6:] == NULL_TAIL
    assert 0 not in row[6:]


@pytest.mark.asyncio
async def test_global_missing_volume_array_is_none_not_zero():
    # 以前缺 volume 数组会兜底成 [0] * n，等于伪造成交量 0。
    chart = {
        "timestamp": [1_700_000_000],
        "indicators": {"quote": [{
            "open": [10.0], "high": [11.0], "low": [9.5], "close": [10.5],
        }]},
    }
    item = SimpleNamespace(symbol="AAPL", market="us")
    rows = await fetch_global_klines(_YahooClient(chart), item, "1d", 10)

    assert len(rows) == 1
    assert rows[0][5] is None
    assert rows[0][6:] == NULL_TAIL


# ---------------------------------------------------------------- OKX


def test_okx_parse_rows_missing_columns_are_none_not_zero():
    row = okx_klines._parse_rows(
        [["1800000000000", "1", "2", "0.5", "1.5", "99", "7", "10", "1"]],
        "1m", True,
    )[0]

    assert len(row) == 12
    assert row[:6] == [1800000000000, 1.0, 2.0, 0.5, 1.5, 7.0]
    assert row[6:] == NULL_TAIL


def test_okx_missing_volume_is_none():
    # 合约取 volCcy（item[6]），缺失时不能退化成 0 或其他口径。
    row = okx_klines._parse_rows(
        [["1800000000000", "1", "2", "0.5", "1.5", "99", "", "10", "1"]],
        "1m", True,
    )[0]

    assert row[5] is None
    assert row[6:] == NULL_TAIL


def test_okx_grouped_volume_missing_stays_none():
    base = 2 * 8 * 3_600_000
    rows = [
        [base, 1.0, 2.0, 0.5, 1.5, None] + NULL_TAIL,
        [base + 3_600_000, 1.0, 3.0, 0.4, 2.0, 5.0] + NULL_TAIL,
    ]
    grouped = okx_klines._group(rows, 8 * 3_600_000)

    assert len(grouped) == 1
    assert grouped[0][5] is None
    assert grouped[0][6:] == NULL_TAIL


def test_okx_grouped_volume_sums_known_values():
    base = 2 * 8 * 3_600_000
    rows = [
        [base, 1.0, 2.0, 0.5, 1.5, 10.0] + NULL_TAIL,
        [base + 3_600_000, 1.0, 3.0, 0.4, 2.0, 5.0] + NULL_TAIL,
    ]
    grouped = okx_klines._group(rows, 8 * 3_600_000)

    assert len(grouped) == 1
    assert grouped[0][5] == 15.0


# ---------------------------------------------------------------- 下游 CVD


def test_cvd_does_not_fabricate_negative_volume_curve_from_missing_taker_buy():
    rows = [
        [1_700_000_000_000, 10.0, 11.0, 9.5, 10.5, 1000.0] + NULL_TAIL,
        [1_700_003_600_000, 10.5, 12.0, 10.0, 11.5, 800.0] + NULL_TAIL,
    ]
    candles = [Candle.from_binance_row(row) for row in rows]

    # taker buy 缺失 → CVD 必须是 None，而不是 2*0 - volume = -volume 的假曲线。
    assert cvd_series(candles, "base") == [None, None]
    result = cvd_result(candles, "base")
    assert result.values == [None, None]
    assert result.quality == QUALITY_PARTIAL
