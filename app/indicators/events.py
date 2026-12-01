"""指标事件引擎。

根据指标序列、K 线和衍生品数据检测预设事件，支持去重与冷却。
事件不代表买卖信号，仅表示观察条件满足。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Optional

from .types import QUALITY_OK, QUALITY_PARTIAL, Candle, SeriesResult


@dataclass(frozen=True)
class IndicatorEvent:
    """一次指标事件。"""

    id: str
    symbol: str
    interval: str
    event_type: str
    direction: str
    ts: int
    confirmed_ts: int
    trigger_value: Optional[float]
    condition: str
    source: str
    version: int = 1
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "symbol": self.symbol,
            "interval": self.interval,
            "event_type": self.event_type,
            "direction": self.direction,
            "ts": self.ts,
            "confirmed_ts": self.confirmed_ts,
            "trigger_value": self.trigger_value,
            "condition": self.condition,
            "source": self.source,
            "version": self.version,
            "metadata": dict(self.metadata),
        }


class EventEngine:
    """事件检测与去重。

    冷却以 K 线根数计，乘以 interval_ms 得到实际毫秒。
    """

    DEFAULT_COOLDOWN_BARS = 5
    COOLDOWN_BARS: dict[str, int] = {
        "EMA_CROSS_UP": 5,
        "EMA_CROSS_DOWN": 5,
        "EMA_BULLISH_ALIGNMENT": 10,
        "EMA_BEARISH_ALIGNMENT": 10,
        "RSI_CROSS_50_UP": 5,
        "RSI_CROSS_50_DOWN": 5,
        "RSI_DIVERGENCE": 20,
        "VWAP_BREAK_UP": 5,
        "VWAP_BREAK_DOWN": 5,
        "RVOL_SPIKE": 5,
        "ATR_EXPANSION": 5,
        "OI_SURGE": 10,
        "OI_DROP": 10,
        "CVD_DIVERGENCE": 20,
        "LIQUIDATION_SPIKE": 5,
        "FUNDING_EXTREME": 10,
        "PREMIUM_EXTREME": 10,
        "BOS_BULLISH": 10,
        "BOS_BEARISH": 10,
        "CHOCH_BULLISH": 10,
        "CHOCH_BEARISH": 10,
        "FVG_CREATED": 5,
        "FVG_FILLED": 5,
    }

    def __init__(self) -> None:
        self._last_emitted: dict[tuple, int] = {}

    def detect(
        self,
        symbol: str,
        interval: str,
        candles: list[Candle],
        series: dict[str, SeriesResult],
        derivatives: dict[str, Any],
        interval_ms: int = 0,
    ) -> list[IndicatorEvent]:
        """检测当前最新一根 K 线触发的事件。"""
        if len(candles) < 2:
            return []

        out: list[IndicatorEvent] = []
        close = [c.close for c in candles]
        times = [c.ts for c in candles]

        def add(event_type: str, direction: str, value: Optional[float], condition: str, meta: Optional[dict] = None) -> None:
            event = self._build_event(
                symbol, interval, event_type, direction, times[-1], times[-1],
                value, condition, "indicator-engine", meta or {}
            )
            if self._may_emit(event, interval_ms):
                out.append(event)

        # EMA 交叉与排列
        ema_labels = sorted(
            [label for label in series if series[label].name == "ema" and series[label].quality in (QUALITY_OK, QUALITY_PARTIAL)],
            key=lambda label: series[label].params.get("period", 0),
        )
        ema_values = {label: series[label].values for label in ema_labels}
        for i in range(1, len(ema_labels)):
            fast, slow = ema_labels[i - 1], ema_labels[i]
            fv, sv = ema_values[fast], ema_values[slow]
            if _cross_up(fv, sv):
                add("EMA_CROSS_UP", "up", fv[-1], f"{fast} 上穿 {slow}")
            elif _cross_down(fv, sv):
                add("EMA_CROSS_DOWN", "down", fv[-1], f"{fast} 下穿 {slow}")
        if len(ema_labels) >= 3 and _is_aligned(ema_values, bullish=True):
            add("EMA_BULLISH_ALIGNMENT", "bullish", ema_values[ema_labels[0]][-1], "多头排列")
        if len(ema_labels) >= 3 and _is_aligned(ema_values, bullish=False):
            add("EMA_BEARISH_ALIGNMENT", "bearish", ema_values[ema_labels[0]][-1], "空头排列")

        # RSI 交叉 50
        rsi = _series_values(series, "rsi")
        if rsi is not None:
            if _cross_level_up(rsi, 50):
                add("RSI_CROSS_50_UP", "up", rsi[-1], "RSI 上穿 50")
            elif _cross_level_down(rsi, 50):
                add("RSI_CROSS_50_DOWN", "down", rsi[-1], "RSI 下穿 50")

        # VWAP 突破
        vwap = _series_values(series, "vwap")
        if vwap is not None:
            if _price_cross_up(close, vwap):
                add("VWAP_BREAK_UP", "up", vwap[-1], "收盘价上穿 VWAP")
            elif _price_cross_down(close, vwap):
                add("VWAP_BREAK_DOWN", "down", vwap[-1], "收盘价下穿 VWAP")

        # RVOL 放量
        rvol = _series_values(series, "rvol")
        if rvol is not None and rvol[-1] is not None and rvol[-1] >= 2.0:
            add("RVOL_SPIKE", "spike", rvol[-1], f"RVOL={rvol[-1]:.2f}")

        # ATR 扩张
        atr = _series_values(series, "atr")
        if atr is not None and _expands(atr):
            add("ATR_EXPANSION", "expansion", atr[-1], "ATR 相对前根扩张 >=50%")

        # SMC 结构事件
        bos = _series_values(series, "bos")
        if bos is not None and bos[-1] is not None:
            direction = "bullish" if bos[-1] > 0 else "bearish"
            add(f"BOS_{direction.upper()}", direction, bos[-1], "结构突破")

        choch = _series_values(series, "choch")
        if choch is not None and choch[-1] is not None:
            direction = "bullish" if choch[-1] > 0 else "bearish"
            add(f"CHOCH_{direction.upper()}", direction, choch[-1], "结构转变")

        fvg = _series_values(series, "fvg")
        if fvg is not None and fvg[-1] is not None:
            if fvg[-1] > 0:
                add("FVG_CREATED", "bullish", fvg[-1], "多头 FVG 形成")
            else:
                add("FVG_CREATED", "bearish", fvg[-1], "空头 FVG 形成")

        # OI 异动
        oi_points = derivatives.get("oi_points") or []
        if len(oi_points) >= 2:
            old = oi_points[0]["oi"]
            new = oi_points[-1]["oi"]
            if old and new and old != 0:
                change = (new - old) / old
                if change >= 0.03:
                    add("OI_SURGE", "surge", change, f"OI 5m 变化 {change*100:.1f}%")
                elif change <= -0.03:
                    add("OI_DROP", "drop", change, f"OI 5m 变化 {change*100:.1f}%")

        # CVD 背离（简化：价格新高但 CVD 未新高）
        cvd = _series_values(series, "cvd")
        if cvd is not None and len(close) >= 5:
            div = _detect_divergence(close, cvd, lookback=5)
            if div:
                add("CVD_DIVERGENCE", div, cvd[-1], f"价格与 CVD {div} 背离")

        # 资金费率极端
        funding = derivatives.get("funding")
        if funding is not None and abs(funding) >= 0.0005:
            direction = "positive" if funding > 0 else "negative"
            add("FUNDING_EXTREME", direction, funding, f"资金费率 {funding*100:.3f}%")

        # 强平尖峰
        liq = derivatives.get("liquidation")
        if isinstance(liq, dict) and (liq.get("total_notional") or 0) > 1_000_000:
            add("LIQUIDATION_SPIKE", "spike", liq["total_notional"], "强平金额 > 1M")

        # Premium 极端（若已提供）
        premium = derivatives.get("premium")
        if premium is not None and abs(premium) >= 0.005:
            direction = "positive" if premium > 0 else "negative"
            add("PREMIUM_EXTREME", direction, premium, f"溢价 {premium*100:.2f}%")

        return out

    def _build_event(
        self,
        symbol: str,
        interval: str,
        event_type: str,
        direction: str,
        ts: int,
        confirmed_ts: int,
        trigger_value: Optional[float],
        condition: str,
        source: str,
        metadata: dict[str, Any],
    ) -> IndicatorEvent:
        raw = f"{symbol}|{interval}|{event_type}|{direction}|{ts}|{trigger_value}|{condition}"
        event_id = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
        return IndicatorEvent(
            id=event_id,
            symbol=symbol,
            interval=interval,
            event_type=event_type,
            direction=direction,
            ts=ts,
            confirmed_ts=confirmed_ts,
            trigger_value=trigger_value,
            condition=condition,
            source=source,
            metadata=metadata,
        )

    def _may_emit(self, event: IndicatorEvent, interval_ms: int) -> bool:
        key = (event.symbol, event.interval, event.event_type, event.direction)
        last = self._last_emitted.get(key)
        bars = self.COOLDOWN_BARS.get(event.event_type, self.DEFAULT_COOLDOWN_BARS)
        cooldown_ms = max(bars * interval_ms, 1)
        if last is not None and event.ts - last < cooldown_ms:
            return False
        self._last_emitted[key] = event.ts
        return True

    def clear(self, symbol: Optional[str] = None) -> None:
        if symbol is None:
            self._last_emitted.clear()
            return
        self._last_emitted = {
            k: v for k, v in self._last_emitted.items() if k[0] != symbol
        }


def snapshot_state(
    series: dict[str, SeriesResult],
    candles: list[Candle],
    derivatives: dict[str, Any],
) -> dict[str, Any]:
    """从指标序列汇总当前状态标签。"""
    close = [c.close for c in candles]
    last_close = close[-1] if candles else None

    ema_values = sorted(
        [(series[label].params.get("period", 0), series[label].values)
         for label in series if series[label].name == "ema" and series[label].quality == QUALITY_OK],
        key=lambda x: x[0],
    )
    trend_state = "neutral"
    if len(ema_values) >= 2 and last_close is not None:
        vals = [v[-1] for _, v in ema_values]
        if all(a is not None and b is not None and a > b for a, b in zip(vals, vals[1:])) and last_close > vals[-1]:
            trend_state = "bullish"
        elif all(a is not None and b is not None and a < b for a, b in zip(vals, vals[1:])) and last_close < vals[-1]:
            trend_state = "bearish"

    rsi = _series_values(series, "rsi")
    momentum_state = "neutral"
    if rsi is not None and rsi[-1] is not None:
        if rsi[-1] >= 70:
            momentum_state = "overbought"
        elif rsi[-1] <= 30:
            momentum_state = "oversold"

    rvol = _series_values(series, "rvol")
    volume_state = "normal"
    if rvol is not None and rvol[-1] is not None:
        if rvol[-1] >= 3:
            volume_state = "extreme"
        elif rvol[-1] >= 2:
            volume_state = "spike"
        elif rvol[-1] < 0.5:
            volume_state = "low"

    structure_state = "neutral"
    bos = _series_values(series, "bos")
    choch = _series_values(series, "choch")
    if choch is not None and choch[-1] is not None:
        structure_state = "bullish" if choch[-1] > 0 else "bearish"
    elif bos is not None and bos[-1] is not None:
        structure_state = "bullish" if bos[-1] > 0 else "bearish"

    qualities = [series[label].quality for label in series]
    data_quality = QUALITY_OK if all(q == QUALITY_OK for q in qualities) else QUALITY_PARTIAL

    return {
        "trend_state": trend_state,
        "momentum_state": momentum_state,
        "volume_state": volume_state,
        "structure_state": structure_state,
        "data_quality": data_quality,
        "candle_closed": True,
    }


# ---------------------------------------------------------------- helpers

def _series_values(series: dict[str, SeriesResult], name: str) -> Optional[list[Optional[float]]]:
    for label, result in series.items():
        if result.name == name and result.quality in (QUALITY_OK, QUALITY_PARTIAL):
            return result.values
    return None


def _cross_up(fast: list[Optional[float]], slow: list[Optional[float]]) -> bool:
    if len(fast) < 2 or len(slow) < 2:
        return False
    f0, f1 = fast[-2], fast[-1]
    s0, s1 = slow[-2], slow[-1]
    if None in (f0, f1, s0, s1):
        return False
    return f0 <= s0 and f1 > s1


def _cross_down(fast: list[Optional[float]], slow: list[Optional[float]]) -> bool:
    if len(fast) < 2 or len(slow) < 2:
        return False
    f0, f1 = fast[-2], fast[-1]
    s0, s1 = slow[-2], slow[-1]
    if None in (f0, f1, s0, s1):
        return False
    return f0 >= s0 and f1 < s1


def _is_aligned(values: dict[str, list[Optional[float]]], bullish: bool) -> bool:
    arr = list(values.values())
    if len(arr) < 3 or len({len(a) for a in arr}) != 1:
        return False
    last = [a[-1] for a in arr]
    if None in last:
        return False
    if bullish:
        return all(last[i] > last[i + 1] for i in range(len(last) - 1))
    return all(last[i] < last[i + 1] for i in range(len(last) - 1))


def _cross_level_up(values: list[Optional[float]], level: float) -> bool:
    if len(values) < 2 or values[-2] is None or values[-1] is None:
        return False
    return values[-2] <= level < values[-1]


def _cross_level_down(values: list[Optional[float]], level: float) -> bool:
    if len(values) < 2 or values[-2] is None or values[-1] is None:
        return False
    return values[-2] >= level > values[-1]


def _price_cross_up(price: list[float], level: list[Optional[float]]) -> bool:
    if len(price) < 2 or len(level) < 2 or level[-2] is None or level[-1] is None:
        return False
    return price[-2] <= level[-2] and price[-1] > level[-1]


def _price_cross_down(price: list[float], level: list[Optional[float]]) -> bool:
    if len(price) < 2 or len(level) < 2 or level[-2] is None or level[-1] is None:
        return False
    return price[-2] >= level[-2] and price[-1] < level[-1]


def _expands(values: list[Optional[float]]) -> bool:
    if len(values) < 2 or values[-2] is None or values[-1] is None or values[-2] == 0:
        return False
    return values[-1] / values[-2] >= 1.5


def _detect_divergence(price: list[float], indicator: list[Optional[float]], lookback: int = 5) -> Optional[str]:
    """简化背离：当前价格相对 lookback 新高/新低，但指标未同步。"""
    if len(price) < lookback + 1 or len(indicator) < lookback + 1:
        return None
    past_price = price[-lookback - 1 : -1]
    past_ind = indicator[-lookback - 1 : -1]
    cur_price = price[-1]
    cur_ind = indicator[-1]
    if cur_ind is None or any(v is None for v in past_ind):
        return None
    if cur_price > max(past_price) and cur_ind <= max(past_ind):  # type: ignore[arg-type]
        return "bearish"
    if cur_price < min(past_price) and cur_ind >= min(past_ind):  # type: ignore[arg-type]
        return "bullish"
    return None
