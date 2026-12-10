"""Binance Data Vision 归档取数（S3，不受 REST 权重封禁影响）。

为什么需要：币安 REST 被 418/451 限频时，`binance_ratelimit` 会全局冷却，
缺口修复队列只能一直 `skipped_banned`，K 线永远补不上；而
`data.binance.vision` 是静态归档（S3），与 REST 的权重限制是两套系统。

归档的时间粒度是「UTC 日」（日线文件）与「UTC 月」。日线文件在次日发布，
所以当天的数据在这里必然拿不到——调用方要把这当作"暂无"而不是"没有"。
"""
from __future__ import annotations

import csv
import io
import zipfile
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from .kline_integrity import INTERVAL_MS

VISION_ROOT = "https://data.binance.vision/data"

#: 归档目录里真正存在的周期（币安 futures/um 的 daily 目录）。
VISION_INTERVALS = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h",
                    "8h", "12h", "1d", "3d", "1w", "1M"}

_SCOPE = {"futures": "futures/um", "spot": "spot"}


class ArchiveUnavailable(Exception):
    """归档不存在（未发布 / 该日无数据 / 周期不支持）。"""


class ArchiveNotPublished(ArchiveUnavailable):
    """整段区间的归档都还没发布（例如"今天"的数据）。

    与"这天真的没有数据"区分开：前者应该等发布后再来，用长退避，
    否则会对同一个 404 反复重试，把日志和 S3 请求量都刷爆。
    """


#: 发布探测缓存：(market, day) -> (checked_at, published)。
#: 探测一个 HEAD 只要几十字节，但别让每个任务各探一次：全局限频器用一个键。
_PROBE_TTL_S = 300.0
_PROBE: dict[tuple[str, str], tuple[float, bool]] = {}


async def probe_day(client: Any, day: date, market: str = "futures",
                    symbol: str = "BTCUSDT", interval: str = "1m",
                    ttl: float = _PROBE_TTL_S) -> bool:
    """探测某个 UTC 日的归档是否已发布（HEAD，带 TTL 缓存）。

    币安日归档不是零点点出：实测 UTC 00:14 仍 404。与其猜时间，
    不如探一下——404 就继续等，出现就立刻补，这才是"什么时候能补上"的正解。
    """
    key = (market, day.isoformat())
    now = time.time()
    hit = _PROBE.get(key)
    if hit is not None and ttl > 0 and now - hit[0] < ttl:
        return hit[1]
    url = archive_url(symbol, interval, day, market)
    published = False
    try:
        head = getattr(client, "head", None)
        if head is not None:
            response = await head(url, timeout=15)
            published = getattr(response, "status_code", 0) == 200
        else:
            response = await client.get(url, timeout=20)
            published = getattr(response, "status_code", 0) == 200
    except Exception:  # noqa: BLE001 - 网络问题按未发布处理，等下一轮
        published = False
    _PROBE[key] = (now, published)
    return published


def cached_published(day: date, market: str = "futures") -> Optional[bool]:
    """只读探测缓存；没探过返回 None（调用方不要因此阻塞请求）。"""
    hit = _PROBE.get((market, day.isoformat()))
    return None if hit is None else hit[1]


def forget_probe(day: date, market: str = "futures") -> None:
    _PROBE.pop((market, day.isoformat()), None)


def day_slices(start_ts: int, end_ts: int) -> Iterable[date]:
    """把 [start, end] 覆盖到的 UTC 日期逐个列出。"""
    first = datetime.fromtimestamp(start_ts / 1000, timezone.utc).date()
    last = datetime.fromtimestamp(end_ts / 1000, timezone.utc).date()
    day = first
    while day <= last:
        yield day
        day += timedelta(days=1)


def archive_url(symbol: str, interval: str, day: date, market: str = "futures") -> str:
    scope = _SCOPE.get(market, "futures/um")
    return (f"{VISION_ROOT}/{scope}/daily/klines/{symbol}/{interval}/"
            f"{symbol}-{interval}-{day.isoformat()}.zip")


