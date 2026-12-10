"""归档发布探测：缓存 + 未发布快速跳过。

为什么要探测：币安日归档不是零点点出。实测 BTCUSDT 1m 的发布时刻
（S3 Last-Modified）是 12-06 09:08、12-07 08:13、12-08 08:27、12-09 18:35 UTC，
滞后 32~42 小时且不固定。猜时间必然错，只能探。
"""
from __future__ import annotations

from datetime import date

import pytest

from app import kline_archive
from app.kline_archive import forget_probe, probe_day, fetch_range


class _Resp:
    def __init__(self, status: int):
        self.status_code = status
        self.content = b""


class _Client:
    def __init__(self, status: int):
        self.status = status
        self.calls = 0

    async def head(self, url, timeout=15):  # noqa: ARG002
        self.calls += 1
        return _Resp(self.status)

    async def get(self, url, timeout=20):  # noqa: ARG002
        self.calls += 1
        return _Resp(self.status)


@pytest.mark.asyncio
async def test_probe_caches_result():
    forget_probe(date(2026, 12, 9))
    client = _Client(404)
    assert await probe_day(client, date(2026, 12, 9), ttl=300) is False
    assert await probe_day(client, date(2026, 12, 9), ttl=300) is False
    assert client.calls == 1, "TTL 内必须命中缓存，不能每个任务都探一次"


@pytest.mark.asyncio
async def test_probe_refresh_bypasses_cache():
    forget_probe(date(2026, 12, 8))
    client = _Client(200)
    assert await probe_day(client, date(2026, 12, 8), ttl=0) is True
    assert await probe_day(client, date(2026, 12, 8), ttl=0) is True
    assert client.calls == 2, "ttl=0 用于看门狗强制重探"


@pytest.mark.asyncio
async def test_fetch_range_skips_unpublished_days_without_downloading():
    """未发布的日子不能去下 zip：探测挡住，返回原因。"""
    forget_probe(date(2026, 12, 9))
    client = _Client(404)
    day = date(2026, 12, 9)
    start = int(__import__("datetime").datetime(2026, 12, 9, tzinfo=__import__("datetime").timezone.utc).timestamp() * 1000)
    with pytest.raises(kline_archive.ArchiveNotPublished):
        await fetch_range(client, "BTCUSDT", "1m", start, start + 86_400_000 - 1)
    assert client.calls == 1, "只应发一次 HEAD，不能下载 zip"
