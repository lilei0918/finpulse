"""K 线数据链路的组合故障测试。

全部使用 Mock / 故障注入，**不向币安发真实高频请求**，不触发 IP 封禁。
覆盖：断线时长矩阵、跨收盘边界断线、ZIP 404、REST 429/418、三合一故障、
限频解除后自动补齐、进程重启恢复、重复/乱序/迟到数据、多标的并发、
前端缓存与数据库一致性、修复后指标重算。
"""
from __future__ import annotations

import asyncio
import csv
import io
import re
import time
import zipfile
from datetime import date, datetime, timezone

import pytest

from app.binance_ratelimit import BinanceRateLimit
from app.kline_db import KlineStore
from app.kline_integrity import analyze, expected_next, period_start
from app.kline_repair import KlineRepairQueue
from app.sources import futures_klines as fk
from app.sources.futures_klines import ContractFeed, FeedCache, FuturesKlines

MIN = 60_000
STEP = 15 * MIN
BASE = 1_767_571_200_000  # 2026-01-05 00:00 UTC（周一）
DAY_MS = 86_400_000


def day_start(stamp: str) -> int:
    y, m, d = (int(x) for x in stamp.split("-"))
    return int(datetime(y, m, d, tzinfo=timezone.utc).timestamp() * 1000)


# --------------------------------------------------------------------- 替身

class FakeResponse:
    def __init__(self, status: int = 200, content: bytes = b"", json_data=None,
                 headers: dict | None = None, text: str = ""):
        self.status_code = status
        self.content = content
        self._json = json_data
        self.headers = headers or {}
        self.text = text

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise fk.httpx.HTTPStatusError(
                f"HTTP {self.status_code}", request=None, response=self)


