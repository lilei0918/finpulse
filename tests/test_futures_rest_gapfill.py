"""归档日文件 T+1 未发布时，用币安 REST 按时间范围补齐缺口（全程币安数据源）。"""
from __future__ import annotations

import csv
import io
import time
import zipfile
from datetime import date, datetime, timezone

import pytest

from app.sources import futures_klines as fk
from app.sources.futures_klines import FeedCache, FuturesKlines

DAY_MS = 86_400_000


def _zip(stamp: str, rows: list | None = None) -> bytes:
    out = io.BytesIO()
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for row in rows or []:
        writer.writerow(row)
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(f"X-15m-{stamp}.csv", buf.getvalue())
    return out.getvalue()


class Response:
    def __init__(self, status: int, content: bytes = b"", json_data=None):
        self.status_code = status
        self.content = content
        self._json = json_data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._json


class RestClient:
    """归档走 ZIP；REST 按 symbol+时间范围返回可配置的行。"""

    def __init__(self, rest_rows=None, rest_status=200, missing_stamps=None):
        self.rest_rows = rest_rows if rest_rows is not None else []
        self.rest_status = rest_status
        self.missing_stamps = set(missing_stamps or [])
        self.rest_calls: list[dict] = []

    async def get(self, url, *, params=None, timeout=None):
        if "/fapi/v1/klines" in url:
            self.rest_calls.append(dict(params or {}))
            return Response(self.rest_status, json_data=self.rest_rows)
        # 按完整 stamp 匹配（URL 里是 NVDAUSDT-15m-2026-12-02.zip）
        name = url.rsplit("/", 1)[-1].removesuffix(".zip")
        parts = name.split("-")
        stamp = "-".join(parts[-3:])  # 2026-12-02
        if stamp in self.missing_stamps:
            return Response(404)
        day = date.fromisoformat(stamp)
        ts = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)
        return Response(200, _zip(stamp, [[ts, 10, 11, 9, 10.5, 100, ts + 1, 0, 0, 0, 0, 0]]))


def _rest_row(ts_ms: int, close: float = 10.5) -> list:
    return [ts_ms, "10", "11", "9", str(close), "100", ts_ms + 899_999,
            "1000", "10", "500", "500", "0"]


@pytest.mark.asyncio
async def test_missing_daily_part_is_filled_via_binance_rest(monkeypatch):
    """归档 404 时按时间范围从币安 REST 补回该天 K 线。"""
    today = date(2026, 12, 3)
    parts = fk.archive_parts("15m", today)
    gap = parts[0]  # 2026-12-02
    stamp = gap[2]
    day_start = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
    start_ms = int(day_start.timestamp() * 1000)
    rows = [_rest_row(start_ms + i * 900_000) for i in range(96)]
    client = RestClient(rest_rows=rows, missing_stamps={stamp})
    klines = FuturesKlines(client, rest_fill=True)

    history = await klines.history("NVDAUSDT", "15m", today=today)

    # 12-02 段被 REST 补齐 96 根（其余 daily 分片各有 1 根占位）。
    day_rows = [ts for ts in history if start_ms <= ts < start_ms + DAY_MS]
    assert len(day_rows) == 96
    assert min(day_rows) == start_ms
    assert klines.stats["rest_filled"] == 1
    # 请求带的正是该天的 UTC 起止时间。
    assert client.rest_calls
    call = client.rest_calls[0]
    assert call["startTime"] == start_ms
    assert call["endTime"] == start_ms + DAY_MS - 1
    assert call["symbol"] == "NVDAUSDT"
    assert call["interval"] == "15m"


@pytest.mark.asyncio
async def test_rest_fill_is_bounded_and_skipped_when_disabled():
    """默认不补齐：纯归档语义不变，REST 不被调用。"""
    today = date(2026, 12, 3)
    stamp = fk.archive_parts("15m", today)[0][2]
    client = RestClient(rest_rows=[_rest_row(1_700_000_000_000)], missing_stamps={stamp})
    klines = FuturesKlines(client)  # rest_fill=False

    await klines.history("NVDAUSDT", "15m", today=today)

    assert client.rest_calls == []
    assert klines.stats["rest_filled"] == 0


@pytest.mark.asyncio
async def test_rest_fill_backs_off_on_rate_limit():
    """REST 被币安限频（418/429/451）时不记补齐，退避后下一轮再试。"""
    today = date(2026, 12, 3)
    gap = fk.archive_parts("15m", today)[0]
    stamp = gap[2]
    start_ms = int(datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc).timestamp() * 1000)
    client = RestClient(rest_status=418, missing_stamps={stamp})
    klines = FuturesKlines(client, rest_fill=True)
    cache = FeedCache()

    first = await klines.history("NVDAUSDT", "15m", cache, today=today)

    # 缺失日无任何行（未补齐），其它分片仍各自有数据。
    assert not [ts for ts in first if start_ms <= ts < start_ms + DAY_MS]
    assert klines.stats["rest_filled"] == 0
    assert gap in cache.missing
    assert len(client.rest_calls) == 1

    # 5 分钟退避期内不再请求 REST。
    second = await klines.history("NVDAUSDT", "15m", cache, today=today)
    assert not [ts for ts in second if start_ms <= ts < start_ms + DAY_MS]
    assert len(client.rest_calls) == 1


@pytest.mark.asyncio
async def test_rest_fill_not_repeated_within_interval(monkeypatch):
    """同一分片补齐后 5 分钟内不再重复请求 REST。"""
    today = date(2026, 12, 3)
    stamp = fk.archive_parts("15m", today)[0][2]
    rows = [_rest_row(1_700_000_000_000 + i * 900_000) for i in range(10)]
    client = RestClient(rest_rows=rows, missing_stamps={stamp})
    klines = FuturesKlines(client, rest_fill=True)
    cache = FeedCache()

    await klines.history("NVDAUSDT", "15m", cache, today=today)
    assert len(client.rest_calls) == 1

    # 缺退避已到期，但 REST 补齐有独立 5 分钟窗口，不会重复请求。
    await klines.history("NVDAUSDT", "15m", cache, today=today)
    assert len(client.rest_calls) == 1
