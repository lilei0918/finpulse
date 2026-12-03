"""Read the public USD-M archive and continue with the same contract's kline stream."""
import asyncio
import csv
import io
import logging
import time
import zipfile
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone

import httpx

from .binance_futures import WS_MARKET
from .binance_ws import BinanceWSConnection, ConnState

log = logging.getLogger(__name__)
ARCHIVE = "https://data.binance.vision/data/futures/um"
# 币安 REST（同域合约接口）：归档日文件 T+1 延迟发布时按时间范围补齐缺口。
# 全程币安数据源，不引入其他交易所。
FAPI = "https://fapi.binance.com"
DAY = timedelta(days=1)
INTERVAL_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000,
    "30m": 1_800_000, "1h": 3_600_000, "2h": 7_200_000, "4h": 14_400_000,
    "6h": 21_600_000, "8h": 28_800_000, "12h": 43_200_000,
    "1d": 86_400_000, "3d": 259_200_000, "1w": 604_800_000,
}
# 进程内归档缓存：闲置 feed 退出后仍可复用，但总条目和单图历史都有上限。
MAX_CACHE_ENTRIES = 64
MAX_HISTORY_BARS = 20_000
MISSING_RETRY_S = (60, 120, 300, 600)
# 归档 404 后先用 REST 补齐的等待时间：归档常在 UTC 凌晨才发布，
# 首次命中 404 立即补，避免每天 00:00-04:00 整段缺口；后续按退避巡检。
REST_FILL_INTERVAL_S = 300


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
    # 1m/3m/5m 没有月包，只能用日文件；至少覆盖默认 5000 根。
    # 1m≈5 天、3m≈11 天、5m≈18 天，给实时流留足历史底座。
    if interval in {"1m", "3m", "5m"}:
        days = {"1m": 5, "3m": 11, "5m": 18}[interval]
        return [(interval, "daily", (today - DAY * i).isoformat()) for i in range(1, days + 1)]
    month = today.replace(day=1)
    if interval in {"1d", "3d", "1w", "1M", "1y"}:
        source_interval = "1d"
        months = 60 if interval == "1y" else 36
    else:
        source_interval = interval
        months = 6 if interval == "15m" else 24
    # 当前月用日文件补齐（月文件通常要等月末才生成）。
    # 注意：日内周期必须用 interval 自己的日文件，不能硬编码 1d。
    # 月初 today.day == 1 时这里为空，上个月由 monthly 覆盖；若该月包尚未发布，
    # history() 会退化成整月日文件（见 _month_daily_parts）。
    parts = [(source_interval, "daily", (today - DAY * i).isoformat()) for i in range(1, today.day)]
    for _ in range(months):
        month = (month - DAY).replace(day=1)
        parts.append((source_interval, "monthly", month.strftime("%Y-%m")))
    return parts


def _month_daily_parts(interval: str, stamp: str, today: date) -> list[tuple[str, str, str]]:
    """把 "YYYY-MM" 展开成该月已收盘的日文件分片。

    月包通常要到次月几天后才发布，月初直接查月包会 404；此时用日文件兜底，
    否则每月头几天所有合约的历史都会整段缺失（新上市合约甚至只剩实时那一根）。
    """
    try:
        year, month = (int(x) for x in stamp.split("-"))
        day = date(year, month, 1)
    except (TypeError, ValueError):
        return []
    out = []
    while day.month == month and day < today:
        out.append((interval, "daily", day.isoformat()))
        day += DAY
    return out



class FeedCache:
    """单个 (symbol, interval) 的归档缓存，可在 feed 闲置退出后复用。"""

    def __init__(self) -> None:
        self.loaded_parts: set[tuple[str, str, str]] = set()
        # 404 只代表“此刻还没发布”，保留有限重试，而不是永久跳过。
        self.missing: dict[tuple[str, str, str], tuple[int, float]] = {}
        # 归档未发布期间，已用币安 REST 按时间范围补齐的分片 -> 下次补齐时间。
        # 与 missing 分开：归档一旦发布仍会按 missing 的退避重新拉 ZIP，
        # 但补齐数据不会在每次巡检时重复请求 REST。
        self.rest_filled: dict[tuple[str, str, str], float] = {}
        self.history: dict[int, list] = {}
        self.last_used = time.monotonic()

    def retry_allowed(self, part: tuple[str, str, str], now: float) -> bool:
        entry = self.missing.get(part)
        return entry is None or entry[1] <= now

    def note_missing(self, part: tuple[str, str, str], now: float) -> None:
        attempts = self.missing.get(part, (0, 0.0))[0] + 1
        delay = MISSING_RETRY_S[min(attempts - 1, len(MISSING_RETRY_S) - 1)]
        self.missing[part] = (attempts, now + delay)

    def note_loaded(self, part: tuple[str, str, str]) -> None:
        self.loaded_parts.add(part)
        self.missing.pop(part, None)

    def prune(self, parts: list[tuple[str, str, str]]) -> None:
        """只保留当前窗口内的分片状态，避免日/月滚动后无限增长。"""
        keep = set(parts)
        self.loaded_parts.intersection_update(keep)
        for part in list(self.missing):
            if part not in keep:
                del self.missing[part]
        for part in list(self.rest_filled):
            if part not in keep:
                del self.rest_filled[part]