def _zip_bytes(rows: list[list]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for row in rows:
        writer.writerow(row)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("klines.csv", buf.getvalue())
    return out.getvalue()


def kline_rows(start_ts: int, count: int, step: int = STEP,
               price: float = 100.0, drift: float = 0.0) -> list[list]:
    rows = []
    for i in range(count):
        ts = start_ts + i * step
        px = price + drift * i
        rows.append([ts, px, px + 1, px - 1, px + 0.5, 10.0,
                     ts + step - 1, 1000.0, 5, 4.0, 800.0, 0])
    return rows


class FaultClient:
    """可注入故障的 HTTP 替身：归档按日返回 ZIP，REST 返回 JSON。

    默认：归档对每个日文件返回该日 96 根 15m K 线；可通过 archive_missing
    精确制造 404，通过 rest_status/rest_text 制造限频。
    """

    def __init__(self, *, archive_missing: set[str] | None = None,
                 rest_rows=None, rest_status: int = 200, rest_text: str = "",
                 rest_headers: dict | None = None, archive_rows=None):
        self.archive_missing = set(archive_missing or ())
        self.rest_rows = rest_rows
        self.rest_status = rest_status
        self.rest_text = rest_text
        self.rest_headers = rest_headers or {}
        self.archive_rows = archive_rows
        self.archive_calls: list[str] = []
        self.rest_calls: list[dict] = []

    async def get(self, url, *, params=None, timeout=None):
        if "/fapi/v1/klines" in url:
            self.rest_calls.append(dict(params or {}))
            rows = self.rest_rows
            if rows is None:
                symbol = (params or {}).get("symbol", "")
                price = 100.0 + (hash(symbol) % 50)
                rows = kline_rows(BASE, 96, price=price)
            return FakeResponse(self.rest_status, json_data=rows,
                                text=self.rest_text, headers=self.rest_headers)
        self.archive_calls.append(url)
        name = url.rsplit("/", 1)[-1]
        for missing in self.archive_missing:
            if name.endswith(f"-{missing}.zip"):
                return FakeResponse(404, text="not found")
        if self.archive_rows is not None:
            return FakeResponse(200, content=_zip_bytes(self.archive_rows))
        # 文件名形如 BTCUSDT-15m-2026-01-04.zip / BTCUSDT-15m-2025-12.zip
        match = re.search(r"(\d{4})-(\d{2})-(\d{2})\.zip$", name)
        if match:
            stamp = f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
        else:
            month = re.search(r"(\d{4})-(\d{2})\.zip$", name)
            if not month:
                return FakeResponse(200, content=_zip_bytes([]))
            stamp = f"{month.group(1)}-{month.group(2)}-01"
        return FakeResponse(200, content=_zip_bytes(kline_rows(day_start(stamp), 96)))


class FakeOwner:
    """ContractFeed 的最小宿主。"""

    def __init__(self, repair=None, db=None):
        self.repair = repair
        self.db = db
        self.cache: dict[tuple[str, str], FeedCache] = {}
        self.clock = time.monotonic

    def cache_for(self, symbol, interval):
        key = (symbol, interval)
        if key not in self.cache:
            self.cache[key] = FeedCache()
        return self.cache[key]


def kline_event(symbol: str, ts: int, closed: bool = True, price: float = 100.0) -> dict:
    return {
        "s": symbol,
        "k": {"t": ts, "o": str(price), "h": str(price + 1), "l": str(price - 1),
              "c": str(price + 0.5), "v": "10", "q": "1000", "n": 5,
              "V": "4", "Q": "800", "x": closed},
    }


@pytest.fixture
def frozen_clock(monkeypatch):
    """可控时钟：now 由测试显式推进（秒级浮点）。"""
    state = {"now": BASE / 1000}

    def fake_time() -> float:
        return state["now"]

    monkeypatch.setattr(time, "time", fake_time)
    return state


def task_bars(task: dict, step: int = STEP) -> int:
    """任务时间范围覆盖的已收盘 K 线根数。

    约定：任务区间是「闭区间毫秒范围」，覆盖缺失根的整个周期，
    因此根数 = (end - start) // step + 1。
    """
    return (task["end_ts"] - task["start_ts"]) // step + 1


# ------------------------------------------------- 1. 断线时长矩阵 + 跨收盘边界

@pytest.mark.parametrize("outage_s,expected_bars", [
    (3, 0),      # 3 秒：没有 K 线在断线期间收盘
    (30, 1),     # 30 秒：跨过 1 个收盘边界
    (300, 1),    # 5 分钟：仍只跨过 1 个收盘边界
    (3600, 4),   # 1 小时：15m 周期跨过 4 根
])
@pytest.mark.asyncio
async def test_ws_reconnect_backfills_exact_missing_range(outage_s, expected_bars,
                                                          frozen_clock, tmp_path):
    """按「最后已收盘 K 线 + 断线时刻 + 当前时刻」算真实缺口，不是固定根数。"""
    db = KlineStore(path=tmp_path / "kline.db")
    queue = KlineRepairQueue(db, BinanceRateLimit(), backoff_base_s=0.0, backoff_max_s=0.0)
    owner = FakeOwner(repair=queue, db=db)
    feed = ContractFeed(owner, "BTCUSDT", "15m")

    # 已连接，收到三根：第一、二根收盘，第三根仍在形成。
    feed.connection.state.connected = True
    feed._on_ws_state()
    for i in range(3):
        await feed.on_kline(kline_event("BTCUSDT", BASE + i * STEP, closed=(i < 2)))
    assert feed.last_closed_ts == BASE + STEP

    # 断线：发生在第三根收盘前 5 秒（跨收盘边界的临界点）。
    frozen_clock["now"] = (BASE + 3 * STEP - 5_000) / 1000
    feed.connection.state.connected = False
    feed._on_ws_state()

    # 断线持续 outage_s 后重连。
    frozen_clock["now"] = (BASE + 3 * STEP - 5_000 + outage_s * 1000) / 1000
    feed.connection.state.connected = True
    feed._on_ws_state()

    tasks = db.pending_repairs()
    if expected_bars == 0:
        assert tasks == [], "没有 K 线收盘就不该产生回补任务"
    else:
        assert len(tasks) == 1
        task = tasks[0]
        assert task["reason"] == "ws_reconnect"
        assert task_bars(task) == expected_bars
        # 缺口起点必须是最后一根已收盘 K 线的下一根。
        assert task["start_ts"] == expected_next(feed.last_closed_ts, "15m")
    db.close()


@pytest.mark.asyncio
async def test_ws_disconnect_exactly_at_close_boundary(frozen_clock, tmp_path):
    """断线正好落在收盘边界：那根刚收盘的 K 线必须计入缺口。"""
    db = KlineStore(path=tmp_path / "kline.db")
    queue = KlineRepairQueue(db, BinanceRateLimit(), backoff_base_s=0.0, backoff_max_s=0.0)
    owner = FakeOwner(repair=queue, db=db)
    feed = ContractFeed(owner, "BTCUSDT", "15m")

    feed.connection.state.connected = True
    feed._on_ws_state()
    await feed.on_kline(kline_event("BTCUSDT", BASE, closed=True))
    assert feed.last_closed_ts == BASE

    # 断线时刻 = 第二根开盘时刻（第二根刚开盘就断，未收盘，无需回补）。
    frozen_clock["now"] = (BASE + STEP) / 1000
    feed.connection.state.connected = False
    feed._on_ws_state()

    # 重连于第二根收盘后 1 分钟：第二根已在断线期间收盘且从未收到 → 缺 1 根。
    frozen_clock["now"] = (BASE + 2 * STEP + 60_000) / 1000
    feed.connection.state.connected = True
    feed._on_ws_state()

    tasks = db.pending_repairs()
    assert len(tasks) == 1
    assert tasks[0]["start_ts"] == BASE + STEP
    assert tasks[0]["end_ts"] == BASE + 2 * STEP - 1
    assert task_bars(tasks[0]) == 1
    db.close()


# ------------------------------------------------------------- 2. ZIP 404 / REST 限频

@pytest.mark.asyncio
async def test_zip_404_triggers_rest_gapfill(tmp_path):
    """归档日文件 404 → 用币安 REST 按时间范围补齐（全程币安）。"""
    today = date(2026, 1, 5)
    stamp = fk.archive_parts("15m", today)[0][2]
    assert stamp == "2026-01-04"
    client = FaultClient(archive_missing={stamp},
                         rest_rows=kline_rows(day_start(stamp), 96))
    limiter = BinanceRateLimit()
    klines = FuturesKlines(client, rest_fill=True, limiter=limiter)
    history = await klines.history("BTCUSDT", "15m", FeedCache(), today=today)
    # 该日 96 根来自 REST 补齐：时间戳落在 2026-01-04 当天。
    day_bars = [ts for ts in history
                if day_start(stamp) <= ts < day_start(stamp) + 86_400_000]
    assert len(day_bars) == 96
    assert klines.stats["rest_filled"] == 1
    assert client.rest_calls, "404 后必须请求币安 REST"
    assert client.rest_calls[0]["symbol"] == "BTCUSDT"
    assert client.rest_calls[0]["startTime"] == day_start(stamp)


@pytest.mark.asyncio
async def test_rest_418_does_not_mark_fill_as_done(tmp_path):
    """REST 418 时不写补齐状态，保留退避，等限频解除后重试。"""
    today = date(2026, 1, 5)
    stamp = fk.archive_parts("15m", today)[0][2]
    client = FaultClient(archive_missing={stamp}, rest_status=418,
                         rest_text="IP banned until 4000000000000")
    limiter = BinanceRateLimit()
    klines = FuturesKlines(client, rest_fill=True, limiter=limiter)
    cache = FeedCache()
    history = await klines.history("BTCUSDT", "15m", cache, today=today)
    # 404 当天没有任何数据（REST 被限频，缺口保留待补）。
    day_bars = [ts for ts in history
                if day_start(stamp) <= ts < day_start(stamp) + 86_400_000]
    assert day_bars == []
    assert klines.stats["rest_filled"] == 0
    assert limiter.is_banned() is True
    assert stamp in {p[2] for p in cache.missing}


@pytest.mark.asyncio
async def test_rest_429_is_handled_by_global_limiter(tmp_path):
    today = date(2026, 1, 5)
    stamp = fk.archive_parts("15m", today)[0][2]
    client = FaultClient(archive_missing={stamp}, rest_status=429,
                         rest_text="", rest_headers={"Retry-After": "30"})
    limiter = BinanceRateLimit()
    klines = FuturesKlines(client, rest_fill=True, limiter=limiter)
    await klines.history("BTCUSDT", "15m", FeedCache(), today=today)
    assert limiter.is_banned() is True
    assert limiter.state.retry_after_ms == 30_000


# ----------------------------------------------- 3. 三合一故障：404 + 418 + WS 断线

@pytest.mark.asyncio
async def test_combined_fault_zip404_rest418_ws_disconnect(tmp_path, frozen_clock):
    """归档 404 + REST 418 + WS 断线同时发生：不崩、留缺口、进队列、等自动修复。"""
    today = date(2026, 1, 5)
    stamp = fk.archive_parts("15m", today)[0][2]
    client = FaultClient(archive_missing={stamp}, rest_status=418,
                         rest_text="IP banned until 4000000000000")
    limiter = BinanceRateLimit()
    db = KlineStore(path=tmp_path / "kline.db")
    queue = KlineRepairQueue(db, limiter)
    klines = FuturesKlines(client, rest_fill=True, limiter=limiter,
                           kline_db=db, repair=queue)
    owner = FakeOwner(repair=queue, db=db)
    feed = ContractFeed(owner, "BTCUSDT", "15m")

    # WS 先连上并收到一根，然后断开。
    feed.connection.state.connected = True
    feed._on_ws_state()
    await feed.on_kline(kline_event("BTCUSDT", BASE, closed=True))
    frozen_clock["now"] = (BASE + 5 * STEP) / 1000
    feed.connection.state.connected = False
    feed._on_ws_state()

    # 归档 404 + REST 418：该日取不到数据，但整体不能抛异常。
    cache = FeedCache()
    history = await klines.history("BTCUSDT", "15m", cache, today=today)
    day_bars = [ts for ts in history
                if day_start(stamp) <= ts < day_start(stamp) + 86_400_000]
    assert day_bars == []
    assert limiter.is_banned() is True

    # 断线缺口进队列，等待限频解除后自动补齐。
    frozen_clock["now"] = (BASE + 6 * STEP) / 1000
    feed.connection.state.connected = True
    feed._on_ws_state()
    tasks = db.pending_repairs()
    assert tasks, "断线缺口应入队等待自动修复"
    assert all(t["reason"] == "ws_reconnect" for t in tasks)
    db.close()


# --------------------------------------------- 4. 限频解除后自动补齐（队列行为）

@pytest.mark.asyncio
async def test_repair_runs_automatically_after_ban_lifted(tmp_path):
    """封禁期间任务退避等待；限频解除后队列自动执行并把数据写回本地库。"""
    db = KlineStore(path=tmp_path / "kline.db")
    limiter = BinanceRateLimit()
    queue = KlineRepairQueue(db, limiter, poll_interval=0.01)

    calls: list[tuple] = []

    async def fetcher(symbol, interval, start_ts, end_ts):
        calls.append((symbol, interval, start_ts, end_ts))
        if limiter.is_banned():
            return False
        db.stage_bars(symbol, interval, kline_rows(start_ts, 4), source="rest")
        db.flush()
        return True

    queue.set_fetcher(fetcher)
    limiter.observe_response(418, {}, "IP banned until 4000000000000")
    queue.enqueue("BTCUSDT", "15m", BASE, BASE + 3 * STEP, reason="integrity", priority=1)
    await queue.start()
    await asyncio.sleep(0.1)
    # 封禁期间执行器**仍会被调用**：它内部会退到 S3 归档（不受权重封禁影响）。
    # 但封禁期间的这次调用必须失败（执行器自己判断 REST 不可用），任务保持待修。
    assert calls, "封禁期间也要让执行器尝试归档兜底"
    assert db.repair_stats()["done"] == 0, "封禁期间不应当把任务判为完成"

    # 限频解除 → 队列自动继续并真正写入。
    # 第一次失败已进入退避，这里把 next_ts 归零模拟退避到期，避免测试等 30s。
    db._conn.execute("UPDATE repair_tasks SET next_ts=0 WHERE status='pending'")  # noqa: SLF001
    db._conn.commit()
    calls.clear()
    limiter.clear_ban()
    await asyncio.sleep(0.3)
    assert calls, "限频解除后应自动执行修复"
    assert calls[0][0] == "BTCUSDT"
    assert db.repair_stats()["done"] >= 1
    assert len(db.load_bars("BTCUSDT", "15m")) == 4
    await queue.stop()
    db.close()


@pytest.mark.asyncio
async def test_repair_failure_uses_exponential_backoff(tmp_path):
    db = KlineStore(path=tmp_path / "kline.db")
    limiter = BinanceRateLimit()
    # 退避给 10ms（不是 0）：0 会让它在测试窗口内直接触到重试上限收敛，
    # 看不到"attempts 累计"这个被测行为。
    queue = KlineRepairQueue(db, limiter, poll_interval=0.01,
                             backoff_base_s=0.01, backoff_max_s=0.02)
    attempts = {"n": 0}

    async def always_fail(symbol, interval, start_ts, end_ts):
        attempts["n"] += 1
        return False

    queue.set_fetcher(always_fail)
    queue.enqueue("BTCUSDT", "15m", BASE, BASE + STEP, reason="integrity")
    await queue.start()
    await asyncio.sleep(0.12)
    await queue.stop()
    assert attempts["n"] >= 1
    row = db._conn.execute(  # noqa: SLF001 - 直接看落库状态，不依赖是否已收敛
        "SELECT attempts, next_ts, status FROM repair_tasks WHERE id=1").fetchone()
    assert row[0] >= 1, "失败次数必须累计"
    assert row[1] > 0, "必须写入毫秒级退避时间（0 表示立刻重试）"
    db.close()


# ----------------------------------------------------- 5. 进程异常退出与重启恢复

def test_restart_restores_bars_shards_and_tasks(tmp_path):
    """进程异常退出后重启：本地数据、分片状态、待修复任务都要恢复。"""
    path = tmp_path / "kline.db"
    db = KlineStore(path=path)
    db.stage_bars("BTCUSDT", "15m", kline_rows(BASE, 10), source="archive")
    db.flush()
    db.save_shards("BTCUSDT", "15m", loaded=[("15m", "daily", "2026-01-04")],
                   missing={("15m", "daily", "2026-01-03"): (1, 999.0)})
    db.enqueue_repair("BTCUSDT", "15m", BASE + 20 * STEP, BASE + 25 * STEP, "integrity")
    # 模拟异常退出：任务停在 running 状态，不调用 close()。
    db.next_repair()

    reopened = KlineStore(path=path)
    assert len(reopened.load_bars("BTCUSDT", "15m")) == 10
    shards = reopened.load_shards("BTCUSDT", "15m")
    assert ("15m", "daily", "2026-01-04") in shards["loaded"]
    assert shards["missing"][("15m", "daily", "2026-01-03")] == (1, 999.0)
    assert reopened.reset_stale_running() == 1
    assert reopened.repair_stats()["pending"] == 1
    reopened.close()


@pytest.mark.asyncio
async def test_feed_reads_local_db_as_history_base(tmp_path):
    """冷启动直接复用本地库做历史底座，不必重下全部归档。"""
    db = KlineStore(path=tmp_path / "kline.db")
    db.stage_bars("BTCUSDT", "15m", kline_rows(BASE, 20), source="archive")
    db.flush()
    owner = FakeOwner(db=db)
    feed = ContractFeed(owner, "BTCUSDT", "15m")
    assert len(feed.cache.history) == 20
    assert feed.cache.history[BASE][4] == 100.5
    db.close()


# -------------------------------------------------- 6. 重复 / 乱序 / 迟到数据

@pytest.mark.asyncio
async def test_late_and_duplicate_ws_events_are_idempotent(tmp_path):
    """迟到的旧根与重复推送不能污染历史，也不能把已收盘根改小。"""
    db = KlineStore(path=tmp_path / "kline.db")
    owner = FakeOwner(db=db)
    feed = ContractFeed(owner, "BTCUSDT", "15m")
    await feed.on_kline(kline_event("BTCUSDT", BASE, closed=True, price=100.0))
    await feed.on_kline(kline_event("BTCUSDT", BASE + STEP, closed=True, price=100.0))
    # 重复推送同一根（内容相同）→ 无变化。
    await feed.on_kline(kline_event("BTCUSDT", BASE, closed=True, price=100.0))
    # 迟到数据：时间戳早于已收到的最后一根。
    await feed.on_kline(kline_event("BTCUSDT", BASE - STEP, closed=True, price=100.0))
    assert sorted(feed.live) == [BASE - STEP, BASE, BASE + STEP]
    assert feed.live[BASE][4] == 100.5
    db.close()


# --------------------------------------------------------- 7. 多标的并发请求

@pytest.mark.asyncio
async def test_concurrent_symbols_do_not_cross_contaminate(tmp_path):
    """多标的并发取数：各自的数据独立，不串标。"""
    symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "NVDAUSDT"]
    prices = {"BTCUSDT": 100.0, "ETHUSDT": 200.0, "SOLUSDT": 300.0, "NVDAUSDT": 400.0}

    class MultiClient(FaultClient):
        """归档与 REST 都按标的返回不同价格，验证并发时不会串标。"""

        async def get(self, url, *, params=None, timeout=None):
            if "/fapi/v1/klines" in url:
                self.rest_calls.append(dict(params or {}))
                symbol = (params or {}).get("symbol", "")
                rows = kline_rows(BASE, 4, price=prices.get(symbol, 1.0))
                return FakeResponse(200, json_data=rows)
            # 归档 URL 里带标的：.../klines/{symbol}/15m/{symbol}-15m-{stamp}.zip
            match = re.search(r"/klines/([A-Za-z0-9]+)/", url)
            symbol = match.group(1) if match else ""
            name = url.rsplit("/", 1)[-1]
            day = re.search(r"(\d{4})-(\d{2})-(\d{2})\.zip$", name)
            if not day:
                return FakeResponse(200, content=_zip_bytes([]))
            stamp = f"{day.group(1)}-{day.group(2)}-{day.group(3)}"
            self.archive_calls.append(url)
            rows = kline_rows(day_start(stamp), 96, price=prices.get(symbol, 1.0))
            return FakeResponse(200, content=_zip_bytes(rows))

    client = MultiClient()
    db = KlineStore(path=tmp_path / "kline.db")
    queue = KlineRepairQueue(db, BinanceRateLimit(), backoff_base_s=0.0, backoff_max_s=0.0)
    klines = FuturesKlines(client, rest_fill=True, limiter=BinanceRateLimit(),
                           kline_db=db, repair=queue)
    results = await asyncio.gather(*(
        klines.history(symbol, "15m", FeedCache(), today=date(2026, 1, 5))
        for symbol in symbols
    ))
    probe_ts = day_start("2026-01-04")
    for symbol, history in zip(symbols, results):
        assert history, f"{symbol} 应有数据"
        close = history[probe_ts][4]
        assert close == prices[symbol] + 0.5, f"{symbol} 数据串了"
    db.close()


