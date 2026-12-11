"""选股器：在本地 K 线库上做横截面扫描。

## 为什么自己建

FP 的指标引擎是"单标的、逐根推进"的，适合看盘；选股器要的是
"一次算 98 个标的、按条件筛、按分数排"。两者共享同一套指标实现
（`warmup()` 批量跑），只是外面套一层横截面。

## 边界

- **只读**：只读 `KlineStore`，不写库、不发网络请求
- **不参与交易**：结果只用于选股/观察，不得用于触发下单
- 样本不足的标的直接跳过并计入 `skipped`，不拿半截数据凑排名
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

from ..indicators.engine import build_indicator
from ..indicators.types import Candle
from .volatility import Regime, regime, vol_cone

#: 至少这么多根才参与打分（RSI14 + ATR14 + 结构 left/right=5 都够用）
MIN_BARS = 60


def candles_from_rows(rows: Iterable[Sequence[Any]]) -> list[Candle]:
    """把 KlineStore 的行转成 Candle。

    行格式：[ts, open, high, low, close, volume, ...]（与库内一致）。
    缺列或非有限值直接跳过，不补 0。
    """
    out: list[Candle] = []
    for row in rows:
        try:
            ts, o, h, l, c = int(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[4])
            v = float(row[5]) if len(row) > 5 and row[5] is not None else 0.0
        except (TypeError, ValueError, IndexError):
            continue
        if not all(map(lambda x: x == x and abs(x) != float("inf"), (o, h, l, c))):
            continue
        if c <= 0:
            continue
        out.append(Candle(ts=ts, open=o, high=h, low=l, close=c, volume=v))
    out.sort(key=lambda x: x.ts)
    return out


def _last_event(series: Sequence[Optional[float]]) -> tuple[Optional[int], int]:
    """最近一次结构事件的 (方向, 距今根数)。方向 +1 上破 / -1 下破。"""
    for age, value in enumerate(reversed(series)):
        if value is not None:
            return int(value), age
    return None, -1


@dataclass
class Snapshot:
    """单标的快照。所有分位数字段都是 0–100。"""

    symbol: str
    ts: int
    price: float
    change_pct: float
    rsi: Optional[float]
    atr_pct: Optional[float]
    rvol: Optional[float]
    bb_width_pct: Optional[float]
    vol_pct_short: Optional[float]     # 短持有期波动百分位
    regime: Optional[Regime]
    bos: Optional[int]
    bos_age: int
    choch: Optional[int]
    choch_age: int
    score: float = 0.0

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "ts": self.ts,
            "price": self.price,
            "change_pct": round(self.change_pct, 2),
            "rsi": None if self.rsi is None else round(self.rsi, 1),
            "atr_pct": None if self.atr_pct is None else round(self.atr_pct, 3),
            "rvol": None if self.rvol is None else round(self.rvol, 2),
            "bb_width_pct": None if self.bb_width_pct is None else round(self.bb_width_pct, 1),
            "vol_pct_short": None if self.vol_pct_short is None else round(self.vol_pct_short, 1),
            "state": self.regime.state if self.regime else None,
            "regime_score": None if self.regime is None else round(self.regime.score, 1),
            "squeeze_bars": None if self.regime is None else self.regime.squeeze_bars,
            "bos": self.bos,
            "bos_age": self.bos_age,
            "choch": self.choch,
            "choch_age": self.choch_age,
            "score": round(self.score, 2),
        }


def snapshot(symbol: str, candles: Sequence[Candle], *,
             interval: str, lookback_bars: int = 24) -> Optional[Snapshot]:
    """算一个标的的快照。样本不足返回 None。"""
    if len(candles) < MIN_BARS:
        return None
    closes = [c.close for c in candles]
    last = candles[-1]

    rsi_series = build_indicator("rsi", {"period": 14}).warmup(candles)
    atr_series = build_indicator("atr_pct", {"period": 14}).warmup(candles)
    bos_series = build_indicator("bos", {"left": 5, "right": 5}).warmup(candles)
    choch_series = build_indicator("choch", {"left": 5, "right": 5}).warmup(candles)

    reg = regime(candles)
    cone = vol_cone(candles, interval=interval, horizons=(24,), lookback=300)
    vol_short = cone[0].percentile if cone else None

    ref = closes[-min(lookback_bars + 1, len(closes))]
    change_pct = (closes[-1] / ref - 1.0) * 100.0 if ref > 0 else 0.0

    bos_dir, bos_age = _last_event(bos_series)
    choch_dir, choch_age = _last_event(choch_series)

    rsi_last = next((v for v in reversed(rsi_series) if v is not None), None)
    atr_last = next((v for v in reversed(atr_series) if v is not None), None)

    # 打分口径是"找机会"而不是"找强势"：越压缩（准备变盘）分越高，
    # 波动百分位越低（相对自己历史上不吵）分越高，放量越明显分越高。
    # 三者按权重归一，缺项自动降权，不做"缺失填 0"。
    parts: list[tuple[float, float]] = []
    if reg is not None:
        parts.append((100.0 - reg.score, 0.5))
        parts.append((min(100.0, reg.rvol_pct), 0.2))
    if vol_short is not None:
        parts.append((100.0 - vol_short, 0.3))
    if parts:
        weight = sum(w for _, w in parts)
        score = sum(v * w for v, w in parts) / weight
    else:
        score = 0.0
    score = min(100.0, max(0.0, score))

    return Snapshot(
        symbol=symbol,
        ts=last.ts,
        price=last.close,
        change_pct=change_pct,
        rsi=rsi_last,
        atr_pct=atr_last,
        rvol=reg.rvol if reg else None,
        bb_width_pct=reg.bb_width_pct if reg else None,
        vol_pct_short=vol_short,
        regime=reg,
        bos=bos_dir,
        bos_age=bos_age,
        choch=choch_dir,
        choch_age=choch_age,
        score=score,
    )


@dataclass
class Filters:
    """筛选条件。None = 不限。"""

    rsi_min: Optional[float] = None
    rsi_max: Optional[float] = None
    atr_pct_min: Optional[float] = None
    atr_pct_max: Optional[float] = None
    rvol_min: Optional[float] = None
    change_pct_min: Optional[float] = None
    change_pct_max: Optional[float] = None
    states: tuple[str, ...] = ()
    min_score: Optional[float] = None
    sort: str = "score"          # score / change_pct / rvol / atr_pct
    limit: int = 30

    def match(self, row: Snapshot) -> bool:
        def _ge(value, bound):
            return bound is None or (value is not None and value >= bound)

        def _le(value, bound):
            return bound is None or (value is not None and value <= bound)

        if not _ge(row.rsi, self.rsi_min) or not _le(row.rsi, self.rsi_max):
            return False
        if not _ge(row.atr_pct, self.atr_pct_min) or not _le(row.atr_pct, self.atr_pct_max):
            return False
        if not _ge(row.rvol, self.rvol_min):
            return False
        if not _ge(row.change_pct, self.change_pct_min) or not _le(row.change_pct, self.change_pct_max):
            return False
        if not _ge(row.score, self.min_score):
            return False
        if self.states:
            state = row.regime.state if row.regime else None
            if state not in self.states:
                return False
        return True


_SORT_KEYS = {
    "score": lambda r: r.score,
    "change_pct": lambda r: r.change_pct,
    "rvol": lambda r: r.rvol or 0.0,
    "atr_pct": lambda r: r.atr_pct or 0.0,
    "symbol": lambda r: r.symbol,
}


def scan(store: Any, *, market: str = "futures", interval: str = "15m",
         symbols: Optional[Sequence[str]] = None,
         filters: Optional[Filters] = None,
         lookback_bars: int = 24, max_bars: int = 1200) -> dict:
    """扫描一个市场的全部（或指定）标的。只读，不写库。

    `max_bars` 是**工作窗口**，不是数据覆盖：指标最长回看 400 根（波动锥），
    再多算对结果没有影响，却要付 O(n) 的代价。实测 BTC 有 2 万根 15m，
    不截窗口时扫 98 个标的要 26 秒；截到 1200 根后 2 秒级。
    """
    filters = filters or Filters()
    universe = list(symbols) if symbols else store.list_symbols(market=market)
    rows: list[Snapshot] = []
    skipped = 0
    for symbol in universe:
        # 直接向库要最近 N 根（SQL LIMIT），不要"全读进来再截断"
        bar_map = store.load_bars(symbol, interval, market=market,
                                  last_n=max_bars or None)
        candles = candles_from_rows(bar_map.values())
        snap = snapshot(symbol, candles, interval=interval, lookback_bars=lookback_bars)
        if snap is None:
            skipped += 1
            continue
        if filters.match(snap):
            rows.append(snap)

    key = _SORT_KEYS.get(filters.sort, _SORT_KEYS["score"])
    rows.sort(key=key, reverse=filters.sort != "symbol")
    limit = max(1, min(int(filters.limit or 30), 200))
    return {
        "market": market,
        "interval": interval,
        "universe": len(universe),
        "matched": len(rows),
        "skipped": skipped,
        "rows": [r.to_dict() for r in rows[:limit]],
        "filters": {
            "rsi_min": filters.rsi_min, "rsi_max": filters.rsi_max,
            "atr_pct_min": filters.atr_pct_min, "atr_pct_max": filters.atr_pct_max,
            "rvol_min": filters.rvol_min,
            "change_pct_min": filters.change_pct_min,
            "change_pct_max": filters.change_pct_max,
            "states": list(filters.states), "min_score": filters.min_score,
            "sort": filters.sort, "limit": limit,
        },
        "note": "只读扫描本地区块链 K 线库；仅供观察，不用于触发交易",
    }
