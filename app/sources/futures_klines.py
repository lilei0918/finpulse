"""Read the public USD-M archive and continue with the same contract's kline stream."""
import asyncio
import csv
import io
import logging
import time
import zipfile
from datetime import date, datetime, timedelta, timezone

import httpx

from .binance_futures import WS_MARKET
from .binance_ws import BinanceWSConnection, ConnState

log = logging.getLogger(__name__)
ARCHIVE = "https://data.binance.vision/data/futures/um"
DAY = timedelta(days=1)


def period_start(timestamp: int, interval: str) -> int:
    day = datetime.fromtimestamp(timestamp / 1000, timezone.utc)
    if interval == "1w":
        day -= timedelta(days=day.weekday())
    elif interval == "1M":
        day = day.replace(day=1)
    elif interval == "1y":
        day = day.replace(month=1, day=1)
    elif interval == "3d":
        return timestamp // 259200000 * 259200000
    return int(day.timestamp() * 1000)


def group_days(rows: list, interval: str) -> list:
    grouped = []
    for row in rows:
        start = period_start(row[0], interval)
        if not grouped or start != grouped[-1][0]:
            grouped.append([start, *row[1:]])
        else:
            bar = grouped[-1]
            bar[2] = max(bar[2], row[2])
            bar[3] = min(bar[3], row[3])
            bar[4] = row[4]
            bar[5] += row[5]
    return grouped


def archive_parts(interval: str, today: date):
    # 1m/3m/5m 用最近 3 个日文件即可覆盖默认 5000 根。
    if interval in {"1m", "3m", "5m"}:
        return [(interval, "daily", (today - DAY * i).isoformat()) for i in range(1, 4)]
    month = today.replace(day=1)
    if interval in {"1d", "3d", "1w", "1M", "1y"}:
        source_interval = "1d"
        months = 60 if interval == "1y" else 36
    else:
        source_interval = interval
        months = 6 if interval == "15m" else 24
    # 当前月用日文件补齐（月文件通常要等月末才生成）。
    # 注意：日内周期必须用 interval 自己的日文件，不能硬编码 1d。
    parts = [(source_interval, "daily", (today - DAY * i).isoformat()) for i in range(1, today.day)]
    for _ in range(months):
        month = (month - DAY).replace(day=1)
        parts.append((source_interval, "monthly", month.strftime("%Y-%m")))
    return parts


class FuturesKlines:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self.feeds = {}
        self.downloads = asyncio.Semaphore(6)

    async def _read(self, symbol, interval, frequency, stamp):
        url = f"{ARCHIVE}/{frequency}/klines/{symbol}/{interval}/{symbol}-{interval}-{stamp}.zip"
        try:
            async with self.downloads:
                response = await self.client.get(url)
            if response.status_code == 404:
                return []
            response.raise_for_status()
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                with archive.open(archive.namelist()[0]) as f:
                    return [[int(r[0]), *map(float, r[1:6])] for r in csv.reader(io.TextIOWrapper(f))
                            if len(r) >= 6 and r[0].isdigit()]
        except (httpx.HTTPError, OSError, ValueError, zipfile.BadZipFile) as exc:
            log.debug("K线归档读取失败 %s: %s", url, exc)
            return []

    async def history(self, symbol, interval):
        parts = archive_parts(interval, datetime.now(timezone.utc).date())
        files = await asyncio.gather(*(self._read(symbol, *part) for part in parts))
        return {r[0]: r for rows in files for r in rows}

    async def bars(self, symbol, interval, limit):
        key = (symbol, interval)
        feed = self.feeds.get(key)
        if feed is None:
            feed = self.feeds[key] = ContractFeed(self, symbol, interval)
            await feed.connection.start()
            feed.task = asyncio.create_task(feed.maintain())
        feed.last_use = time.monotonic()
        await feed.ready.wait()
        return feed.bars(limit), bool(feed.live) and feed.connection.state.connected

    async def close(self):
        tasks = [f.task for f in self.feeds.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class ContractFeed:
    def __init__(self, owner, symbol, interval):
        self.owner = owner
        self.symbol = symbol
        self.interval = interval
        self.history = {}
        self.live = {}
        self.last_use = time.monotonic()
        self.ready = asyncio.Event()
        stream_interval = "1M" if interval == "1y" else interval
        url = f"{WS_MARKET}?streams={symbol.lower()}@kline_{stream_interval}"
        self.connection = BinanceWSConnection("chart", url, [], self.on_kline, ConnState())

    async def on_kline(self, event):
        k = event.get("k", {})
        if event.get("s") == self.symbol and k.get("t") is not None:
            t = int(k["t"])
            self.live[t] = [t, *(float(k[key]) for key in ("o", "h", "l", "c", "v"))]
            if len(self.live) > 5000:
                del self.live[min(self.live)]

    async def maintain(self):
        try:
            while True:
                history = await self.owner.history(self.symbol, self.interval)
                self.history.update(history)
                self.ready.set()
                for _ in range(30 if history else 1):
                    await asyncio.sleep(60)
                    if time.monotonic() - self.last_use > 120:
                        return
        finally:
            self.ready.set()
            self.owner.feeds.pop((self.symbol, self.interval), None)
            await self.connection.stop()

    def bars(self, limit):
        history = sorted(self.history.values())
        if self.interval == "1y" and self.live:
            # The live monthly candle already includes the archived days of that month.
            history = [r for r in history if period_start(r[0], "1M") not in self.live]
            history = group_days(sorted(history + list(self.live.values())), "1y")
            return history[-limit:]
        if self.interval in {"1w", "3d", "1M", "1y"}:
            history = group_days(history, self.interval)
        combined = {r[0]: r for r in history}
        combined.update(self.live)
        return sorted(combined.values())[-limit:]