# ------------------------------------------- 8. 前端缓存与数据库一致性

@pytest.mark.asyncio
async def test_api_cache_and_database_stay_consistent(tmp_path, monkeypatch):
    """前端缓存命中返回的数据必须与本地库一致。"""
    from types import SimpleNamespace

    from app import main as main_module
    from app.config import DisplayItem
    from app.kline_cache import KlineCache

    db = KlineStore(path=tmp_path / "kline.db")
    rows = kline_rows(BASE, 30, drift=0.7)
    client = FaultClient(archive_rows=rows, rest_rows=rows)
    limiter = BinanceRateLimit()
    klines = FuturesKlines(client, rest_fill=True, limiter=limiter, kline_db=db)
    queue = KlineRepairQueue(db, limiter)

    item = DisplayItem("BTCUSDT.PERP", "BTC", "crypto", "binance_futures", "BTCUSDT")
    store = SimpleNamespace(config=SimpleNamespace(items={item.key: item}))
    monkeypatch.setattr(main_module.app.state, "store", store, raising=False)
    monkeypatch.setattr(main_module.app.state, "http", client, raising=False)
    monkeypatch.setattr(main_module.app.state, "kline_cache", KlineCache(), raising=False)
    monkeypatch.setattr(main_module.app.state, "binance_limiter", limiter, raising=False)
    monkeypatch.setattr(main_module.app.state, "binance_ban_until", 0, raising=False)
    monkeypatch.setattr(main_module.app.state, "contract_klines", klines, raising=False)
    monkeypatch.setattr(main_module.app.state, "contract_retry_at", 0, raising=False)
    monkeypatch.setattr(main_module.app.state, "kline_db", db, raising=False)
    monkeypatch.setattr(main_module.app.state, "kline_repair", queue, raising=False)

    resp = await main_module.api_klines(symbol="BTCUSDT", interval="15m", limit=30, spot=False)
    assert resp.status_code == 200
    first = main_module.json.loads(resp.body)
    db.flush()
    stored = db.load_bars("BTCUSDT", "15m")
    assert stored, "数据应已落库"
    for row in first:
        ts = int(row[0])
        assert ts in stored, "缓存里的每根都应能在库里找到"
        assert abs(stored[ts][4] - row[4]) < 1e-9

    # 第二次请求命中前端缓存，返回结果必须与第一次完全一致。
    resp2 = await main_module.api_klines(symbol="BTCUSDT", interval="15m", limit=30, spot=False)
    assert main_module.json.loads(resp2.body) == first
    db.close()


