"""合约归档分片复用 / 404 重试 / 进程内缓存容量。"""
from __future__ import annotations

import csv
import io
import time
import zipfile
from datetime import date, datetime, timezone

import httpx
import pytest

from app.sources import futures_klines as fk
from app.sources.futures_klines import (
    MAX_CACHE_ENTRIES,
    MAX_HISTORY_BARS,
    ContractFeed,
    FuturesKlines,
)


def make_zip(stamp: str) -> bytes:
    out = io.BytesIO()
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow([1000, 10, 11, 9, 10.5, 100, 1999, 0, 1, 0, 0, 0])
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(f"X-15m-{stamp}.csv", buf.getvalue())
    return out.getvalue()


def make_header_only_zip(stamp: str) -> bytes:
    """HTTP 200，但 CSV 只有表头：历史上会被错误记成 loaded。"""
    out = io.BytesIO()
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["open_time", "open", "high", "low", "close", "volume"])
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(f"X-15m-{stamp}.csv", buf.getvalue())
    return out.getvalue()


def make_empty_zip() -> bytes:
    """ZIP 内没有任何成员，namelist()[0] 会抛 IndexError。"""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w"):
        pass
    return out.getvalue()


def _stamp_from_url(url: str) -> str:
    name = url.rsplit("/", 1)[-1].removesuffix(".zip")
    # XUSDT-15m-2026-11-28 或 XUSDT-15m-2026-11
    return name.rsplit("-", 3 if "daily" in url else 2)[-1]


def _url(kline: FuturesKlines, part: tuple[str, str, str], symbol: str = "XUSDT") -> str:
    interval, frequency, stamp = part
    return f"{fk.ARCHIVE}/{frequency}/klines/{symbol}/{interval}/{symbol}-{interval}-{stamp}.zip"


class Response:
    def __init__(self, status: int, content: bytes = b""):
        self.status_code = status
        self.content = content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "bad", request=httpx.Request("GET", "https://example.test"),
                response=httpx.Response(self.status_code),
            )


class FakeClient:
    def __init__(self, fail_first: set[str] | None = None,
                 missing: set[str] | None = None,
                 header_only: set[str] | None = None,
                 empty_zip: set[str] | None = None):
        self.calls: list[str] = []
        self.fail_first = fail_first or set()
        self.failed_once: set[str] = set()
        self.missing = missing or set()
        self.header_only = header_only or set()
        self.empty_zip = empty_zip or set()

    async def get(self, url: str):
        self.calls.append(url)
        if url in self.missing:
            return Response(404)
        if url in self.fail_first and url not in self.failed_once:
            self.failed_once.add(url)
            return Response(500)
        if url in self.empty_zip:
            return Response(200, make_empty_zip())
        if url in self.header_only:
            return Response(200, make_header_only_zip(_stamp_from_url(url)))
        return Response(200, make_zip(_stamp_from_url(url)))


@pytest.mark.asyncio
async def test_loaded_parts_are_not_downloaded_again():
    client = FakeClient()
    klines = FuturesKlines(client)
    cache = klines.cache_for("XUSDT", "15m")
    first = await klines.history("XUSDT", "15m", cache)
    first_calls = len(client.calls)
    second = await klines.history("XUSDT", "15m", cache)
    assert first and second == {}
    assert len(client.calls) == first_calls
    assert len(cache.loaded_parts) == first_calls


@pytest.mark.asyncio
async def test_failed_part_is_retried_on_next_history():
    client = FakeClient()
    klines = FuturesKlines(client)
    cache = klines.cache_for("XUSDT", "15m")
    parts = fk.archive_parts("15m", datetime.now(timezone.utc).date())
    url = _url(klines, parts[0])
    client.fail_first.add(url)
    await klines.history("XUSDT", "15m", cache)
    assert parts[0] not in cache.loaded_parts
    before = len(client.calls)
    await klines.history("XUSDT", "15m", cache)
    assert len(client.calls) == before + 1
    assert parts[0] in cache.loaded_parts