def parse_archive_csv(text: str) -> list[list]:
    """解析归档 CSV 为币安 12 列行，并把微秒时间戳归一为毫秒。

    归档早期文件用**微秒**，后来的用毫秒；不归一化会让同一根 K 线
    以两个不同 ts 入库（看起来像"重复 K 线 + 缺口"）。
    """
    rows: list[list] = []
    for raw in csv.reader(io.StringIO(text)):
        if not raw or not raw[0] or not raw[0].strip().lstrip("-").isdigit():
            continue  # 表头 / 空行
        try:
            ts = int(raw[0])
        except ValueError:
            continue
        if ts > 10**15:          # 微秒
            ts //= 1000
        elif ts < 10**11:        # 秒
            ts *= 1000
        row = [ts]
        for value in raw[1:12]:
            try:
                row.append(float(value))
            except (TypeError, ValueError):
                row.append(None)
        while len(row) < 12:
            row.append(None)
        rows.append(row)
    return rows


async def fetch_day(client: Any, symbol: str, interval: str, day: date,
                    market: str = "futures", timeout: float = 30.0) -> list[list]:
    """下载并解析某一天的归档。404 抛 ArchiveUnavailable（未发布/无数据）。"""
    url = archive_url(symbol, interval, day, market)
    try:
        response = await client.get(url, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - 网络问题与"未发布"要区分
        raise ArchiveUnavailable(f"下载失败 {url}: {exc}") from exc
    status = getattr(response, "status_code", 0)
    if status == 404:
        raise ArchiveNotPublished(f"归档未发布 {day} {symbol} {interval}")
    if status != 200:
        raise ArchiveUnavailable(f"HTTP {status} {url}")
    try:
        with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
            name = zf.namelist()[0]
            return parse_archive_csv(zf.read(name).decode("utf-8", "replace"))
    except Exception as exc:  # noqa: BLE001
        raise ArchiveUnavailable(f"归档解析失败 {url}: {exc}") from exc


async def fetch_range(client: Any, symbol: str, interval: str,
                      start_ts: int, end_ts: int,
                      market: str = "futures",
                      max_days: int = 90) -> tuple[list[list], list[str]]:
    """按天取回 [start, end] 的归档行；返回 (行, 失败原因)。

    只保留落在区间内的行；某天取不到就记原因继续下一天，不让整天数据
    因为一个 404 全丢。
    """
    if interval not in VISION_INTERVALS:
        return [], [f"归档不支持周期 {interval}"]
    rows: list[list] = []
    problems: list[str] = []
    days = list(day_slices(start_ts, end_ts))
    if len(days) > max_days:
        problems.append(f"区间跨 {len(days)} 天，超过单次上限 {max_days} 天，已截断")
        days = days[:max_days]
    unpublished = 0
    for day in days:
        # 先 HEAD 探测：未发布就跳过，不下载几十 KB 的 zip 再 404。
        if not await probe_day(client, day, market):
            unpublished += 1
            problems.append(f"归档未发布 {day} {symbol} {interval}")
            continue
        try:
            day_rows = await fetch_day(client, symbol, interval, day, market)
        except ArchiveNotPublished:
            unpublished += 1
            problems.append(f"归档未发布 {day} {symbol} {interval}")
            continue
        except ArchiveUnavailable as exc:
            problems.append(str(exc))
            continue
        rows.extend(r for r in day_rows if start_ts <= r[0] <= end_ts)
    if not rows and days and unpublished == len(days):
        raise ArchiveNotPublished(f"{symbol} {interval} 的归档尚未发布（{len(days)} 天）")
    return rows, problems


def supports(interval: str) -> bool:
    return interval in VISION_INTERVALS


def expected_step(interval: str) -> Optional[int]:
    return INTERVAL_MS.get(interval)