# ------------------------------------- 9. K 线修复后指标重新计算

@pytest.mark.asyncio
async def test_indicator_recomputes_after_gap_repair(tmp_path):
    """缺口补齐后，指标应基于完整数据重新计算（而不是停留在旧结果）。"""
    from app.indicators.engine import IndicatorEngine
    from app.indicators.types import Candle, SeriesIdentity
    from app.main import parse_indicator_names

    step = STEP

    def wave_rows(start_ts: int, count: int) -> list[list]:
        """带涨跌交替的价格序列（单调上涨会让 RSI 恒为 100，看不出差异）。"""
        rows = []
        for i in range(count):
            ts = start_ts + i * step
            px = 100.0 + (6.0 if i % 6 < 3 else -4.0)
            rows.append([ts, px, px + 1, px - 1, px + 0.5, 10.0,
                         ts + step - 1, 1000.0, 5, 4.0, 800.0, 0])
        return rows

    complete = wave_rows(BASE, 60)
    # 造一个缺口版本：去掉中间 5 根（涨跌节奏被打断）。
    gapped = complete[:30] + complete[35:]

    def to_candles(rows):
        return [Candle(ts=int(r[0]), open=float(r[1]), high=float(r[2]),
                       low=float(r[3]), close=float(r[4]), volume=float(r[5]))
                for r in rows]

    engine = IndicatorEngine()
    identity = SeriesIdentity(exchange="binance", market_type="crypto_perp",
                              instrument_id="BTCUSDT", timeframe="15m",
                              data_source="binance")
    spec_list = parse_indicator_names("ema:9,21|rsi:14")

    before = await asyncio.to_thread(engine.series, identity, spec_list,
                                     to_candles(gapped), step)
    after = await asyncio.to_thread(engine.series, identity, spec_list,
                                    to_candles(complete), step)

    # 缺口版本的末值与完整版本不同 → 引擎确实基于新数据重算。
    assert before["ema:9"].values[-1] != after["ema:9"].values[-1]
    assert before["rsi:14"].values[-1] != after["rsi:14"].values[-1]

    # 修复后完整性恢复为完整。
    report = analyze("BTCUSDT", "15m", complete)
    assert report.complete
    assert report.missing_count == 0


