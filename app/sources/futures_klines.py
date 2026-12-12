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
from ..binance_ratelimit import (
    BinanceRateLimit, BinanceRateLimitError, kline_request_weight,
)
from ..kline_merge import MergeBuffer
from ..kline_integrity import analyze, period_start, expected_next, INTERVAL_MS

log = logging.getLogger(__name__)
ARCHIVE = "https://data.binance.vision/data/futures/um"
# 币安 REST（同域合约接口）：归档日文件 T+1 延迟发布时按时间范围补齐缺口。
# 全程币安数据源，不引入其他交易所。
FAPI = "https://fapi.binance.com"
# 现货公开 K 线（与合约分开 scope / 限制，绝不混用）。
SPOT_VISION = "https://data-api.binance.vision"
DAY = timedelta(days=1)
# 进程内归档缓存：闲置 feed 退出后仍可复用，但总条目和单图历史都有上限。
MAX_CACHE_ENTRIES = 64
# 同时存在的 K 线 WS 订阅上限。超过时淘汰最久未使用的 feed，
# 防止长时间切换标的/周期后订阅无限累积。
MAX_ACTIVE_FEEDS = 32
MAX_HISTORY_BARS = 20_000
MISSING_RETRY_S = (60, 120, 300, 600)
# 归档 404 后先用 REST 补齐的等待时间：归档常在 UTC 凌晨才发布，
# 首次命中 404 立即补，避免每天 00:00-04:00 整段缺口；后续按退避巡检。
REST_FILL_INTERVAL_S = 300


# 归档只为这些周期提供日线分片（1d/3d/1w/1M/1y 共用 source_interval=1d），
# 落库/返回前必须按目标周期聚合，否则周线会被写成日线。
DAY_AGG_INTERVALS = frozenset({"3d", "1w", "1M", "1y"})


def _cell(row: list, idx: int):
    return row[idx] if len(row) > idx else None


def _sum_or_none(values: list):
    """任一子周期缺失则返回 None：宁可标缺口，也不把不完整的聚合当真。"""
    if not values or any(value is None for value in values):
        return None
    return sum(values)


def aggregate_rows(rows: list, interval: str,
                   source_interval: str | None = None) -> list:
    """把细粒度 K 线聚合到 interval 的周期桶（UTC）。

    - OHLC：开=首、高=max、低=min、收=末；
    - 成交量/成交额/笔数/主动买入：求和；任一子周期缺失则整列为 None；
    - 收盘时间按桶尾计算（1M/1y 用真实日历边界）；
    - 输出仍为币安 12 列，缺失列保持 None，不填 0。
    - 传入 `source_interval` 时做**子周期栅格校验**：桶内子根数不足则把成交量类
      列置 None（"未知"），而不是把残缺的几根加起来当总量。
      旧实现只在"子根存在但字段为 None"时给 None，整个子周期缺失是发现不了的
      —— 那样算出来的 15m 成交量会凭空少一截，而且看不出少了。
    """
    if not rows:
        return []
    ordered = sorted(rows, key=lambda row: int(row[0]))
    out: list[list] = []
    start: int | None = None
    acc: dict | None = None

    def flush() -> None:
        if acc is None:
            return
        out.append([
            acc["start"], acc["open"], acc["high"], acc["low"], acc["close"],
            _sum_or_none(acc["vol"]), expected_next(acc["start"], interval) - 1,
            _sum_or_none(acc["qvol"]), _sum_or_none(acc["trades"]),
            _sum_or_none(acc["taker"]), _sum_or_none(acc["taker_q"]), None,
        ])

    expected_sub = _expected_sub_bars(interval, source_interval)
    counted: dict[int, int] = {}

    for row in ordered:
        bucket = period_start(int(row[0]), interval)
        counted[bucket] = counted.get(bucket, 0) + 1
        if acc is None or bucket != start:
            flush()
            start = bucket
            acc = {
                "start": bucket,
                "open": _cell(row, 1),
                "high": _cell(row, 2),
                "low": _cell(row, 3),
                "close": _cell(row, 4),
                "vol": [_cell(row, 5)],
                "qvol": [_cell(row, 7)],
                "trades": [_cell(row, 8)],
                "taker": [_cell(row, 9)],
                "taker_q": [_cell(row, 10)],
            }
            continue
        high, low = _cell(row, 2), _cell(row, 3)
        acc["high"] = None if acc["high"] is None or high is None else max(acc["high"], high)
        acc["low"] = None if acc["low"] is None or low is None else min(acc["low"], low)
        acc["close"] = _cell(row, 4)
        acc["vol"].append(_cell(row, 5))
        acc["qvol"].append(_cell(row, 7))
        acc["trades"].append(_cell(row, 8))
        acc["taker"].append(_cell(row, 9))
        acc["taker_q"].append(_cell(row, 10))
    flush()
    if expected_sub:
        now_ms = int(time.time() * 1000)
        for item in out:
            start = int(item[0])
            # 正在形成的桶本来就不全（例如 3d 的第 1 天），保留部分和；
            # 只有"已经收盘"的桶子根不足才算数据缺失。
            if expected_next(start, interval) > now_ms:
                continue
            if counted.get(start, 0) < expected_sub:
                # 子周期不全：成交量/额/笔数/主动买卖一律置 None（未知），
                # 绝不把残缺子集的和写成一个"看起来正常"的总量。
                item[5] = item[7] = item[8] = item[9] = item[10] = None
    return out


