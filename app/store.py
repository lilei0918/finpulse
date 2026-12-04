"""内存快照存储 + 新鲜度判断。

- 线程安全：外部推送回调可能在独立线程触发，用 Lock 保护。
- 合并：价格类字段与附加指标分频率更新，None 表示"本批未更新"。
- 新鲜度：基于 ts_recv（最近一次"价格"更新的本机时间）与市场阈值，
  超时置 quality=stale 并给出延迟秒数；休市(closed)不算 stale。
- 派生：加密永续基差 = 永续标记价 − 现货价（两个 tick 都在时计算）。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from .config import METRIC_FRESHNESS_MS, MARKET_FRESHNESS_MS, AppConfig
from .models import (
    QUALITY_REALTIME,
    SESSION_247,
    SESSION_CLOSED,
    SourceStatus,
    Tick,
)

log = logging.getLogger(__name__)

_PRICE_FIELDS = ("price", "change_pct", "bid", "ask", "volume")

# 五分钟涨跌幅的历史采样间隔。BTC/ETH 的 aggTrade 每秒数百笔，逐笔入历史会让
# 单个标的的 6 分钟窗口涨到十几万条（内存 + 清理开销都白付）；1 秒一个样本
# 对「5 分钟涨跌幅」没有可见差异，基准点容差本来就是 ±30 秒。
_PRICE_SAMPLE_MIN_MS = 1_000

# 低优先级源（OKX）只有在高优先级源（Binance）静默超过该时长后才能接管，
# 避免两个源同时在线时逐笔互相覆盖造成价格跳动。
TAKEOVER_GRACE_MS = 5_000

# 默认优先级：数字越小越优先。币安是主源，OKX 只在币安静默时补位。
DEFAULT_SOURCE_RANK = {
    "binance_futures": 0,
    "binance_spot": 0,
    "binance_tradifi": 0,
    "okx": 1,
}


def now_ms() -> int:
    return int(time.time() * 1000)


class SnapshotStore:
    def __init__(self, config: AppConfig):
        self.config = config
        self._lock = threading.Lock()
        self._ticks: dict[str, Tick] = {}
        self._sources: dict[str, SourceStatus] = {}
        # 五分钟历史用 list + 头/基准下标，而不是每笔都从队首扫描。
        self._price_history: dict[str, list[tuple[int, float]]] = {}
        self._price_head: dict[str, int] = {}
        self._price_base_index: dict[str, int] = {}
        self._price_last_ts: dict[str, int] = {}
        # 当前尾部样本的“桶起点”：同一个桶内只保留最新一笔（见 _update_five_minute）。
        self._price_sample_ts: dict[str, int] = {}
        # 时钟回拨会让历史不再按时间单调；此后必须和旧实现一样逐笔扫描。
        self._price_unsorted: dict[str, bool] = {}
        # 数据源优先级（币安主源 / OKX 备用），由 failover 控制器调整。
        self._source_rank: dict[str, int] = dict(DEFAULT_SOURCE_RANK)
        # 当前加密行情来源状态，随快照下发给前端顶栏。
        self.crypto_mode: dict[str, Any] = {
            "mode": "auto", "active": "binance", "reason": "", "since": 0,
        }
        self._version = 0

    # ---------------- 写入（线程安全）----------------

    def update_tick(self, tick: Tick) -> None:
        now = now_ms()
        # 内联字段判断：这里每秒执行上千次，生成器 + getattr 的开销不可忽略。
        has_price = (
            tick.price is not None
            or tick.change_pct is not None
            or tick.bid is not None
            or tick.ask is not None
            or tick.volume is not None
        )
        with self._lock:
            cur = self._ticks.get(tick.key)
            if cur is None:
                cur = Tick(
                    key=tick.key,
                    source=tick.source,
                    symbol=tick.symbol,
                    market=tick.market,
                    quality=tick.quality or QUALITY_REALTIME,
                    session=tick.session or SESSION_247,
                )
                self._ticks[tick.key] = cur
            elif has_price and tick.source != cur.source and not self._may_take_over(cur, tick, now):
                # 币安仍在正常推价时，OKX 的轮询结果不能覆盖它。
                return

            for f in _PRICE_FIELDS:
                v = getattr(tick, f)
                if v is not None:
                    setattr(cur, f, v)
            if tick.session is not None:
                cur.session = tick.session
            if tick.quality is not None:
                cur.quality = tick.quality
            if tick.extra:
                cur.extra.update(tick.extra)
            if has_price:
                # 记下"这一笔实际来自哪个源"，快照的 data_status 才会查对状态。
                cur.source = tick.source
                ts = now
                cur.ts_recv = ts
                if tick.ts_exchange is not None:
                    cur.ts_exchange = tick.ts_exchange
                self._update_five_minute(cur, ts)
            self._version += 1

    def _may_take_over(self, cur: Tick, tick: Tick, now: int) -> bool:
        """判断低优先级源能否接管当前标的。

        - 优先级更高（数字更小）→ 立即接管，币安一恢复就立刻切回。
        - 优先级更低 → 只有当现有快照已经静默超过 TAKEOVER_GRACE_MS 才允许。
        """
        cur_rank = self._source_rank.get(cur.source, 100)
        new_rank = self._source_rank.get(tick.source, 100)
        if new_rank <= cur_rank:
            return True
        if not cur.ts_recv:
            return True
        return now - cur.ts_recv >= TAKEOVER_GRACE_MS

    def set_source_rank(self, ranks: dict[str, int]) -> None:
        with self._lock:
            self._source_rank = dict(ranks)

    def set_crypto_mode(self, mode: str, active: str, reason: str, since: int) -> None:
        """只在真正变化时推进版本，避免空闲时每秒触发一次快照推送。"""
        state = {"mode": mode, "active": active, "reason": reason, "since": since}
        with self._lock:
            if state != self.crypto_mode:
                self.crypto_mode = state
                self._version += 1

    def _update_five_minute(self, tick: Tick, ts: int) -> None:
        """维护最近 6 分钟价格，算出稳定的 5m 涨跌幅。

        放到后端做，页面刷新/重启窗口后不必重新等 5 分钟。

        历史按时间单调追加；头和五分钟基准各用一个下标单向推进，单笔更新
        摊销 O(1)。一旦系统时钟回拨导致乱序，后续退回线性扫描，行为和旧实现一致。
        """
        price = tick.price
        if price is None or price <= 0:
            return
        hist = self._price_history.get(tick.key)
        if hist is None:
            hist = self._price_history[tick.key] = []
        last_ts = self._price_last_ts.get(tick.key)
        if last_ts is not None and ts < last_ts:
            # 一次回拨之后队列不再有序，下标推进不再成立。
            self._price_unsorted[tick.key] = True
        bucket_ts = self._price_sample_ts.get(tick.key)
        if (bucket_ts is not None and 0 <= ts - bucket_ts < _PRICE_SAMPLE_MIN_MS
                and hist and hist[-1][0] == last_ts):
            # 同一个采样桶内只刷新最新一笔，不再追加：
            # 否则高频品种（BTC 每秒数百笔）的 6 分钟历史会膨胀到十几万条。
            hist[-1] = (ts, float(price))
        else:
            hist.append((ts, float(price)))
            self._price_sample_ts[tick.key] = ts

        # 保留 6 分钟，既够找 5 分钟基准，又不会无限增长。
        cutoff = ts - 360_000
        head = self._price_head.get(tick.key, 0)
        while head < len(hist) and hist[head][0] < cutoff:
            head += 1

        five_ago = ts - 300_000
        base_i = self._price_base_index.get(tick.key, head)
        if self._price_unsorted.get(tick.key):
            # 与旧实现逐笔一致：从队首找到第一个 > five_ago 的样本即停止。
            base_i = head
            found = -1
            i = head
            while i < len(hist):
                if hist[i][0] <= five_ago:
                    found = i
                else:
                    break
                i += 1
            if found >= 0:
                base_i = found
        else:
            if base_i < head:
                base_i = head
            if base_i >= len(hist):
                base_i = len(hist) - 1
            while base_i + 1 < len(hist) and hist[base_i + 1][0] <= five_ago:
                base_i += 1
        self._price_base_index[tick.key] = base_i
        self._price_last_ts[tick.key] = ts

        # 旧值保留给既有调用方；新增 valid 标记说明本次是否真的找到五分钟基准。
        # change_5m 可能是上一次有效的缓存值，热力图等实时口径必须看 valid。
        five_minute_valid = False
        if base_i < len(hist):
            base_ts, base_price = hist[base_i]
            if base_ts <= five_ago and 300_000 <= ts - base_ts <= 330_000 and base_price > 0:
                tick.extra["change_5m"] = (float(price) / base_price - 1) * 100
                five_minute_valid = True
        tick.extra["change_5m_valid"] = five_minute_valid

        # 低频时 head 也可能缓慢增长；按已淘汰比例/剩余规模做摊销压缩。
        if head > 256 and (head * 2 > len(hist) or len(hist) - head < 512):
            del hist[:head]
            base_i = max(0, base_i - head)
            self._price_base_index[tick.key] = base_i
            head = 0
        self._price_head[tick.key] = head

    def update_status(self, status: SourceStatus) -> None:
        with self._lock:
            self._sources[status.name] = status
            self._version += 1

    @property
    def version(self) -> int:
        return self._version

    # ---------------- 动态自选 ----------------

    def register_item(self, item, group_id: str = "user:watchlist") -> None:
        with self._lock:
            self.config.items[item.key] = item
            for g in self.config.groups:
                if g.id == group_id and item.key not in g.keys:
                    g.keys.append(item.key)
                    break
            self._version += 1

    def register_watch_ref(self, key: str, group_id: str = "user:watchlist") -> bool:
        """把已有的内置 key 加入自选分组（不创建/不订阅新标的）。"""
        with self._lock:
            if key not in self.config.items:
                return False
            for g in self.config.groups:
                if g.id == group_id:
                    if key not in g.keys:
                        g.keys.append(key)
                        self._version += 1
                    return True
        return False

    def unregister_watch_ref(self, key: str, group_id: str = "user:watchlist") -> None:
        with self._lock:
            for g in self.config.groups:
                if g.id == group_id and key in g.keys:
                    g.keys.remove(key)
                    self._version += 1
                    break

    def is_watchlisted(self, key: str, group_id: str = "user:watchlist") -> bool:
        for g in self.config.groups:
            if g.id == group_id:
                return key in g.keys
        return False

    def set_watch_order(self, keys: list[str], group_id: str = "user:watchlist") -> None:
        with self._lock:
            for g in self.config.groups:
                if g.id != group_id:
                    continue
                wanted = [k for k in keys if k in g.keys]
                rest = [k for k in g.keys if k not in wanted]
                g.keys = wanted + rest
                self._version += 1
                break

    def remove_item(self, key: str) -> None:
        with self._lock:
            self.config.items.pop(key, None)
            for g in self.config.groups:
                if key in g.keys:
                    g.keys.remove(key)
            self._ticks.pop(key, None)
            self._version += 1

    def get_tick(self, key: str) -> Tick | None:
        with self._lock:
            return self._ticks.get(key)

    def prices(self) -> dict[str, tuple[float, bool, bool]]:
        """轻量读取：key → (price, stale, source_online)。

        提醒引擎每秒都要读一次价格；`snapshot()` 会深拷贝全部标的、重算基差再转
        dict，在这里是纯浪费。这里只做属性读取和阈值比较，不复制 extra。
        """
        now = now_ms()
        out: dict[str, tuple[float, bool, bool]] = {}
        with self._lock:
            for key, t in self._ticks.items():
                if t.price is None or not t.ts_recv:
                    continue
                status = self._sources.get(t.source)
                online = True if status is None else bool(getattr(status, "connected", True))
                closed = t.session == SESSION_CLOSED
                stale = False
                if not closed and online:
                    stale = (now - t.ts_recv) > self._threshold_ms(t.market, t.session)
                out[key] = (float(t.price), stale, online)
        return out

    def has_symbol(self, source: str, symbol: str) -> bool:
        return any(
            it.source == source and it.symbol == symbol
            for it in self.config.items.values()
        )

    # ---------------- 读取（生成快照）----------------

    def _annotate_metric_ages(self, extra: dict, now: int) -> None:
        for prefix, threshold in METRIC_FRESHNESS_MS.items():
            ts = extra.get(f"{prefix}_ts")
            if not ts:
                continue
            age = now - int(ts)
            extra[f"{prefix}_age_ms"] = age
            extra[f"{prefix}_stale"] = age > threshold

    def _compute_basis(self, ticks: dict[str, Tick], now: int) -> None:
        """为加密永续计算基差（需要同 symbol 的现货 tick）。"""
        spot_by_symbol: dict[str, Tick] = {}
        for key, t in ticks.items():
            if key.endswith(".SPOT") and t.price is not None:
                spot_by_symbol[t.symbol] = t
        for key, t in ticks.items():
            if t.market != "crypto" or key.endswith(".SPOT"):
                continue
            spot = spot_by_symbol.get(t.symbol)
            mark = t.extra.get("mark_price")
            if spot is None or mark is None or spot.price in (None, 0):
                continue
            basis = float(mark) - float(spot.price)
            basis_pct = basis / float(spot.price) * 100.0
            mark_ts = t.extra.get("mark_ts") or t.ts_recv
            basis_ts = min(int(mark_ts), int(spot.ts_recv))
            t.extra["basis"] = round(basis, 6)
            t.extra["basis_pct"] = round(basis_pct, 6)
            t.extra["basis_ts"] = basis_ts

    @staticmethod
    def _threshold_ms(market: str, session: str) -> int:
        # 盘前/盘后/夜盘成交稀疏，"无新成交"不等于"数据过期"，放宽阈值
        if session in ("pre", "post", "overnight"):
            return 30_000
        return MARKET_FRESHNESS_MS.get(market, 5000)

    def snapshot(self) -> dict[str, Any]:
        now = now_ms()
        with self._lock:
            # 浅拷贝 tick 列表，派生计算直接改副本的 extra
            ticks = {
                k: Tick(
                    key=t.key, source=t.source, symbol=t.symbol, market=t.market,
                    price=t.price, change_pct=t.change_pct, bid=t.bid, ask=t.ask,
                    volume=t.volume, session=t.session, quality=t.quality,
                    ts_exchange=t.ts_exchange, ts_recv=t.ts_recv,
                    extra=dict(t.extra),
                )
                for k, t in self._ticks.items()
            }
            sources = {k: v.to_dict() for k, v in self._sources.items()}
            crypto_mode = dict(self.crypto_mode)

        self._compute_basis(ticks, now)

        out_ticks: dict[str, dict] = {}
        for key, t in ticks.items():
            item = self.config.items.get(key)
            d = t.to_dict()
            d["label"] = item.label if item else key
            d["proxy_of"] = item.proxy_of if item else None
            d["hidden"] = bool(item.hidden) if item else False

            threshold = self._threshold_ms(t.market, t.session)
            age = (now - t.ts_recv) if t.ts_recv else None
            source_status = sources.get(t.source) or {}
            source_online = bool(source_status.get("connected", True))
            d["age_ms"] = age
            closed = t.session == SESSION_CLOSED
            if closed:
                d["stale"] = False
                data_status = "closed" if t.price is not None else "no_data"
            elif not source_online:
                d["stale"] = False
                data_status = "source_offline"
            elif t.price is None or age is None:
                d["stale"] = False
                data_status = "no_data"
            elif age > threshold:
                d["stale"] = True
                d["quality"] = "stale"
                d["stale_secs"] = round(age / 1000.0, 1)
                data_status = "delayed"
            else:
                d["stale"] = False
                data_status = "live"
            d["data_status"] = data_status

            self._annotate_metric_ages(d["extra"], now)
            out_ticks[key] = d

        return {
            "type": "snapshot",
            "server_ts": now,
            "version": self._version,
            "sources": sources,
            "crypto_mode": crypto_mode,
            "ticks": out_ticks,
        }

    def meta(self) -> dict[str, Any]:
        """静态元数据：分组、配色、展示项来源标签。"""
        from .config import MARKET_FRESHNESS_MS, MARKET_UP_COLOR, METRIC_FRESHNESS_MS

        with self._lock:
            groups = [
                {
                    "id": g.id,
                    "title": g.title,
                    "market": g.market,
                    "keys": list(g.keys),
                    "up_color": g.up_color,
                    "prominent": g.prominent,
                }
                for g in self.config.groups
            ]
            items = {
                k: {
                    "label": v.label,
                    "market": v.market,
                    "symbol": v.symbol,
                    "source": v.source,
                    "quality": v.quality,
                    "proxy_of": v.proxy_of,
                    "hidden": v.hidden,
                    "suffix": v.suffix,
                    "tag": v.tag,
                }
                for k, v in self.config.items.items()
            }
        return {
            "type": "meta",
            "groups": groups,
            "items": items,
            "freshness_ms": MARKET_FRESHNESS_MS,
            "metric_freshness_ms": METRIC_FRESHNESS_MS,
            "up_color": MARKET_UP_COLOR,
        }