# --------------------------------------------------- 10. 完整性检测的边界防护

def test_integrity_ignores_pre_listing_gap():
    """上市前的空档不算缺口（避免为新上市合约生成无谓修复任务）。"""
    bars = kline_rows(BASE, 10)
    report = analyze("NEWUSDT", "15m", bars, listing_ts=BASE + 5 * STEP)
    assert report.missing_count == 0


def test_integrity_counts_gap_for_existing_listing():
    bars = kline_rows(BASE, 10)
    gapped = bars[:5] + bars[8:]   # 缺 5/6/7 三根
    report = analyze("OLDUSDT", "15m", gapped, listing_ts=BASE)
    assert report.missing_count == 3


def test_period_start_is_stable_across_sources():
    """归档模块与完整性检测的周期对齐必须一致。"""
    for offset in range(0, 8):
        ts = BASE + offset * DAY_MS
        for interval in ("15m", "1h", "1d", "1w", "1M", "1y"):
            assert period_start(ts, interval) == fk.period_start(ts, interval)


# ------------------------------------- 10. 部分成功拆分与队列容量恢复

@pytest.mark.asyncio
async def test_partial_repair_splits_remaining_gaps_until_complete(tmp_path):
    """执行器只补一部分时，队列不得标记 done，而要拆分剩余缺口继续修复。"""
    db = KlineStore(path=tmp_path / "kline.db")
    limiter = BinanceRateLimit()
    queue = KlineRepairQueue(db, limiter, poll_interval=0.01,
                                 backoff_base_s=0.0, backoff_max_s=0.0)
    calls: list[tuple[int, int]] = []

    async def fetcher(symbol, market, interval, start_ts, end_ts):
        calls.append((start_ts, end_ts))
        db.stage_bars(symbol, interval, kline_rows(start_ts, 1), source="rest",
                      market=market)
        db.flush()
        return True

    async def verifier(symbol, market, interval, start_ts, end_ts):
        return db.missing_in_range(symbol, interval, start_ts, end_ts, market=market)

    queue.set_fetcher(fetcher)
    queue.set_verifier(verifier)
    queue.enqueue("BTCUSDT", "15m", BASE, BASE + 3 * STEP, reason="integrity")
    await queue.start()
    for _ in range(100):
        if db.missing_in_range("BTCUSDT", "15m", BASE, BASE + 3 * STEP) == 0:
            break
        await asyncio.sleep(0.02)
    await queue.stop()
    assert db.missing_in_range("BTCUSDT", "15m", BASE, BASE + 3 * STEP) == 0
    assert queue.stats["partial"] >= 1
    assert len(calls) >= 2
    db.close()


