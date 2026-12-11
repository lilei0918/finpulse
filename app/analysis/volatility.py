"""波动锥与状态雷达（自建，只读本地 K 线库）。

## 两个不同的问题

- **波动锥**回答："现在的波动，相对它自己的历史，偏大还是偏小？"
- **状态雷达**回答："现在是压缩（变盘前夜）还是扩张（趋势进行中）？"

## 为什么用百分位而不是绝对值

BTC 的 0.40 和某个小币的 0.40 完全不是一回事。跨标的比绝对值没有意义，
**同一标的与自己的历史比**才有。所有输出都是分位数（0–100），
因此年化因子只影响绝对值展示，不影响百分位判断。

## 口径

- 对数收益率 `ln(c_t / c_{t-1})`，零价/负价直接跳过（不伪造）
- 已实现波动 = 滚动窗口内对数收益率的总体标准差 × √bars_per_year
- 样本不足直接返回空，**不拿半截窗口凑一个数出来**
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import pstdev
from typing import Optional, Sequence

from ..indicators.types import Candle

#: 各周期一年有多少根（24/7 市场）。股票类周期数不同，但百分位不受影响。
BARS_PER_YEAR = {
    "1m": 525_600, "3m": 175_200, "5m": 105_120, "15m": 35_040,
    "30m": 17_520, "1h": 8_760, "2h": 4_380, "4h": 2_190,
    "6h": 1_460, "8h": 1_095, "12h": 730, "1d": 365, "3d": 121.7,
    "1w": 52.1,
}


def bars_per_year(interval: str) -> float:
    return float(BARS_PER_YEAR.get(interval, 35_040))


def log_returns(closes: Sequence[float]) -> list[float]:
    """对数收益率序列。非正价格跳过（不写 0 占位，避免污染方差）。"""
    out: list[float] = []
    for prev, cur in zip(closes, closes[1:]):
        if prev > 0 and cur > 0:
            out.append(math.log(cur / prev))
    return out


def _rolling_std_series(xs: Sequence[float], window: int) -> list[float]:
    """滚动标准差（前缀和，O(n)）。返回长度 = len(xs) - window + 1。"""
    n = len(xs)
    if window <= 0 or n < window:
        return []
    pre = [0.0] * (n + 1)
    pre2 = [0.0] * (n + 1)
    for i, x in enumerate(xs):
        pre[i + 1] = pre[i] + x
        pre2[i + 1] = pre2[i] + x * x
    out: list[float] = []
    for end in range(window, n + 1):
        total = pre[end] - pre[end - window]
        total2 = pre2[end] - pre2[end - window]
        mean = total / window
        var = total2 / window - mean * mean
        out.append(math.sqrt(var) if var > 0 else 0.0)
    return out


def percentile_rank(sorted_values: Sequence[float], value: float) -> float:
    """value 在已排序样本中的百分位（0–100，中位法）。"""
    n = len(sorted_values)
    if n == 0:
        return 50.0
    below = sum(1 for v in sorted_values if v < value)
    equal = sum(1 for v in sorted_values if v == value)
    return (below + 0.5 * equal) / n * 100.0


def quantile(sorted_values: Sequence[float], q: float) -> float:
    """线性插值分位数。sorted_values 必须已排序。"""
    n = len(sorted_values)
    if n == 0:
        return 0.0
    if n == 1:
        return sorted_values[0]
    pos = (n - 1) * max(0.0, min(1.0, q))
    low = math.floor(pos)
    high = math.ceil(pos)
    if low == high:
        return sorted_values[low]
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (pos - low)


@dataclass(frozen=True)
class ConeBand:
    """某个持有期（horizon 根）的波动锥。"""

    horizon: int
    current: float
    p10: float
    p25: float
    p50: float
    p75: float
    p90: float
    percentile: float

    def to_dict(self) -> dict:
        return {
            "horizon": self.horizon,
            "current": round(self.current, 4),
            "p10": round(self.p10, 4), "p25": round(self.p25, 4),
            "p50": round(self.p50, 4), "p75": round(self.p75, 4),
            "p90": round(self.p90, 4),
            "percentile": round(self.percentile, 1),
        }


def vol_cone(candles: Sequence[Candle], *, interval: str,
             horizons: tuple[int, ...] = (12, 24, 48, 96),
             lookback: int = 400, min_samples: int = 60) -> list[ConeBand]:
    """计算多持有期的波动锥。

    样本不足的持有期**整条不返回**，不用半截窗口凑数。
    """
    closes = [c.close for c in candles]
    rets = log_returns(closes)
    if not rets:
        return []
    ann = math.sqrt(bars_per_year(interval))
    bands: list[ConeBand] = []
    for horizon in horizons:
        std_series = _rolling_std_series(rets, horizon)
        if not std_series:
            continue
        hist = std_series[-lookback:]
        if len(hist) < min_samples:
            continue
        current = std_series[-1] * ann
        scaled = sorted(v * ann for v in hist)
        bands.append(ConeBand(
            horizon=horizon,
            current=current,
            p10=quantile(scaled, 0.10),
            p25=quantile(scaled, 0.25),
            p50=quantile(scaled, 0.50),
            p75=quantile(scaled, 0.75),
            p90=quantile(scaled, 0.90),
            percentile=percentile_rank(scaled, current),
        ))
    return bands


@dataclass(frozen=True)
class Regime:
    """波动状态。

    `score` 只由**价格波动**（布林宽度 + ATR%）的百分位构成，越低越压缩；
    `rvol`/`rvol_pct` 是独立的"放量确认"，不参与判定 —— 否则持续放量会把
    真正的扩张稀释掉。
    """

    state: str            # SQUEEZE / NORMAL / EXPANSION
    score: float          # 三个分位数的均值（0–100）
    bb_width: float       # 布林带宽度占价格百分比
    bb_width_pct: float
    atr_pct: float        # ATR / 收盘价 × 100
    atr_pct_pct: float
    rvol: float           # 成交量 / 20 根均量
    rvol_pct: float
    squeeze_bars: int     # 连续处于压缩区的根数（"变盘前夜"已持续多久）

    def to_dict(self) -> dict:
        return {
            "state": self.state,
            "score": round(self.score, 1),
            "bb_width": round(self.bb_width, 3),
            "bb_width_pct": round(self.bb_width_pct, 1),
            "atr_pct": round(self.atr_pct, 3),
            "atr_pct_pct": round(self.atr_pct_pct, 1),
            "rvol": round(self.rvol, 2),
            "rvol_pct": round(self.rvol_pct, 1),
            "squeeze_bars": self.squeeze_bars,
        }


def _sma(values: Sequence[float], window: int) -> list[float]:
    n = len(values)
    if n < window:
        return []
    total = sum(values[:window])
    out = [total / window]
    for i in range(window, n):
        total += values[i] - values[i - window]
        out.append(total / window)
    return out


def _atr_pct_series(candles: Sequence[Candle], period: int = 14) -> list[float]:
    """ATR/收盘价×100 序列，**Wilder 平滑**，与 indicators/volatility 同口径。

    曾经这里用 TR 的简单均值，结果同一个标的在"状态雷达"和"快照"里
    给出两个不同的 atr_pct（0.375 vs 0.416），接口自相矛盾。
    指标引擎的口径是野生平滑，这里必须跟着。
    """
    if len(candles) < period + 1:
        return []
    trs: list[float] = []
    prev_close: Optional[float] = None
    for candle in candles:
        if prev_close is None:
            tr = candle.high - candle.low
        else:
            tr = max(candle.high - candle.low,
                     abs(candle.high - prev_close),
                     abs(candle.low - prev_close))
        trs.append(tr)
        prev_close = candle.close

    out: list[float] = []
    # 种子：前 period 个 TR 的算术平均
    atr = sum(trs[:period]) / period
    close0 = candles[period - 1].close
    out.append(atr / close0 * 100.0 if close0 > 0 else 0.0)
    for i in range(period, len(trs)):
        atr = (atr * (period - 1) + trs[i]) / period
        close = candles[i].close
        out.append(atr / close * 100.0 if close > 0 else 0.0)
    return out


def regime(candles: Sequence[Candle], *, lookback: int = 200,
           bb_period: int = 20, vol_period: int = 20,
           min_samples: int = 60) -> Optional[Regime]:
    """波动状态雷达。样本不足返回 None（不猜）。"""
    if len(candles) < max(bb_period, vol_period) + min_samples:
        return None
    closes = [c.close for c in candles]
    volumes = [c.volume for c in candles]

    # 1) 布林带宽度（占价格百分比）
    sma = _sma(closes, bb_period)
    if len(sma) < 10:
        return None
    std_series = _rolling_std_series(closes, bb_period)
    width_series = [
        (4.0 * std / mean * 100.0) if mean > 0 else 0.0
        for std, mean in zip(std_series, sma)
    ]

    # 2) ATR%
    atr_series = _atr_pct_series(candles)

    # 3) 相对成交量
    vol_ma = _sma(volumes, vol_period)
    if not vol_ma:
        return None
    rvol_series = [
        (v / m) if m > 0 else 0.0
        for v, m in zip(volumes[vol_period - 1:], vol_ma)
    ]

    def _pct(series: list[float]) -> float:
        hist = sorted(series[-lookback:])
        return percentile_rank(hist, series[-1])

    if not width_series or not atr_series or not rvol_series:
        return None

    bb_pct = _pct(width_series)
    atr_pct_rank = _pct(atr_series)
    rvol_pct = _pct(rvol_series)

    # 状态只看**价格波动**（布林宽度 + ATR%）。成交量不参与判定，只做确认：
    # 放量持续一段时间后 rvol 会回归 1.0，把它平均进来会把明显的扩张
    # 稀释成 NORMAL（实测 bb 74.8 / atr 76.5 被 rvol 46.8 拉到综合 66.1）。
    score = (bb_pct + atr_pct_rank) / 2.0

    if score <= 25:
        state = "SQUEEZE"
    elif score >= 75:
        state = "EXPANSION"
    else:
        state = "NORMAL"

    # 连续压缩根数：以 bb 宽度的 25 分位为阈值回溯
    hist_w = sorted(width_series[-lookback:])
    threshold = quantile(hist_w, 0.25)
    squeeze_bars = 0
    for value in reversed(width_series):
        if value <= threshold:
            squeeze_bars += 1
        else:
            break

    return Regime(
        state=state,
        score=score,
        bb_width=width_series[-1],
        bb_width_pct=bb_pct,
        atr_pct=atr_series[-1],
        atr_pct_pct=atr_pct_rank,
        rvol=rvol_series[-1],
        rvol_pct=rvol_pct,
        squeeze_bars=squeeze_bars,
    )


def realized_vol(candles: Sequence[Candle], *, interval: str,
                 window: int) -> Optional[float]:
    """单窗口年化已实现波动（给外部直接调用）。"""
    closes = [c.close for c in candles]
    rets = log_returns(closes)
    if len(rets) < window:
        return None
    return pstdev(rets[-window:]) * math.sqrt(bars_per_year(interval))