@pytest.mark.asyncio
async def test_404_backs_off_then_recovers_once_file_appears():
    now = [1_700_000_000.0]
    client = FakeClient()
    klines = FuturesKlines(client)
    klines.clock = lambda: now[0]
    cache = klines.cache_for("XUSDT", "15m")
    parts = fk.archive_parts("15m", datetime.now(timezone.utc).date())
    url = _url(klines, parts[0])
    client.missing.add(url)

    first = await klines.history("XUSDT", "15m", cache)
    assert first
    assert parts[0] not in cache.loaded_parts
    assert parts[0] in cache.missing
    calls = len(client.calls)

    # 退避期内不再请求；其他已成功分片也不会重复下载。
    now[0] += 30
    assert await klines.history("XUSDT", "15m", cache) == {}
    assert len(client.calls) == calls

    # 上游随后发布同一路径的文件：到期后只补这一次 404 分片。
    client.missing.discard(url)
    now[0] += 31
    recovered = await klines.history("XUSDT", "15m", cache)
    assert recovered
    assert len(client.calls) == calls + 1
    assert parts[0] in cache.loaded_parts
    assert parts[0] not in cache.missing


@pytest.mark.asyncio
async def test_month_start_retry_uses_actual_part_frequency():
    """UTC 1 日的首个候选是月度文件，测试必须按实际分片生成 URL。"""
    today = date(2026, 12, 1)
    parts = fk.archive_parts("15m", today)
    assert parts[0][1] == "monthly"

    client = FakeClient()
    klines = FuturesKlines(client)
    cache = klines.cache_for("XUSDT", "15m")
    url = _url(klines, parts[0])
    client.fail_first.add(url)
    await klines.history("XUSDT", "15m", cache, today=today)
    assert parts[0] not in cache.loaded_parts
    before = len(client.calls)
    await klines.history("XUSDT", "15m", cache, today=today)
    assert len(client.calls) == before + 1
    assert parts[0] in cache.loaded_parts


@pytest.mark.asyncio
async def test_cache_reused_after_feed_reclaim_and_capacity_eviction():
    client = FakeClient()
    klines = FuturesKlines(client)
    cache = klines.cache_for("XUSDT", "15m")
    await klines.history("XUSDT", "15m", cache)

    # 模拟 feed 闲置回收后再打开：同一 (symbol, interval) 仍复用缓存。
    assert klines.cache_for("XUSDT", "15m") is cache
    calls = len(client.calls)
    assert await klines.history("XUSDT", "15m", cache) == {}
    assert len(client.calls) == calls

    # 满容量时淘汰最久未用的非活跃图，活跃图不受影响。
    klines.max_cache_entries = 2
    other = klines.cache_for("ETHUSDT", "15m")
    klines.cache_for("XUSDT", "15m")  # 最近使用 X
    klines.feeds[("ETHUSDT", "15m")] = object()  # ETH 仍活跃
    klines.cache_for("SOLUSDT", "15m")
    assert ("ETHUSDT", "15m") in klines.cache
    assert ("XUSDT", "15m") not in klines.cache
    assert klines.cache_for("XUSDT", "15m") is not cache
    assert other is not None


def test_history_is_trimmed_to_capacity():
    klines = FuturesKlines(FakeClient())
    cache = klines.cache_for("XUSDT", "15m")
    for i in range(MAX_HISTORY_BARS + 5):
        cache.history[i] = [i]
    klines.trim_history(cache)
    assert len(cache.history) == MAX_HISTORY_BARS
    assert min(cache.history) == 5


def test_month_start_prune_keeps_previous_month_daily_fallback():
    klines = FuturesKlines(FakeClient())
    cache = klines.cache_for("XUSDT", "15m")
    daily_prev = ("15m", "daily", "2026-11-30")
    daily_old = ("15m", "daily", "2026-09-15")
    monthly_prev = ("15m", "monthly", "2026-11")
    cache.loaded_parts.update({daily_prev, daily_old})

    parts = klines.prune_cache(cache, "15m", today=date(2026, 12, 1))
    assert ("15m", "monthly", "2026-11") in parts
    assert daily_prev in cache.loaded_parts  # 月文件未发布，保留上月日文件
    assert daily_old not in cache.loaded_parts

    cache.loaded_parts.add(monthly_prev)
    klines.prune_cache(cache, "15m", today=date(2026, 12, 1))
    assert daily_prev not in cache.loaded_parts