@pytest.mark.asyncio
async def test_queue_full_recovers_after_capacity_freed(tmp_path):
    db = KlineStore(path=tmp_path / "kline.db", max_repair_tasks=1)
    limiter = BinanceRateLimit()
    queue = KlineRepairQueue(db, limiter, poll_interval=0.01,
                                 backoff_base_s=0.0, backoff_max_s=0.0)
    ok = {"n": 0}

    async def fetcher(symbol, market, interval, start_ts, end_ts):
        db.stage_bars(symbol, interval, kline_rows(start_ts, 3), source="rest",
                      market=market)
        db.flush()
        ok["n"] += 1
        return True

    queue.set_fetcher(fetcher)
    queue.set_verifier(lambda *args: _zero())
    assert queue.enqueue("BTCUSDT", "15m", BASE, BASE + 2 * STEP) is True
    # 容量已满：新任务被拒绝，但统计到 queue_full，不静默丢失。
    assert queue.enqueue("ETHUSDT", "15m", BASE, BASE + 2 * STEP) is False
    assert queue.stats["queue_full"] >= 1
    await queue.start()
    for _ in range(100):
        if db.repair_stats()["pending"] + db.repair_stats()["running"] == 0:
            break
        await asyncio.sleep(0.02)
    await queue.stop()
    # 容量释放后同一任务可以重新入队并执行。
    assert queue.enqueue("ETHUSDT", "15m", BASE, BASE + 2 * STEP) is True
    db.close()