#: 长度会变的周期不参与子根数校验（1M/1y/1w 的真实边界由日历决定）。
_FIXED_STEP_INTERVALS = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h",
                         "6h", "8h", "12h", "1d", "3d"}


def _expected_sub_bars(interval: str, source_interval: str | None) -> int | None:
    """一个目标桶应包含多少根基周期 K 线；无法判定时返回 None（不做校验）。"""
    if not source_interval:
        return None
    if interval not in _FIXED_STEP_INTERVALS or source_interval not in _FIXED_STEP_INTERVALS:
        return None
    target_ms = INTERVAL_MS.get(interval)
    source_ms = INTERVAL_MS.get(source_interval)
    if not target_ms or not source_ms or target_ms <= source_ms:
        return None
    return int(target_ms // source_ms)


def group_days(rows: list, interval: str) -> list:
    """兼容旧名：日线聚合到 3d/1w/1M/1y。"""
    return aggregate_rows(rows, interval, source_interval="1d")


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
        # 每根 K 线的合并元数据：source / closed / rank。用于内存视图与 DB 一致的优先级。
        self.meta: dict[int, tuple[str, bool, int]] = {}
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
                 rest_fill: bool = False, limiter=None, gateway=None,
                 kline_db=None, repair=None, publish=None):
        self.client = client
        self.fapi_base = fapi_base.rstrip("/")
        # 全局限频器：所有币安 REST 请求共用，禁止各模块独立重试。
        self.limiter = limiter
        self.gateway = gateway
        self.publish = publish
        # 持久化与缺口队列（由 main.lifespan 注入）。
        self.db = kline_db
        self.repair = repair
        # 归档 404 时是否用币安 REST 补齐：默认关闭，避免改动纯归档语义；
        # 线上由 main.py 显式开启（全程币安数据源）。
        self.rest_fill = rest_fill
        self.feeds = {}
        # 进程内复用：feed 因空闲回收后再次打开同一图不必重下全部分片。
        self.cache: OrderedDict[tuple[str, str], FeedCache] = OrderedDict()
        self.max_cache_entries = MAX_CACHE_ENTRIES
        self.max_active_feeds = MAX_ACTIVE_FEEDS
        self.feed_evictions = 0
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
            # meta 与 history 同步裁剪，否则长跑时每根 K 线的合并元数据只增不减。
            cache.meta.pop(key, None)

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
                if self.gateway is not None:
                    response = await self.gateway.get(
                        url, scope="archive", weight=1, raise_for_status=False)
                else:
                    response = await self.client.get(url)
            self.stats["download_s"] += time.perf_counter() - t0
            if response.status_code == 404:
                self.stats["missing"] += 1
                return [], "missing"
            response.raise_for_status()
            content = response.content
        except (httpx.HTTPError, OSError, ValueError, BinanceRateLimitError) as exc:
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
        if self.gateway is None:
            if self.limiter is not None:
                if not await self.limiter.wait_unavailable(max_wait_s=5.0):
                    cache.rest_filled[part] = now + REST_FILL_INTERVAL_S
                    return []
                try:
                    await self.limiter.acquire()
                except BinanceRateLimitError:
                    cache.rest_filled[part] = now + REST_FILL_INTERVAL_S
                    return []
        try:
            if self.gateway is not None:
                response = await self.gateway.get(
                    f"{self.fapi_base}/fapi/v1/klines", params=params,
                    scope="futures", timeout=10,
                    weight=kline_request_weight(params["limit"]))
            else:
                response = await self.client.get(
                    f"{self.fapi_base}/fapi/v1/klines", params=params, timeout=10)
                if self.limiter is not None:
                    limited = self.limiter.observe_response(
                        response.status_code,
                        getattr(response, "headers", None),
                        getattr(response, "text", ""))
                    if limited:
                        log.debug("REST 补齐受限 %s %s: HTTP %s", symbol, stamp, response.status_code)
                        cache.rest_filled[part] = now + REST_FILL_INTERVAL_S
                        return []
            # 限频/封禁：保留缺失状态，等待原有退避机制重试，不记已补齐。
            if response.status_code in (418, 429, 451):
                log.debug("REST 补齐受限 %s %s: HTTP %s", symbol, stamp, response.status_code)
                cache.rest_filled[part] = now + REST_FILL_INTERVAL_S
                return []
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, OSError, ValueError, BinanceRateLimitError) as exc:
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
        # 本轮新增数据持久化到本地库，供增量同步与重启恢复复用。
        if self.db is not None and rows:
            try:
                # 关键：归档对 3d/1w/1M/1y 只有日线分片，必须聚合后再落库，
                # 否则本地优先会把日线当成周/月/年线返回。
                stored = (aggregate_rows(rows, interval, source_interval="1d")
                          if interval in DAY_AGG_INTERVALS else rows)
                await asyncio.to_thread(
                    self.db.stage_bars, symbol, interval, stored, source="archive")
            except Exception as exc:  # noqa: BLE001
                log.debug("暂存 K 线失败 %s %s: %s", symbol, interval, exc)
        out = {r[0]: r for r in rows}
        for ts in out:
            cache.meta[ts] = ("archive", True, 30)
        return out

    async def fetch_repair_range(self, symbol: str, interval: str,
                                 start_ts: int, end_ts: int,
                                 market: str = "futures") -> bool:
        """缺口修复执行器：用币安 REST 按时间范围补齐，写回本地库与内存缓存。

        全程币安数据；Spot 与 Futures 使用不同 endpoint/scope，落库时写入
        对应 market，避免两条序列互相覆盖。
        """
        # 币安 REST 没有 1y 周期；年线统一由 1d 聚合，修复任务视为无需执行。
        if interval == "1y":
            return True
        # REST 被限频封禁时改走 S3 归档（两套系统，归档不受权重封禁影响）。
        # 不做这个兜底，封禁期间修复队列只会一直 skipped_banned，缺口永远补不上。
        if self.limiter is not None and self.limiter.is_banned():
            return await self.fetch_repair_from_archive(symbol, interval,
                                                        start_ts, end_ts, market)
        if self.gateway is None and self.limiter is not None and not await self.limiter.wait_unavailable(max_wait_s=5.0):
            return await self.fetch_repair_from_archive(symbol, interval,
                                                        start_ts, end_ts, market)
        is_spot = market == "spot"
        step = INTERVAL_MS.get(interval, 60_000)
        cursor = start_ts
        collected: list[list] = []
        page_limit = 1000 if is_spot else 1500
        base = SPOT_VISION if is_spot else self.fapi_base
        path = "/api/v3/klines" if is_spot else "/fapi/v1/klines"
        scope = "spot" if is_spot else "futures"
        # 单次修复最多拉 20 页，避免异常区间无限循环（30000 根 15m ≈ 7.8 个月）。
        for _ in range(20):
            # end_ts 是闭区间：单根缺口 start == end 也要请求一次。
            if cursor > end_ts:
                break
            chunk = min(page_limit, max(1, (end_ts - cursor) // step + 1))
            params = {
                "symbol": symbol, "interval": interval,
                "startTime": cursor, "endTime": end_ts,
                "limit": chunk,
            }
            try:
                if self.gateway is not None:
                    response = await self.gateway.get(
                        f"{base}{path}", params=params,
                        scope=scope, timeout=15,
                        weight=kline_request_weight(chunk))
                else:
                    if self.limiter is not None:
                        await self.limiter.acquire()
                    else:
                        await asyncio.sleep(0)
                    response = await self.client.get(
                        f"{base}{path}", params=params, timeout=15)
                    if self.limiter is not None:
                        limited = self.limiter.observe_response(
                            response.status_code,
                            getattr(response, "headers", None),
                            getattr(response, "text", ""))
                        if limited:
                            return await self.fetch_repair_from_archive(
                                symbol, interval, start_ts, end_ts, market)
                response.raise_for_status()
                data = response.json()
            except Exception as exc:  # noqa: BLE001
                # 限频/禁流不是"失败"，是"现在取不到"：先试归档，取不到就上报延后，
                # 让调度器稍后重试（不消耗重试次数）。宽泛 except 直接 return False
                # 会让这类任务在 7 次后变成假失败（线上实测 390 条）。
                from ..kline_repair import RepairDeferred
                if type(exc).__name__ in ("BinanceRateLimitError", "RateLimited", "HTTPStatusError"):
                    status = getattr(getattr(exc, "response", None), "status_code", None)
                    if status in (418, 429):
                        log.info("缺口修复限频，改走归档 %s %s（HTTP %s）", symbol, interval, status)
                        if await self.fetch_repair_from_archive(symbol, interval, start_ts, end_ts, market):
                            return True
                        raise RepairDeferred(f"限频 HTTP {status}") from exc
                # 其他异常：至少要能在日志里看到原因，而不是只留一句"执行器返回失败"
                log.warning("缺口修复取数失败 %s %s: %s: %s",
                            symbol, interval, type(exc).__name__, str(exc)[:160])
                return False
            if not isinstance(data, list) or not data:
                break
            for item in data:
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
                    collected.append(row)
                except (TypeError, ValueError):
                    continue
            last_ts = int(data[-1][0])
            if len(data) < chunk or last_ts >= end_ts:
                break
            cursor = last_ts + step
        if not collected:
            # 上游确实没有数据（如上市前区间），视为已完成，避免无限重试。
            return True
        if self.db is not None:
            await asyncio.to_thread(
                self.db.stage_bars, symbol, interval, collected,
                source="rest", closed=None, market=market)
            await asyncio.to_thread(self.db.flush)
        # 内存缓存只服务合约归档 feed；Spot 仅持久化 + REST 尾部同步。
        if not is_spot:
            cache = self.cache_for(symbol, interval)
            cache.history.update({r[0]: r for r in collected})
        self.stats["rest_filled"] += 1
        log.info("缺口修复完成 %s %s %s [%s,%s]：%d 根",
                 market, symbol, interval, start_ts, end_ts, len(collected))
        return True

    async def fetch_repair_from_archive(self, symbol: str, interval: str,
                                        start_ts: int, end_ts: int,
                                        market: str = "futures") -> bool:
        """用 data.binance.vision 归档补齐区间；返回是否写入成功。"""
        from ..kline_archive import fetch_range, supports

        if self.db is None:
            return False
        if not supports(interval):
            log.debug("归档不支持周期 %s，跳过 %s", interval, symbol)
            return False
        rows, problems = await fetch_range(self.client, symbol, interval,
                                           start_ts, end_ts, market=market)
        if problems:
            log.info("归档补齐 %s %s 部分失败：%s", symbol, interval,
                     "；".join(problems[:3]))
        if not rows:
            # 归档里也没有（未发布/上市前），交给调用方按原逻辑重试或判空。
            return False
        await asyncio.to_thread(
            self.db.stage_bars, symbol, interval, rows,
            source="vision", closed=None, market=market)
        await asyncio.to_thread(self.db.flush)
        if market != "spot":
            cache = self.cache_for(symbol, interval)
            cache.history.update({r[0]: r for r in rows})
        self.stats["archive_filled"] = int(self.stats.get("archive_filled", 0)) + 1
        log.info("归档补齐完成 %s %s %s [%s,%s]：%d 根", market, symbol, interval,
                 start_ts, end_ts, len(rows))
        return True

    def detect_gaps(self, symbol: str, interval: str, *,
                    priority: int = 0) -> int:
        """对当前内存历史做完整性检测，发现的缺口入队。返回新增任务数。"""
        cache = self.cache.get((symbol, interval))
        if cache is None or not cache.history:
            return 0
        return self.detect_gaps_in(symbol, interval, list(cache.history.values()),
                                   priority=priority)

    def detect_gaps_in(self, symbol: str, interval: str, rows: list, *,
                       priority: int = 0, market: str = "futures") -> int:
        """对给定 K 线集合做完整性检测，缺口入队。返回新增任务数。"""
        if self.repair is None or not rows:
            return 0
        try:
            report = analyze(symbol, interval, rows, check_trailing=True)
        except Exception as exc:  # noqa: BLE001
            log.debug("完整性检测失败 %s %s: %s", symbol, interval, exc)
            return 0
        added = 0
        for start, end in report.gaps:
            if self.repair.enqueue(symbol, interval, start, end - 1,
                                   reason="integrity", priority=priority,
                                   market=market):
                added += 1
        return added

    async def missing_in_range(self, symbol: str, interval: str,
                               start_ts: int, end_ts: int,
                               market: str = "futures") -> int:
        """修复后复核：数据库 + 内存 live 中实际存在的周期边界。"""
        if self.db is None:
            return 0
        return await asyncio.to_thread(
            self.db.missing_in_range, symbol, interval, start_ts, end_ts,
            market=market)

    async def sync_tail(self, symbol: str, interval: str, count: int = 30,
                        market: str = "futures") -> bool:
        """增量同步尾部：用币安 REST 拉最近 count 根并 upsert 到本地库。

        只补尾部窗口，不重拉完整历史——这是「历史读本地、增量同步」的落点。
        """
        # 币安 REST 没有 1y 周期；1y 序列由 1d 聚合维护，不能走原生 1y 请求。
        if interval == "1y":
            return True
        step = INTERVAL_MS.get(interval, 60_000)
        now = int(time.time() * 1000)
        return await self.fetch_repair_range(
            symbol, interval, now - count * step, now, market=market)

    async def ensure_feed(self, symbol: str, interval: str) -> "ContractFeed":
        """确保当前图表拥有专属 K 线 WS；同标的/周期共享同一 feed。

        同 key 复用（订阅共享）；新建前强制订阅上限，淘汰最久未用的 feed。
        """
        key = (symbol, interval)
        feed = self.feeds.get(key)
        if feed is None:
            await self._enforce_feed_cap()
            # 构造会同步读整段本地库并装载分片（20k 行约 55ms+）；放线程执行，
            # 避免在请求协程里阻塞事件循环。
            feed = self.feeds[key] = await asyncio.to_thread(
                ContractFeed, self, symbol, interval)
            await feed.connection.start()
            feed.task = asyncio.create_task(feed.maintain())
        feed.last_use = time.monotonic()
        return feed

    async def _enforce_feed_cap(self) -> None:
        """订阅数量上限：淘汰最久未用 feed，避免长时间切换后无限累积。"""
        while len(self.feeds) >= self.max_active_feeds:
            key = min(self.feeds, key=lambda k: self.feeds[k].last_use)
            await self.release_feed(key[0], key[1], force=True)

    async def release_feed(self, symbol: str, interval: str, *,
                           force: bool = False) -> bool:
        """显式释放一个订阅（引用计数归零路径）。

        `force=True` 用于容量淘汰；普通调用只在 feed 已空闲时释放。
        返回是否真正释放。观察中的图表由 maintain() 的 120s 空闲退出兜底。
        """
        key = (symbol, interval)
        feed = self.feeds.get(key)
        if feed is None:
            return False
        if not force and time.monotonic() - feed.last_use <= 120:
            return False
        self.feeds.pop(key, None)
        self.feed_evictions += 1
        task = feed.task
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        else:
            await feed.connection.stop()
        log.debug("释放 K 线订阅 %s %s（活跃 %d）", symbol, interval, len(self.feeds))
        return True

    def subscription_stats(self) -> dict:
        return {
            "active_feeds": len(self.feeds),
            "max_feeds": self.max_active_feeds,
            "evictions": self.feed_evictions,
            "keys": [f"{s}|{i}" for (s, i) in list(self.feeds)[:64]],
        }

    async def bars(self, symbol, interval, limit):
        feed = await self.ensure_feed(symbol, interval)
        await feed.ready.wait()
        rows = await asyncio.to_thread(feed._merged_rows)
        if interval in DAY_AGG_INTERVALS:
            rows = aggregate_rows(rows, interval, source_interval="1d")
        return rows[-limit:], bool(feed.live) and feed.connection.state.connected

    async def on_kline_update(self, symbol: str, interval: str, row: list,
                              closed: bool, exchange_ts: int = 0,
                              recv_ts: int = 0) -> None:
        """把实时 K 线广播给前端；不等待 SQLite/健康轮询。

        同时携带分段延迟时间戳：
        - exchange_ts：币安事件时间（交易所侧）
        - recv_ts：本地 WS 收到时间
        - broadcast_ts：后端广播时间
        """
        if self.publish is None:
            return
        now_ms = int(time.time() * 1000)
        try:
            await self.publish({
                "type": "kline",
                "symbol": symbol,
                "interval": interval,
                "source": "binance-contract",
                "closed": bool(closed),
                "exchange_ts": int(exchange_ts or 0),
                "recv_ts": int(recv_ts or now_ms),
                "broadcast_ts": now_ms,
                "bar": row,
            })
        except Exception as exc:  # noqa: BLE001 - 广播失败不影响行情
            log.debug("K 线广播失败 %s %s: %s", symbol, interval, exc)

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
        self.db = owner.db if owner is not None else None
        # 历史优先从本地库读取；冷启动直接用持久化数据，不必重下全部归档。
        if self.db is not None:
            try:
                local = self.db.load_bars_with_meta(symbol, interval)
                if local:
                    self.cache.history.update(local[0])
                    self.cache.meta.update(local[1])
                    log.info("本地 K 线底座 %s %s：%d 根", symbol, interval, len(local[0]))
            except Exception as exc:  # noqa: BLE001
                log.debug("读取本地 K 线失败 %s %s: %s", symbol, interval, exc)
        shards = self.db.load_shards(symbol, interval) if self.db is not None else None
        if shards:
            self.cache.loaded_parts.update(shards["loaded"])
            self.cache.missing.update(shards["missing"])
            self.cache.rest_filled.update(shards["rest_filled"])
        # 历史/已加载分片来自进程内缓存，feed 退出后仍可复用。
        self.history = self.cache.history
        self.loaded_parts = self.cache.loaded_parts
        self.live = {}
        self.live_closed: set[int] = set()
        self.last_use = time.monotonic()
        self.ready = asyncio.Event()
        # WS 断线回补状态：断开时刻、最后确认收盘的 K 线。
        self.disconnected_at_ms: int | None = None
        self.last_closed_ts: int | None = None
        self.reconnect_count = 0
        stream_interval = "1M" if interval == "1y" else interval
        # /market/stream 用 SUBSCRIBE 消息订阅；把流放到 streams 里，
        # 避免在 URL 里拼 ?streams=（该格式不是币安文档里的组合流写法）。
        self.connection = BinanceWSConnection(
            "chart", WS_MARKET,
            [f"{symbol.lower()}@kline_{stream_interval}"],
            self.on_kline, ConnState(),
            on_state_change=self._on_ws_state,
            # K 线流不套静默看门狗：4h/1d 在冷门标的上可能很久没有 @kline 消息，
            # 超时重连只会制造无意义的断连；缺口由 _on_ws_state + 修复队列兜底。
            silence_timeout_s=0,
        )

    def _on_ws_state(self) -> None:
        """连接状态变化回调：记录断开时刻，恢复时按实际缺口区间入队。"""
        connected = self.connection.state.connected
        now_ms = int(time.time() * 1000)
        if not connected:
            if self.disconnected_at_ms is None:
                self.disconnected_at_ms = now_ms
            return
        if self.disconnected_at_ms is None:
            return  # 首次连接，无缺口窗口。
        self.reconnect_count += 1
        disconnected = self.disconnected_at_ms
        self.disconnected_at_ms = None
        step = INTERVAL_MS.get(self.interval, 60_000)
        # 起点：最后一根已确认收盘的 K 线之后；无记录时从断开时刻对齐的周期起点。
        if self.last_closed_ts is not None:
            gap_start = expected_next(self.last_closed_ts, self.interval)
        else:
            gap_start = period_start(disconnected, self.interval)
        # 终点：当前周期起点（未收盘根由实时流持续推送，不需要回补）。
        gap_end = period_start(now_ms, self.interval)
        if gap_start >= gap_end:
            return
        repair = self.owner.repair if self.owner is not None else None
        if repair is None:
            return
        added = repair.enqueue(self.symbol, self.interval, gap_start, gap_end - 1,
                               reason="ws_reconnect", priority=1,
                               detail=f"WS 断开 {disconnected}~{now_ms}，约 {(gap_end - gap_start)//step} 根")
        if added:
            log.info("WS 重连回补 %s %s：%d 根", self.symbol, self.interval,
                     (gap_end - gap_start) // step)

    async def on_kline(self, event):
        k = event.get("k", {})
        stream_interval = "1M" if self.interval == "1y" else self.interval
        if event.get("s") != self.symbol or k.get("t") is None:
            return
        if k.get("i") not in (None, stream_interval):
            return
        # 1y 没有原生流：订阅的是 1M，若把月线按 1y 落库/广播会污染年线。
        # 年线由 1d 聚合结果与轮询维护，这里直接忽略。
        if self.interval == "1y":
            return
        t = int(k["t"])
        exchange_ts = int(event.get("E") or k.get("T") or 0)
        recv_ts = int(time.time() * 1000)
        # 过期/乱序消息保护：迟到消息可以保留在内存中供完整性分析，
        # 但绝不广播给图表、也不写回本地库，避免重连后的旧推送把图表回退。
        stale = False
        if self.last_closed_ts is not None:
            if t < self.last_closed_ts:
                stale = True
            elif (t == self.last_closed_ts and t in self.live_closed
                  and not k.get("x")):
                stale = True
        if stale:
            log.debug("忽略过期 K 线广播/落库 %s %s ts=%s closed=%s",
                      self.symbol, self.interval, t, self.last_closed_ts)
        # 保留币安 12 列：WS 事件包含成交额/主动成交量，不能只存 6 列。
        row = [t]
        for key in ("o", "h", "l", "c", "v"):
            try:
                row.append(float(k[key]))
            except (TypeError, ValueError, KeyError):
                row.append(None)
        row.append(t + INTERVAL_MS.get(self.interval, 60_000) - 1)
        for key in ("q", "n", "V", "Q"):
            try:
                row.append(float(k[key]))
            except (TypeError, ValueError, KeyError):
                row.append(None)
        row.append(None)
        self.live[t] = row
        # 记录最后一根已确认收盘的 K 线，供断线回补计算缺失区间。
        step = INTERVAL_MS.get(self.interval, 60_000)
        if k.get("x"):
            # 币安直接标记收盘：立即推进游标。
            self.live_closed.add(t)
            if self.last_closed_ts is None or t > self.last_closed_ts:
                self.last_closed_ts = t
        else:
            # 新根到达说明上一根已收盘。
            for old_ts in list(self.live):
                if old_ts + step <= t:
                    self.live_closed.add(old_ts)
                    if self.last_closed_ts is None or old_ts > self.last_closed_ts:
                        self.last_closed_ts = old_ts
        owner_update = getattr(self.owner, "on_kline_update", None)
        if owner_update is not None and not stale:
            # 先推送实时图，不等待 DB staging/flush。
            await owner_update(
                self.symbol, self.interval, row, bool(k.get("x", False)),
                exchange_ts=exchange_ts, recv_ts=recv_ts)
        if self.db is not None and not stale:
            self.db.stage_bars(self.symbol, self.interval, [row],
                               source="ws", closed=bool(k.get("x", False)))
            # 达到 staging 阈值时异步批量落盘；正常定时 flush 仍然保留。
            if self.db.staged_count >= self.db.stage_limit:
                asyncio.create_task(asyncio.to_thread(self.db.flush))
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
                # 周期性完整性巡检：只在归档分片基本就绪后检测，
                # 否则会把"还没下载的历史"误判为缺口，产生无谓 REST 请求。
                # 批量持久化：每轮最多一次同步 SQLite 写，不在行情热路径上。
                if self.owner.db is not None:
                    await asyncio.to_thread(self.owner.db.flush)
                    await asyncio.to_thread(
                        self.owner.db.save_shards, self.symbol, self.interval,
                        loaded=self.cache.loaded_parts,
                        missing=self.cache.missing,
                        rest_filled=self.cache.rest_filled,
                    )
                self.ready.set()
                has_pending = any(part not in self.loaded_parts for part in parts)
                # 周期性完整性巡检：只在归档分片基本就绪后检测，
                # 否则会把"还没下载的历史"误判为缺口，产生无谓 REST 请求。
                if not has_pending:
                    self.owner.detect_gaps(self.symbol, self.interval, priority=1)
                # 有新数据且没有待重试分片时，30 分钟内不必再扫归档；
                # 404/失败分片保持每分钟巡检（实际请求由退避间隔控制）。
                cycles = 30 if history and not has_pending else 1
                for _ in range(cycles):
                    await asyncio.sleep(60)
                    # 每分钟把暂存行落盘。原先这里 30 分钟才 flush 一次，对 V1 无感
                    # （图表直接读内存），但 V2 的权威库只有落盘后才可见——
                    # 不落盘就等于「没有实时写入」（DQ-02）。
                    if self.owner.db is not None and self.owner.db.staged_count:
                        await asyncio.to_thread(self.owner.db.flush)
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

    def _merged_rows(self) -> list[list]:
        """按 source/rank/closed 统一合并 history + live（生产路径）。"""
        buffer = MergeBuffer()
        groups: dict[tuple[str, bool], list[list]] = {}
        for ts, row in self.history.items():
            source, closed, _rank = self.cache.meta.get(ts, ("archive", True, 30))
            groups.setdefault((source, closed), []).append(row)
        for (source, closed), rows in groups.items():
            buffer.merge(rows, source=source, closed=closed)
        groups = {}
        for ts, row in self.live.items():
            groups.setdefault(("ws", ts in self.live_closed), []).append(row)
        for (source, closed), rows in groups.items():
            buffer.merge(rows, source=source, closed=closed)
        return buffer.snapshot()

    def bars(self, limit):
        rows = self._merged_rows()
        if self.interval in {"1w", "3d", "1M", "1y"}:
            rows = group_days(rows, self.interval)
        return rows[-limit:]