def test_month_daily_parts_covers_whole_previous_month():
    parts = fk._month_daily_parts("15m", "2026-11", date(2026, 12, 1))
    assert parts[0] == ("15m", "daily", "2026-11-01")
    assert parts[-1] == ("15m", "daily", "2026-11-30")
    assert len(parts) == 30
    # 当天日文件 T+1 才发布，不应请求
    assert fk._month_daily_parts("15m", "2026-12", date(2026, 12, 1)) == []


@pytest.mark.asyncio
async def test_missing_monthly_falls_back_to_previous_month_daily():
    """月包未发布时用整月日文件补齐，否则月初所有合约缺一整月历史。"""
    today = date(2026, 12, 1)
    klines = FuturesKlines(FakeClient())
    monthly = ("15m", "monthly", "2026-11")
    klines.client.missing.add(_url(klines, monthly))

    cache = klines.cache_for("XUSDT", "15m")
    rows = await klines.history("XUSDT", "15m", cache, today=today)

    assert rows
    assert monthly not in cache.loaded_parts
    nov_daily = {p for p in cache.loaded_parts if p[1] == "daily" and p[2].startswith("2026-11")}
    assert len(nov_daily) == 30
    assert ("15m", "daily", "2026-11-17") in nov_daily
    # 12 月的日文件尚未收盘，不应出现
    assert not [p for p in cache.loaded_parts if p[2].startswith("2026-12")]


@pytest.mark.asyncio
async def test_published_monthly_skips_daily_expansion():
    today = date(2026, 12, 1)
    klines = FuturesKlines(FakeClient())
    cache = klines.cache_for("XUSDT", "15m")
    await klines.history("XUSDT", "15m", cache, today=today)
    assert ("15m", "monthly", "2026-11") in cache.loaded_parts
    assert not [p for p in cache.loaded_parts if p[1] == "daily"]


@pytest.mark.asyncio
async def test_new_listing_gets_history_from_previous_month_dailies():
    """新上市合约（如 11-17 上线的 ANTUSDT）历史全在上月，必须能取到。"""
    today = date(2026, 12, 1)
    client = FakeClient()
    klines = FuturesKlines(client)
    monthly = ("15m", "monthly", "2026-11")
    client.missing.add(_url(klines, monthly, symbol="ANTUSDT"))

    cache = klines.cache_for("ANTUSDT", "15m")
    rows = await klines.history("ANTUSDT", "15m", cache, today=today)

    assert rows
    loaded_days = sorted(p[2] for p in cache.loaded_parts if p[1] == "daily")
    assert "2026-11-17" in loaded_days and "2026-11-30" in loaded_days


def test_low_interval_archive_covers_default_limit():
    """1m/3m/5m 没有月包，日文件窗口必须覆盖默认 5000 根。"""
    today = date(2026, 12, 2)
    for interval, expected_days in [("1m", 5), ("3m", 11), ("5m", 18)]:
        parts = fk.archive_parts(interval, today)
        assert all(p[1] == "daily" for p in parts)
        assert len(parts) == expected_days
        assert parts[0] == (interval, "daily", "2026-12-01")
        assert parts[-1] == (interval, "daily", (today - fk.DAY * expected_days).isoformat())