async def _zero():
    return 0


# ------------------------------------------------ 11. WS 订阅上限与过期消息

@pytest.mark.asyncio
async def test_stale_ws_message_is_not_broadcast(tmp_path):
    class RecordingOwner(FakeOwner):
        def __init__(self, db):
            super().__init__(db=db)
            self.sent: list[int] = []

        async def on_kline_update(self, symbol, interval, row, closed, **kwargs):
            self.sent.append(int(row[0]))

    db = KlineStore(path=tmp_path / "kline.db")
    owner = RecordingOwner(db)
    feed = ContractFeed(owner, "BTCUSDT", "15m")
    await feed.on_kline(kline_event("BTCUSDT", BASE, closed=True, price=100.0))
    await feed.on_kline(kline_event("BTCUSDT", BASE + STEP, closed=True, price=100.0))
    # 迟到的更早一根：保留在内存供分析，但不得广播给图表。
    await feed.on_kline(kline_event("BTCUSDT", BASE - STEP, closed=True, price=50.0))
    assert BASE - STEP in feed.live
    assert BASE - STEP not in owner.sent
    assert BASE + STEP in owner.sent
    db.close()


@pytest.mark.asyncio
async def test_feed_cap_evicts_least_recently_used_subscription():
    class Conn:
        async def stop(self):
            return None

    class DummyFeed:
        def __init__(self, last_use):
            self.last_use = last_use
            self.task = None
            self.connection = Conn()

    klines = FuturesKlines(FaultClient())
    klines.max_active_feeds = 2
    klines.feeds[("OLD", "15m")] = DummyFeed(1.0)
    klines.feeds[("NEW", "15m")] = DummyFeed(9.0)
    await klines._enforce_feed_cap()
    assert ("OLD", "15m") not in klines.feeds
    assert ("NEW", "15m") in klines.feeds
    assert klines.feed_evictions == 1


