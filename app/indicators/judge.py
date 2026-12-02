"""多周期指标判读。

只做可解释的横向汇总：每个周期、每个指标给一个 long/short/neutral 标记，
并统计多空指标数量。它不是交易信号，最终由用户决定。
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass
from typing import Any, Optional

from .types import Candle, QUALITY_OK, QUALITY_PARTIAL, SeriesResult


@dataclass(frozen=True)
class FramePlan:
    interval: str
    label: str
    role: str
    names: str
    weight: int = 1


JUDGE_PLANS: tuple[FramePlan, ...] = (
    FramePlan("1d", "1D", "宏观趋势", "sma:50,200|rsi:14", 3),
    FramePlan("4h", "4H", "大级别趋势", "ema:21,50|rsi:14|vwap:day_utc|rvol:20|atr:14|cvd", 3),
    FramePlan("1h", "1H", "交易方向", "ema:9,21,50|rsi:14|vwap:day_utc|rvol:20|bos|choch|cvd", 2),
    FramePlan("15m", "15m", "交易结构", "ema:9,21|vwap:day_utc|rvol:20|bos|choch|fvg|cvd", 2),
    FramePlan("3m", "3m", "开仓位置", "ema:9,21|rsi:14|rvol:20|atr:14|cvd", 1),
    FramePlan("1m", "1m", "精细入场", "ema:9|vwap:day_utc|rvol:20", 1),
)

LONG = "long"
SHORT = "short"
NEUTRAL = "neutral"
INFO = "info"


def _signal(
    signal_id: str,
    label: str,
    direction: str,
    value: Optional[float | str] = None,
    detail: str = "",
) -> dict[str, Any]:
    return {
        "id": signal_id,
        "label": label,
        "direction": direction,
        "value": value,
        "detail": detail,
    }


def _last(values: list[Optional[float]]) -> Optional[float]:
    for value in reversed(values):
        if value is not None:
            return value
    return None


def _series(series: dict[str, SeriesResult], name: str) -> Optional[SeriesResult]:
    for result in series.values():
        if result.name == name:
            return result
    return None


def _series_list(series: dict[str, SeriesResult], name: str) -> list[SeriesResult]:
    return [result for result in series.values() if result.name == name]


def _sorted_period_values(series: dict[str, SeriesResult], name: str) -> list[tuple[int, float]]:
    rows: list[tuple[int, float]] = []
    for result in _series_list(series, name):
        period = int(result.params.get("period", 0) or 0)
        value = _last(result.values)
        if period > 0 and value is not None:
            rows.append((period, value))
    return sorted(rows, key=lambda item: item[0])


def _alignment_signal(
    series: dict[str, SeriesResult],
    name: str,
    label: str,
    price: float,
) -> Optional[dict[str, Any]]:
    rows = _sorted_period_values(series, name)
    if not rows:
        return None
    if len(rows) == 1:
        period, value = rows[0]
        if price > value:
            return _signal(name, label, LONG, str(period), f"价格位于 {name.upper()}{period} 上方")
        if price < value:
            return _signal(name, label, SHORT, str(period), f"价格位于 {name.upper()}{period} 下方")
        return _signal(name, label, NEUTRAL, str(period), f"价格贴近 {name.upper()}{period}")
    periods = [period for period, _ in rows]
    values = [value for _, value in rows]
    ordering = ">".join(str(period) for period in periods)
    if price > values[-1] and all(a > b for a, b in zip(values, values[1:])):
        return _signal(name, label, LONG, ordering, f"价格 {price:.8g} 位于 {name.upper()} 上方，均线多头排列")
    if price < values[-1] and all(a < b for a, b in zip(values, values[1:])):
        return _signal(name, label, SHORT, ordering, f"价格 {price:.8g} 位于 {name.upper()} 下方，均线空头排列")
    return _signal(name, label, NEUTRAL, ordering, f"{name.upper()} 未形成完整排列")


def _rsi_signal(series: dict[str, SeriesResult]) -> Optional[dict[str, Any]]:
    result = _series(series, "rsi")
    if result is None:
        return None
    value = _last(result.values)
    if value is None:
        return None
    if value >= 70:
        return _signal("rsi", "RSI(14)", LONG, round(value, 2), "50 上方但进入超买区；强趋势中不代表应做空")
    if value <= 30:
        return _signal("rsi", "RSI(14)", SHORT, round(value, 2), "50 下方且进入超卖区；弱趋势中不代表应做多")
    if value >= 50:
        return _signal("rsi", "RSI(14)", LONG, round(value, 2), "RSI 位于 50 中轴上方")
    return _signal("rsi", "RSI(14)", SHORT, round(value, 2), "RSI 位于 50 中轴下方")


def _vwap_signal(series: dict[str, SeriesResult], price: float) -> Optional[dict[str, Any]]:
    result = _series(series, "vwap")
    if result is None:
        return None
    value = _last(result.values)
    if value is None or value <= 0:
        return None
    if price > value:
        return _signal("vwap", "VWAP", LONG, round(value, 8), "价格位于日内成交量加权成本上方")
    if price < value:
        return _signal("vwap", "VWAP", SHORT, round(value, 8), "价格位于日内成交量加权成本下方")
    return _signal("vwap", "VWAP", NEUTRAL, round(value, 8), "价格贴近 VWAP")


def _rvol_signal(series: dict[str, SeriesResult], candle: Candle) -> Optional[dict[str, Any]]:
    result = _series(series, "rvol")
    if result is None:
        return None
    value = _last(result.values)
    if value is None:
        return None
    if value < 1.5:
        return _signal("rvol", "RVOL(20)", NEUTRAL, f"{value:.2f}x", "量能不足，突破缺少成交量确认")
    direction = LONG if candle.close >= candle.open else SHORT
    text = "放量阳线" if direction == LONG else "放量阴线"
    return _signal("rvol", "RVOL(20)", direction, f"{value:.2f}x", f"{text}，量能 {value:.2f}x")


def _atr_signal(series: dict[str, SeriesResult]) -> Optional[dict[str, Any]]:
    result = _series(series, "atr")
    if result is None:
        return None
    values = [value for value in result.values if value is not None]
    if not values:
        return None
    current = values[-1]
    history = values[-21:-1]
    if len(history) >= 5:
        average = statistics.fmean(history)
        if average > 0 and current > average * 1.1:
            detail = "波动率扩张，止损距离需要放宽"
        elif average > 0 and current < average * 0.9:
            detail = "波动率收缩，注意突破前的压缩"
        else:
            detail = "波动率平稳"
    else:
        detail = "历史不足，仅显示当前 ATR"
    return _signal("atr", "ATR(14)", INFO, round(current, 8), detail)


def _cvd_signal(series: dict[str, SeriesResult]) -> Optional[dict[str, Any]]:
    result = _series(series, "cvd")
    if result is None:
        return None
    values = result.values
    last_index = next((i for i in range(len(values) - 1, -1, -1) if values[i] is not None), None)
    if last_index is None:
        return None
    reference_index = max(0, last_index - 20)
    if reference_index == last_index or values[reference_index] is None:
        return None
    current = float(values[last_index])
    previous = float(values[reference_index])
    delta = current - previous
    if delta > 0:
        return _signal("cvd", "CVD", LONG, round(delta, 4), "主动成交量差上升，主动买盘占优")
    if delta < 0:
        return _signal("cvd", "CVD", SHORT, round(delta, 4), "主动成交量差下降，主动卖盘占优")
    return _signal("cvd", "CVD", NEUTRAL, 0.0, "主动成交量差持平")


def _recent_event(result: Optional[SeriesResult], lookback: int = 30) -> Optional[tuple[int, int, float]]:
    if result is None:
        return None
    start = max(0, len(result.values) - lookback)
    for index in range(len(result.values) - 1, start - 1, -1):
        value = result.values[index]
        if value is not None and value != 0:
            bars_ago = len(result.values) - 1 - index
            return (1 if value > 0 else -1, bars_ago, float(value))
    return None


def _structure_signals(series: dict[str, SeriesResult]) -> list[dict[str, Any]]:
    signals: list[dict[str, Any]] = []
    choch = _recent_event(_series(series, "choch"))
    if choch is not None:
        direction = LONG if choch[0] > 0 else SHORT
        signals.append(_signal(
            "choch", "CHoCH", direction, choch[0],
            f"最近 {choch[1]} 根内确认结构转变",
        ))
    bos = _recent_event(_series(series, "bos"))
    if bos is not None:
        direction = LONG if bos[0] > 0 else SHORT
        signals.append(_signal(
            "bos", "BOS", direction, bos[0],
            f"最近 {bos[1]} 根内确认结构突破",
        ))
    fvg = _recent_event(_series(series, "fvg"))
    if fvg is not None:
        gap = "多头" if fvg[0] > 0 else "空头"
        signals.append(_signal(
            "fvg", "FVG", INFO, round(fvg[2], 8),
            f"最近 {fvg[1]} 根内出现{gap}缺口，观察回踩区域",
        ))
    return signals


def evaluate_frame(
    plan: FramePlan,
    candles: list[Candle],
    series: dict[str, SeriesResult],
) -> dict[str, Any]:
    """汇总一个周期的指标方向。"""
    if not candles:
        return {
            "interval": plan.interval,
            "label": plan.label,
            "role": plan.role,
            "error": "没有 K 线数据",
            "signals": [],
            "long": 0,
            "short": 0,
            "neutral": 0,
            "bias": NEUTRAL,
        }

    price = candles[-1].close
    signals: list[dict[str, Any]] = []
    ema = _alignment_signal(series, "ema", "EMA 排列", price)
    if ema is not None:
        signals.append(ema)
    sma = _alignment_signal(series, "sma", "SMA 排列", price)
    if sma is not None:
        signals.append(sma)
    for candidate in (
        _rsi_signal(series),
        _vwap_signal(series, price),
        _rvol_signal(series, candles[-1]),
        _atr_signal(series),
        _cvd_signal(series),
    ):
        if candidate is not None:
            signals.append(candidate)
    signals.extend(_structure_signals(series))

    long = sum(1 for signal in signals if signal["direction"] == LONG)
    short = sum(1 for signal in signals if signal["direction"] == SHORT)
    neutral = sum(1 for signal in signals if signal["direction"] == NEUTRAL)
    if long > short:
        bias = LONG
    elif short > long:
        bias = SHORT
    elif long == 0 and short == 0:
        bias = NEUTRAL
    else:
        bias = "mixed"

    quality = QUALITY_OK
    if any(result.quality != QUALITY_OK for result in series.values()):
        quality = QUALITY_PARTIAL
    return {
        "interval": plan.interval,
        "label": plan.label,
        "role": plan.role,
        "price": price,
        "quality": quality,
        "error": None,
        "signals": signals,
        "long": long,
        "short": short,
        "neutral": neutral,
        "bias": bias,
    }


def judge_derivatives(
    derivatives: Optional[dict[str, Any]],
    price_change_pct: Optional[float],
) -> dict[str, Any]:
    """资金面只做事实陈述，不把 OI 单独解释成多空。"""
    if not derivatives:
        return {"available": False, "signals": []}

    signals: list[dict[str, Any]] = []
    points = derivatives.get("oi_points") or []
    if len(points) >= 2:
        first = float(points[0].get("oi") or 0)
        last = float(points[-1].get("oi") or 0)
        if first > 0:
            change = (last - first) / first * 100
            if price_change_pct is not None and abs(change) >= 0.05:
                if price_change_pct > 0 and change > 0:
                    direction, detail = LONG, "价涨 OI 增，新增持仓继续推动上涨"
                elif price_change_pct < 0 and change > 0:
                    direction, detail = SHORT, "价跌 OI 增，新增持仓继续推动下跌"
                elif price_change_pct > 0 and change < 0:
                    direction, detail = LONG, "价涨 OI 减，可能是空头回补"
                else:
                    direction, detail = SHORT, "价跌 OI 减，可能是多头减仓或清算"
                signals.append(_signal("oi", "OI", direction, f"{change:+.2f}%", detail))
            else:
                signals.append(_signal("oi", "OI", NEUTRAL, f"{change:+.2f}%", "OI 变化不大，方向不明"))

    funding = derivatives.get("funding")
    if funding is not None:
        rate = float(funding) * 100
        if rate > 0.01:
            detail = "正费率偏高，多头较拥挤"
        elif rate < -0.01:
            detail = "负费率偏低，空头较拥挤"
        else:
            detail = "资金费率接近中性"
        signals.append(_signal("funding", "Funding", INFO, f"{rate:+.4f}%", detail))

    liquidation = derivatives.get("liquidation") or {}
    if liquidation.get("event_count"):
        signals.append(_signal(
            "liquidation",
            "Liquidation",
            INFO,
            liquidation.get("total_notional"),
            f"近 1h 本地观测到 {liquidation.get('event_count')} 条强平；"
            f"多头 {liquidation.get('long_notional', 0):.2f} / "
            f"空头 {liquidation.get('short_notional', 0):.2f}",
        ))
    return {"available": bool(signals), "signals": signals}


def judge_snapshot(
    symbol: str,
    frames: list[tuple[FramePlan, list[Candle], dict[str, SeriesResult]]],
    derivatives: Optional[dict[str, Any]] = None,
    price_change_pct: Optional[float] = None,
) -> dict[str, Any]:
    """把所有周期汇总成一个可读结果。"""
    blocks = [evaluate_frame(plan, candles, series) for plan, candles, series in frames]
    total_long = sum(block["long"] for block in blocks)
    total_short = sum(block["short"] for block in blocks)
    total_neutral = sum(block["neutral"] for block in blocks)
    if total_long > total_short:
        bias = LONG
    elif total_short > total_long:
        bias = SHORT
    elif total_long == 0 and total_short == 0:
        bias = NEUTRAL
    else:
        bias = "mixed"

    price = next(
        (block.get("price") for block in reversed(blocks) if block.get("price") is not None),
        None,
    )
    return {
        "symbol": symbol,
        "generated_at": int(time.time() * 1000),
        "price": price,
        "timeframes": blocks,
        "total": {
            "long": total_long,
            "short": total_short,
            "neutral": total_neutral,
        },
        "bias": bias,
        "derivatives": judge_derivatives(derivatives, price_change_pct),
        "disclaimer": "指标判读仅用于辅助人工判断，不构成确定性交易信号；最终方向由你决定。",
    }
