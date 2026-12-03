"""指标注册表与能力判定。

能力判定基于 exchange + market_type + instrument_id + indicator + data_source，
状态区分：

- SUPPORTED：官方支持且项目已实现
- NOT_IMPLEMENTED：官方支持但项目尚未接入（OI / Liquidation / Funding）
- UNSUPPORTED：数据源本身不提供
- INSUFFICIENT：历史不足（运行时判定）
- PARTIAL：数据可得但口径/覆盖不完整
- STALE：数据过期（运行时判定）
- ERROR：计算或取数失败
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .base import Indicator
from .momentum import RSI
from .trend import EMA, SMA
from .types import (
    CAP_ERROR,
    CAP_INSUFFICIENT,
    CAP_NOT_IMPLEMENTED,
    CAP_PARTIAL,
    CAP_STALE,
    CAP_SUPPORTED,
    CAP_UNSUPPORTED,
    QUALITY_INSUFFICIENT,
    QUALITY_PARTIAL,
)
from .cvd import CVD
from .structure import BOS, CHoCH, FVG, SwingHigh, SwingLow
from .volatility import ATR, ATRPercent
from .volume import RVOL, VolumeMA
from .vwap import VWAP


@dataclass(frozen=True)
class ParamSpec:
    name: str
    label: str
    type: str = "int"
    default: Any = None
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    options: tuple = ()


def _coerce_sessions(indicator: str, name: str, value: Any) -> tuple[tuple[int, int], ...]:
    """校验并归一化交易时段表：[[start_minute, end_minute], ...]。

    分钟数相对市场本地 00:00，要求 0 <= start < end <= 1440。
    字符串（例如 `sessions=...` 查询参数）必须显式拒绝，避免静默错算。
    """
    if isinstance(value, str):
        raise ValueError(f"{indicator}.{name} 必须是 [[start, end], ...] 形式的整数分钟对")
    try:
        rows = list(value)
    except TypeError as exc:
        raise ValueError(f"{indicator}.{name} 必须是 [[start, end], ...] 形式") from exc
    sessions: list[tuple[int, int]] = []
    for row in rows:
        try:
            start, end = list(row)
            start, end = int(start), int(end)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{indicator}.{name} 的每一项必须是 [start, end]") from exc
        if not (0 <= start < end <= 1440):
            raise ValueError(
                f"{indicator}.{name} 时段必须满足 0 <= start < end <= 1440，实际 {start}-{end}"
            )
        sessions.append((start, end))
    return tuple(sessions)


@dataclass(frozen=True)
class RegistryEntry:
    name: str
    label: str
    category: str
    factory: Callable[..., Indicator]
    params: tuple[ParamSpec, ...]
    description: str = ""
    implemented: bool = True
    outputs: tuple[str, ...] = ("value",)
    # 结构类指标只在确认点输出值，不能因为"部分为空"被降级为 partial。
    sparse: bool = False
    # 指标自身可解释的质量提示：(quality, detail)。参数缺失/回退时用于把
    # "看起来 ok" 的结果降级为 partial/insufficient。
    quality_hint: Optional[Callable[[Indicator], Optional[tuple[str, str]]]] = None

    def build(self, params: dict[str, Any], interval_ms: Optional[int] = None) -> Indicator:
        clean: dict[str, Any] = {}
        for spec in self.params:
            value = params.get(spec.name, spec.default)
            if value is None:
                continue
            if spec.type == "int":
                try:
                    value = int(value)
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"{self.name}.{spec.name} 必须是整数") from exc
                if spec.minimum is not None and value < spec.minimum:
                    raise ValueError(f"{self.name}.{spec.name} 不能小于 {spec.minimum}")
                if spec.maximum is not None and value > spec.maximum:
                    raise ValueError(f"{self.name}.{spec.name} 不能大于 {spec.maximum}")
            elif spec.type == "sessions":
                value = _coerce_sessions(self.name, spec.name, value)
            elif spec.options and value not in spec.options:
                raise ValueError(f"{self.name}.{spec.name} 必须是 {spec.options}")
            clean[spec.name] = value
        return self.factory(interval_ms=interval_ms, **clean)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "category": self.category,
            "description": self.description,
            "implemented": self.implemented,
            "outputs": list(self.outputs),
            "params": [
                {
                    "name": p.name,
                    "label": p.label,
                    "type": p.type,
                    "default": p.default,
                    "min": p.minimum,
                    "max": p.maximum,
                    "options": list(p.options),
                }
                for p in self.params
            ],
        }


_PERIOD = ParamSpec("period", "周期", "int", 20, 1, 5000)

# 毫秒时间戳上限：9999-12-31T23:59:59.999Z。
MAX_TS_MS = 253_402_300_799_999


def _vwap_quality_hint(indicator: Indicator) -> Optional[tuple[str, str]]:
    """VWAP 参数缺失/回退时给出可解释的质量降级，而不是报 ok。"""
    if not isinstance(indicator, VWAP):
        return None
    if indicator.mode == "anchored" and indicator.anchor_ts is None:
        return QUALITY_INSUFFICIENT, "anchored 模式缺少 anchor_ts，无法确定锚点"
    if indicator.session_fallback:
        return QUALITY_PARTIAL, "session 模式缺少 market/sessions，已回退 day_utc（session_fallback=true）"
    return None


REGISTRY: dict[str, RegistryEntry] = {
    "sma": RegistryEntry(
        name="sma",
        label="SMA",
        category="trend",
        factory=SMA,
        params=(ParamSpec("period", "周期", "int", 20, 1, 5000),),
        description="简单移动平均",
    ),
    "ema": RegistryEntry(
        name="ema",
        label="EMA",
        category="trend",
        factory=EMA,
        params=(ParamSpec("period", "周期", "int", 21, 1, 5000),),
        description="指数移动平均，SMA 作为初始值",
    ),
    "vwap": RegistryEntry(
        name="vwap",
        label="VWAP",
        category="volume",
        factory=VWAP,
        params=(
            ParamSpec(
                "mode",
                "锚定方式",
                "enum",
                "day_utc",
                options=("day_utc", "day_local", "week_utc", "anchored", "session"),
            ),
            ParamSpec(
                "output",
                "输出线",
                "enum",
                "vwap",
                options=("vwap", "upper_1", "lower_1", "upper_2", "lower_2", "upper_3", "lower_3"),
            ),
            ParamSpec(
                "market",
                "市场日历",
                "enum",
                None,
                options=("crypto", "us", "hk", "cn", "jp", "tw", "kr"),
            ),
            ParamSpec("tz_offset_minutes", "时区偏移(分钟)", "int", 0, -720, 840),
            ParamSpec("anchor_ts", "锚点时间(ms)", "int", None, 0, MAX_TS_MS),
            ParamSpec("sessions", "交易时段表", "sessions", None),
        ),
        description="成交量加权平均价（HLC3 近似口径），支持标准差带与内置交易时段",
        outputs=("vwap", "upper_1", "lower_1", "upper_2", "lower_2", "upper_3", "lower_3"),
        quality_hint=_vwap_quality_hint,
    ),
    "rsi": RegistryEntry(
        name="rsi",
        label="RSI",
        category="momentum",
        factory=RSI,
        params=(
            ParamSpec("period", "周期", "int", 14, 2, 500),
            ParamSpec("flat_mode", "横盘处理", "choice", "finpulse", None, None, ["finpulse", "talib"]),
        ),
        description="相对强弱指标（Wilder）；finpulse 横盘=50，talib 横盘=0",
    ),
    "atr": RegistryEntry(
        name="atr",
        label="ATR",
        category="volatility",
        factory=ATR,
        params=(ParamSpec("period", "周期", "int", 14, 1, 500),),
        description="平均真实波幅（Wilder）",
    ),
    "atr_pct": RegistryEntry(
        name="atr_pct",
        label="ATR %",
        category="volatility",
        factory=ATRPercent,
        params=(ParamSpec("period", "周期", "int", 14, 1, 500),),
        description="ATR 占收盘价百分比",
    ),
    "volume_ma": RegistryEntry(
        name="volume_ma",
        label="Volume MA",
        category="volume",
        factory=VolumeMA,
        params=(ParamSpec("period", "周期", "int", 20, 1, 500),),
        description="成交量均线",
    ),
    "rvol": RegistryEntry(
        name="rvol",
        label="RVOL",
        category="volume",
        factory=RVOL,
        params=(ParamSpec("period", "周期", "int", 20, 2, 500),),
        description="相对成交量，均值不含当前 K 线",
    ),
    "cvd": RegistryEntry(
        name="cvd",
        label="CVD",
        category="derivatives",
        factory=CVD,
        params=(ParamSpec("basis", "口径", "choice", "base", None, None, ["base", "quote"]),),
        description="累计主动成交量差（K 线口径），basis=base/quote",
    ),
    "swing_high": RegistryEntry(
        name="swing_high",
        label="Swing High",
        category="structure",
        factory=SwingHigh,
        params=(
            ParamSpec("left", "左侧窗口", "int", 5, 1, 50),
            ParamSpec("right", "右侧确认", "int", 5, 1, 50),
        ),
        description="已确认的摆动高点（右侧确认后才输出）",
        sparse=True,
    ),
    "swing_low": RegistryEntry(
        name="swing_low",
        label="Swing Low",
        category="structure",
        factory=SwingLow,
        params=(
            ParamSpec("left", "左侧窗口", "int", 5, 1, 50),
            ParamSpec("right", "右侧确认", "int", 5, 1, 50),
        ),
        description="已确认的摆动低点",
        sparse=True,
    ),
    "bos": RegistryEntry(
        name="bos",
        label="BOS",
        category="structure",
        factory=BOS,
        params=(
            ParamSpec("left", "左侧窗口", "int", 5, 1, 50),
            ParamSpec("right", "右侧确认", "int", 5, 1, 50),
        ),
        description="结构突破（收盘价确认，1=多 / -1=空）",
        sparse=True,
    ),
    "choch": RegistryEntry(
        name="choch",
        label="CHoCH",
        category="structure",
        factory=CHoCH,
        params=(
            ParamSpec("left", "左侧窗口", "int", 5, 1, 50),
            ParamSpec("right", "右侧确认", "int", 5, 1, 50),
        ),
        description="结构转变（收盘价确认）",
        sparse=True,
    ),
    "fvg": RegistryEntry(
        name="fvg",
        label="FVG",
        category="structure",
        factory=FVG,
        params=(),
        description="公允价值缺口，值=缺口大小（多头正 / 空头负）",
        sparse=True,
    ),
}

# 官方支持但尚未接入指标引擎的衍生品指标（OI 由 derivatives 序列单独提供）
PLANNED: dict[str, RegistryEntry] = {
    "oi": RegistryEntry(
        name="oi",
        label="Open Interest",
        category="derivatives",
        factory=SMA,  # 占位；图表 OI 副图读取 /api/derivatives/oi
        params=(ParamSpec("period", "周期", "int", 1, 1, 1440),),
        description="未平仓合约量（衍生品序列提供）",
        implemented=False,
    ),
    "liquidation": RegistryEntry(
        name="liquidation",
        label="Liquidation",
        category="derivatives",
        factory=SMA,
        params=(ParamSpec("period", "周期", "int", 1, 1, 1440),),
        description="强平统计（事件引擎提供）",
        implemented=False,
    ),
    "funding": RegistryEntry(
        name="funding",
        label="Funding Rate",
        category="derivatives",
        factory=SMA,
        params=(ParamSpec("period", "周期", "int", 1, 1, 1440),),
        description="资金费率（衍生品序列提供）",
        implemented=False,
    ),
}

_DERIVATIVES = {"oi", "liquidation", "funding"}


def capability(
    indicator: str,
    market_type: str,
    data_source: str,
    *,
    exchange: str = "",
    available_bars: Optional[int] = None,
    min_bars: Optional[int] = None,
) -> tuple[str, str]:
    """返回 (status, reason)。"""

    # 数据源层面先判定：即使官方支持，该源拿不到原始数据也必须标 UNSUPPORTED。
    # CVD 依赖 K 线中的 taker buy base/quote；OKX、腾讯、Yahoo 都没有该字段。
    if indicator == "cvd":
        if (
            data_source in {"okx-swap", "okx-spot", "cn-tencent", "global-yahoo", "yahoo", "tencent"}
            or market_type in {"cn_stock", "us_stock", "hk_stock"}
        ):
            return CAP_UNSUPPORTED, "该数据源 K 线不提供主动买卖量"

    if indicator in PLANNED:
        if market_type != "crypto_perp":
            return CAP_UNSUPPORTED, "该指标仅适用于永续合约"
        return CAP_NOT_IMPLEMENTED, "官方支持，项目尚未接入（I3）"

    entry = REGISTRY.get(indicator)
    if entry is None:
        return CAP_UNSUPPORTED, "未知指标"

    if data_source == "yahoo" and indicator in {"vwap", "rvol", "volume_ma"}:
        return CAP_PARTIAL, "Yahoo 成交量可能缺失或延迟"

    if market_type in {"cn_stock", "us_stock", "hk_stock"} and indicator in {"vwap", "rvol"}:
        return CAP_PARTIAL, "需要正确的交易时段与成交量口径"

    if market_type == "tradfi_perp" and indicator == "vwap":
        return CAP_PARTIAL, "正股交易时段与 24/7 合约不同，需显式选择锚定方式"

    if available_bars is not None and min_bars is not None and available_bars < min_bars:
        return CAP_INSUFFICIENT, f"历史不足：{available_bars} < {min_bars}"

    return CAP_SUPPORTED, ""


def registry_payload() -> list[dict[str, Any]]:
    return [entry.to_dict() for entry in REGISTRY.values()] + [
        entry.to_dict() for entry in PLANNED.values()
    ]