class FuturesKlines:
    def __init__(self, client: httpx.AsyncClient, fapi_base: str = FAPI,
                 rest_fill: bool = False):
        self.client = client
        self.fapi_base = fapi_base.rstrip("/")
        # 归档 404 时是否用币安 REST 补齐：默认关闭，避免改动纯归档语义；
        # 线上由 main.py 显式开启（全程币安数据源）。
        self.rest_fill = rest_fill
        self.feeds = {}
        # 进程内复用：feed 因空闲回收后再次打开同一图不必重下全部分片。
        self.cache: OrderedDict[tuple[str, str], FeedCache] = OrderedDict()
        self.max_cache_entries = MAX_CACHE_ENTRIES
        self.clock = time.monotonic
        self.downloads = asyncio.Semaphore(6)
        # 轻量诊断累计值：便于 T3/T7 区分下载等待、ZIP/CSV 解析和请求数。
        self.stats = {"requests": 0, "download_s": 0.0, "parse_s": 0.0,
                      "missing": 0, "errors": 0, "rest_filled": 0}

    def cache_for(self, symbol, interval) -> FeedCache:
        key = (symbol, interval)
        cache = self.cache.get(key)
        if cache is not None:
            cache.last_used = self.clock()
            self.cache.move_to_end(key)
            return cache
        self._evict_inactive()
        cache = FeedCache()
        self.cache[key] = cache
        return cache

    def _evict_inactive(self) -> None:
        """容量满时淘汰最久未用的非活跃图；活跃图永远保留。"""
        if len(self.cache) < self.max_cache_entries:
            return
        active = set(self.feeds)
        for key in list(self.cache):
            if len(self.cache) < self.max_cache_entries:
                break
            if key not in active:
                self.cache.pop(key, None)

    @staticmethod
    def trim_history(cache: FeedCache) -> None:
        extra = len(cache.history) - MAX_HISTORY_BARS
        if extra <= 0:
            return
        for key in sorted(cache.history)[:extra]:
            del cache.history[key]

    @staticmethod
    def prune_cache(cache: FeedCache, interval: str,
                    today: date | None = None) -> list[tuple[str, str, str]]:
        """返回当前分片窗口，并淘汰窗口外的状态。

        月初的月度 ZIP 可能尚未发布；此时保留上个月已加载的日文件，
        避免刚跨月就丢掉整月历史。等月度分片成功后再正常淘汰。
        """
        today = today or datetime.now(timezone.utc).date()
        parts = archive_parts(interval, today)
        keep = set(parts)
        prev = today.replace(day=1) - DAY
        prev_stamp = prev.strftime("%Y-%m")
        for part in cache.loaded_parts:
            source, frequency, stamp = part
            if frequency != "daily":
                continue
            try:
                day = date.fromisoformat(stamp)
            except ValueError:
                continue
            if (day.year, day.month) != (prev.year, prev.month):
                continue
            if (source, "monthly", prev_stamp) not in cache.loaded_parts:
                keep.add(part)
        cache.prune(list(keep))
        return parts

    @staticmethod
    def _parse(content: bytes) -> list:
        """解析归档 CSV。

        币安归档为 12 列：
        0 开盘时间、1-4 OHLC、5 成交量、6 收盘时间、7 成交额、
        8 成交笔数、9 主动买入基础币量、10 主动买入计价币量、11 忽略。

        早期实现截断到 6 列，导致归档路径拿不到主动买卖量，
        CVD 只能用 0 填充——这是错误数据。这里保留全部列，
        缺失列补 None（不是 0），由上层区分「真实 0」与「缺失」。
        """
        rows: list = []
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            with archive.open(archive.namelist()[0]) as f:
                for r in csv.reader(io.TextIOWrapper(f)):
                    if len(r) < 6 or not r[0].isdigit():
                        continue
                    row: list = [int(r[0])]
                    for value in r[1:12]:
                        try:
                            row.append(float(value))
                        except (TypeError, ValueError):
                            row.append(None)
                    while len(row) < 12:
                        row.append(None)
                    rows.append(row)
        return rows

    async def _read(self, symbol, interval, frequency, stamp):
        """返回 (rows, status)。status: ok / missing(404) / error(可重试)。"""
        url = f"{ARCHIVE}/{frequency}/klines/{symbol}/{interval}/{symbol}-{interval}-{stamp}.zip"
        t0 = time.perf_counter()
        self.stats["requests"] += 1
        try:
            async with self.downloads:
                response = await self.client.get(url)
            self.stats["download_s"] += time.perf_counter() - t0
            if response.status_code == 404:
                self.stats["missing"] += 1
                return [], "missing"
            response.raise_for_status()
            content = response.content
        except (httpx.HTTPError, OSError, ValueError) as exc:
            self.stats["download_s"] += time.perf_counter() - t0
            self.stats["errors"] += 1
            log.debug("K线归档下载失败 %s: %s", url, exc)
            return [], "error"
        t0 = time.perf_counter()
        try:
            # ZIP/CSV 解析放到线程池，避免 136 个分片同时解析时阻塞事件循环。
            rows = await asyncio.to_thread(self._parse, content)
            self.stats["parse_s"] += time.perf_counter() - t0
            return rows, "ok"
        except (OSError, ValueError, IndexError, zipfile.BadZipFile) as exc:
            # 空 ZIP 的 namelist()[0] 会抛 IndexError；必须归入 error，
            # 绝不能把这种分片记成已加载（否则该分片会被永久跳过）。
            self.stats["parse_s"] += time.perf_counter() - t0
            self.stats["errors"] += 1
            log.debug("K线归档解析失败 %s: %s", url, exc)
            return [], "error"

    async def _load(self, symbol, parts: list, cache: FeedCache, now: float):
        """下载尚未加载的分片，返回 (rows, 404 的分片)。"""
        pending = [
            part for part in parts
            if part not in cache.loaded_parts and cache.retry_allowed(part, now)
        ]
        if not pending:
            return [], []
        files = await asyncio.gather(*(self._read(symbol, *part) for part in pending))
        rows: list = []
        missing: list = []
        for part, (part_rows, status) in zip(pending, files):
            if status == "ok" and part_rows:
                cache.note_loaded(part)
                rows.extend(part_rows)
            elif status == "ok":
                # HTTP 200 但 CSV 只有表头（零有效行）：不是成功加载，
                # 与 404 一样按 60/120/300/600s 退避重试，避免分片永久跳过。
                cache.note_missing(part, now)
                missing.append(part)
            elif status == "missing":
                # 404 可能是上游尚未发布；按有限退避重试，成功分片仍零重复下载。
                cache.note_missing(part, now)
                missing.append(part)
        return rows, missing

    async def _fill_via_rest(self, symbol, interval, part, cache: FeedCache,
                             now: float) -> list:
        """归档日文件未发布（404）时，用币安 REST 按时间范围补齐该天。

        全程币安数据源：归档与 REST 都是 Binance USDⓈ-M 的同一批 K 线，
        只是取数通道不同。归档 T+1 发布，UTC 00:00-04:00 常常还没生成昨天
        的日文件；此时 REST 已有完整数据，用它补齐可消除整段缺口。

        返回与归档 CSV 一致的 12 列行；被限频/无数据时返回空列表并保留
        退避状态，下一轮巡检再试（归档真正发布后会自动切回 ZIP）。
        """
        source, frequency, stamp = part
        if frequency != "daily":
            return []
        # 同一分片 5 分钟内不重复请求 REST，避免归档迟迟不发布时反复调用。
        next_at = cache.rest_filled.get(part, 0.0)
        if next_at > now:
            return []
        try:
            day = date.fromisoformat(stamp)
        except ValueError:
            return []
        start_ms = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp() * 1000)
        end_ms = start_ms + 86_400_000 - 1
        step = INTERVAL_MS.get(interval, 60_000)
        params = {
            "symbol": symbol, "interval": interval,
            "startTime": start_ms, "endTime": end_ms,
            "limit": min(1500, 86_400_000 // step + 1),
        }
        self.stats["requests"] += 1
        try:
            response = await self.client.get(
                f"{self.fapi_base}/fapi/v1/klines", params=params, timeout=10)
            # 限频/封禁：保留缺失状态，等待原有退避机制重试，不记已补齐。
            if response.status_code in (418, 429, 451):
                log.debug("REST 补齐受限 %s %s: HTTP %s", symbol, stamp, response.status_code)
                cache.rest_filled[part] = now + REST_FILL_INTERVAL_S
                return []
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, OSError, ValueError) as exc:
            log.debug("REST 补齐失败 %s %s: %s", symbol, stamp, exc)
            cache.rest_filled[part] = now + REST_FILL_INTERVAL_S
            return []
        rows: list = []
        for item in data if isinstance(data, list) else []:
            if not isinstance(item, list) or len(item) < 6:
                continue
            try:
                row = [int(item[0])]
                for value in item[1:12]:
                    try:
                        row.append(float(value))
                    except (TypeError, ValueError):
                        row.append(None)
                while len(row) < 12:
                    row.append(None)
                rows.append(row)
            except (TypeError, ValueError):
                continue
        if rows:
            cache.rest_filled[part] = now + REST_FILL_INTERVAL_S
            self.stats["rest_filled"] += 1
            log.info("归档未发布，币安 REST 补齐 %s %s %s：%d 根",
                     symbol, interval, stamp, len(rows))
        else:
            cache.rest_filled[part] = now + REST_FILL_INTERVAL_S
        return rows

    async def history(self, symbol, interval, cache: FeedCache | None = None,
                      *, today: date | None = None):
        cache = cache if cache is not None else FeedCache()
        today = today or datetime.now(timezone.utc).date()
        now = self.clock()
        parts = archive_parts(interval, today)
        rows, missing = await self._load(symbol, parts, cache, now)

        # 月包通常次月几天后才发布；404 时改用该月日文件补齐。
        # 否则每月头几天所有合约都会缺一整月历史，新上市合约只剩实时那一根。
        # 只补最近一个缺口：更早的月包缺失通常代表"上市前没有数据"，
        # 逐月展开会为一个新合约白白产生上百个 404。
        target = next((p for p in parts if p[1] == "monthly" and p in missing), None)
        if target is not None:
            expand = [
                day_part for day_part in _month_daily_parts(target[0], target[2], today)
                if day_part not in cache.loaded_parts and cache.retry_allowed(day_part, now)
            ]
            if expand:
                more, _ = await self._load(symbol, expand, cache, now)
                rows.extend(more)

        # 归档日文件 404（T+1 尚未发布）时用币安 REST 按时间范围补齐。
        # 只补 daily 分片：月包缺失已由上面的日文件展开处理。
        daily_gaps = [p for p in missing if p[1] == "daily"] if self.rest_fill else []
        if daily_gaps:
            filled = await asyncio.gather(
                *(self._fill_via_rest(symbol, interval, p, cache, now) for p in daily_gaps))
            for part_rows in filled:
                rows.extend(part_rows)
        return {r[0]: r for r in rows}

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
        self.cache = owner.cache_for(symbol, interval) if owner is not None else FeedCache()
        # 历史/已加载分片来自进程内缓存，feed 退出后仍可复用。
        self.history = self.cache.history
        self.loaded_parts = self.cache.loaded_parts
        self.live = {}
        self.last_use = time.monotonic()
        self.ready = asyncio.Event()
        stream_interval = "1M" if interval == "1y" else interval
        # /market/stream 用 SUBSCRIBE 消息订阅；把流放到 streams 里，
        # 避免在 URL 里拼 ?streams=（该格式不是币安文档里的组合流写法）。
        self.connection = BinanceWSConnection(
            "chart", WS_MARKET,
            [f"{symbol.lower()}@kline_{stream_interval}"],
            self.on_kline, ConnState(),
        )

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
                self.cache.last_used = self.owner.clock()
                history = await self.owner.history(
                    self.symbol, self.interval, self.cache,
                )
                if history:
                    self.cache.history.update(history)
                self.owner.trim_history(self.cache)
                # 日/月滚动后丢弃窗口外状态，容量始终有界。
                parts = self.owner.prune_cache(self.cache, self.interval)
                self.ready.set()
                has_pending = any(part not in self.loaded_parts for part in parts)
                # 有新数据且没有待重试分片时，30 分钟内不必再扫归档；
                # 404/失败分片保持每分钟巡检（实际请求由退避间隔控制）。
                for _ in range(30 if history and not has_pending else 1):
                    await asyncio.sleep(60)
                    if time.monotonic() - self.last_use > 120:
                        return
        finally:
            self.ready.set()
            self.owner.feeds.pop((self.symbol, self.interval), None)
            # feed 已经退出，缓存条目变为闲置：立即回收超出上限的条目，
            # 否则 65 个活跃图全部退出后会留下 65 个闲置缓存（上限 64）。
            # 仍在 feeds 中的活跃图不会被引擎淘汰，历史保持完整。
            self.owner._evict_inactive()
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