@pytest.mark.asyncio
async def test_zero_valid_rows_part_is_retried():
    """HTTP 200 但零有效行的分片不得记入 loaded_parts，退避后只重试缺口。"""
    now = [1_700_000_000.0]
    today = date(2026, 12, 2)
    parts = fk.archive_parts("15m", today)
    gap = parts[0]
    client = FakeClient()
    klines = FuturesKlines(client)
    klines.clock = lambda: now[0]
    client.header_only.add(_url(klines, gap))
    cache = klines.cache_for("XUSDT", "15m")

    first = await klines.history("XUSDT", "15m", cache, today=today)
    assert first  # 其它分片仍有数据
    assert gap not in cache.loaded_parts
    assert gap in cache.missing
    assert cache.missing[gap][0] == 1
    calls_after_first = len(client.calls)

    # 60s 退避期内不再请求；成功分片也不重复下载。
    now[0] += 30
    assert await klines.history("XUSDT", "15m", cache, today=today) == {}
    assert len(client.calls) == calls_after_first

    # 上游换成有数据的 ZIP：到期后只有缺口分片被重新请求。
    client.header_only.clear()
    now[0] += 31
    recovered = await klines.history("XUSDT", "15m", cache, today=today)
    assert recovered
    assert client.calls[-1] == _url(klines, gap)
    assert len(client.calls) == calls_after_first + 1
    assert gap in cache.loaded_parts
    assert gap not in cache.missing

    # 回归验证：重试成功后该分片再次被跳过。
    calls_after_recovery = len(client.calls)
    assert await klines.history("XUSDT", "15m", cache, today=today) == {}
    assert len(client.calls) == calls_after_recovery


@pytest.mark.asyncio
async def test_empty_zip_part_is_error_not_loaded():
    """空 ZIP 的 IndexError 必须归入 error，绝不能记入 loaded_parts。"""
    client = FakeClient()
    klines = FuturesKlines(client)
    parts = fk.archive_parts("15m", date(2026, 12, 2))
    empty = parts[0]
    client.empty_zip.add(_url(klines, empty))
    cache = klines.cache_for("XUSDT", "15m")

    rows = await klines.history("XUSDT", "15m", cache, today=date(2026, 12, 2))
    assert rows
    assert empty not in cache.loaded_parts
    assert empty not in cache.missing  # error 不走 missing 退避，下一轮立即重试
    assert klines.stats["errors"] >= 1
    calls = len(client.calls)
    await klines.history("XUSDT", "15m", cache, today=date(2026, 12, 2))
    assert client.calls[-1] == _url(klines, empty)
    assert len(client.calls) == calls + 1


@pytest.mark.asyncio
async def test_all_active_feeds_exit_leave_cache_within_cap(monkeypatch):
    """MAX_CACHE_ENTRIES+1 个活跃图退出后，闲置缓存不超上限；活跃图历史不丢。"""
    klines = FuturesKlines(FakeClient())
    feeds: list[ContractFeed] = []
    count = MAX_CACHE_ENTRIES + 1

    for i in range(count):
        key = (f"SYM{i}USDT", "15m")
        # cache_for 只在创建键时检查容量；占位符保证新建时全部算“活跃”。
        klines.feeds[key] = object()
        feed = ContractFeed(klines, key[0], key[1])
        klines.feeds[key] = feed
        feeds.append(feed)

    assert len(klines.cache) == count
    survivor = feeds[0]
    survivor.cache.history[123] = [123, 10, 11, 9, 10.5, 100]

    async def empty_history(*_args, **_kwargs):
        return {}

    async def fast_sleep(_seconds):
        return None

    async def noop_stop():
        return None

    monkeypatch.setattr(klines, "history", empty_history)
    monkeypatch.setattr(fk.asyncio, "sleep", fast_sleep)
    for feed in feeds:
        feed.connection.stop = noop_stop  # type: ignore[method-assign]
        feed.last_use = time.monotonic() - 200  # 下一轮立刻因闲置退出

    # 先让除 survivor 外的 feed 全部退出：survivor 仍活跃，历史必须保留。
    for feed in feeds[1:]:
        await feed.maintain()
    assert survivor.cache in klines.cache.values()
    assert survivor.cache.history[123] == [123, 10, 11, 9, 10.5, 100]
    assert len(klines.cache) <= MAX_CACHE_ENTRIES

    # 最后一个活跃图也退出：容量依旧有界。
    await survivor.maintain()
    assert len(klines.cache) <= MAX_CACHE_ENTRIES
    assert klines.feeds == {}