# ------------------------------------------- 12. Spot 本地优先与 market 隔离

@pytest.mark.asyncio
async def test_spot_klines_use_local_first_and_stay_isolated(
        tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app import main as main_module
    from app.config import DisplayItem
    from app.kline_cache import KlineCache

    db = KlineStore(path=tmp_path / "kline.db")
    step = STEP
    now = int(time.time() * 1000)
    base = (now // step) * step
    rows = kline_rows(base - 39 * step, 40, price=250.0)

    class SpotClient:
        async def get(self, url, *, params=None, timeout=None):
            assert "/api/v3/klines" in url
            limit = int((params or {}).get("limit", 40))
            return FakeResponse(200, json_data=rows[-limit:])

    client = SpotClient()
    limiter = BinanceRateLimit()
    klines = FuturesKlines(client, rest_fill=True, limiter=limiter, kline_db=db)
    queue = KlineRepairQueue(db, limiter)

    item = DisplayItem("BTCUSDT", "BTC", "crypto", "binance_spot", "BTCUSDT")
    store = SimpleNamespace(config=SimpleNamespace(items={item.key: item}))
    monkeypatch.setattr(main_module.app.state, "store", store, raising=False)
    monkeypatch.setattr(main_module.app.state, "http", client, raising=False)
    monkeypatch.setattr(main_module.app.state, "kline_cache", KlineCache(), raising=False)
    monkeypatch.setattr(main_module.app.state, "binance_limiter", limiter, raising=False)
    monkeypatch.setattr(main_module.app.state, "binance_gateway", None, raising=False)
    monkeypatch.setattr(main_module.app.state, "binance_ban_until", 0, raising=False)
    monkeypatch.setattr(main_module.app.state, "contract_klines", klines, raising=False)
    monkeypatch.setattr(main_module.app.state, "contract_retry_at", 0, raising=False)
    monkeypatch.setattr(main_module.app.state, "kline_db", db, raising=False)
    monkeypatch.setattr(main_module.app.state, "kline_repair", queue, raising=False)

    resp = await main_module.api_klines(
        symbol="BTCUSDT", interval="15m", limit=40, spot=True)
    assert resp.status_code == 200
    assert resp.headers["x-tboard-kline-source"] == "spot"
    db.flush()
    spot = db.load_bars("BTCUSDT", "15m", market="spot")
    assert len(spot) == 40
    assert db.load_bars("BTCUSDT", "15m", market="futures") == {}

    # 不同 limit 走本地优先；Spot 命中不能用 Futures 数据。
    resp2 = await main_module.api_klines(
        symbol="BTCUSDT", interval="15m", limit=20, spot=True)
    assert resp2.status_code == 200
    assert resp2.headers["x-tboard-kline-source"] == "binance-spot-local"
    assert len(main_module.json.loads(resp2.body)) == 20
    db.close()


@pytest.mark.asyncio
async def test_partial_repair_without_progress_converges(tmp_path, monkeypatch):
    """上游对上市前区间永远返回空：给两次退避机会后应原地收敛，不得反复重试。"""
    monkeypatch.setattr("app.kline_repair.BACKOFF_BASE_S", 0.01)
    monkeypatch.setattr("app.kline_repair.BACKOFF_MAX_S", 0.02)
    db = KlineStore(path=tmp_path / "kline.db")
    queue = KlineRepairQueue(db, BinanceRateLimit(), poll_interval=0.01)
    calls: list[tuple[int, int]] = []

    async def fetcher(symbol, market, interval, start_ts, end_ts):
        calls.append((start_ts, end_ts))
        return True  # 取数成功，但该区间上游确实没有数据

    async def verifier(symbol, market, interval, start_ts, end_ts):
        return 1

    queue.set_fetcher(fetcher)
    queue.set_verifier(verifier)
    queue.enqueue("ANTUSDT", "1d", BASE, BASE + 30 * DAY_MS, reason="integrity")
    await queue.start()
    for _ in range(100):
        if db.repair_stats()["pending"] + db.repair_stats()["running"] == 0:
            break
        await asyncio.sleep(0.02)
    await queue.stop()
    stats = db.repair_stats()
    assert stats["pending"] == 0
    assert stats["running"] == 0
    # 2026-12-12 语义修正：这条路径是"上游本来就没有数据"，应记 skipped。
    # 以前记成 done，导致完成数虚高、缺口被静默吞掉。
    assert stats["skipped"] >= 1
    assert stats["done"] == 0
    # 最多两次（首次空响应可能是归档未发布），之后不再无限重试同一窗口
    assert 1 <= len(calls) <= 3
    rows = db.pending_repairs()
    assert rows == []
    db.close()
