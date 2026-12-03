"""指标引擎：批量计算、结果缓存与共享实例管理。"""

from __future__ import annotations

import hashlib
import json
import struct
import time
import zlib
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

from .base import Indicator
from .cache import IndicatorPool
from .registry import REGISTRY, capability
from .types import (
    CAP_ERROR,
    CAP_INSUFFICIENT,
    CAP_NOT_IMPLEMENTED,
    CAP_PARTIAL,
    CAP_STALE,
    CAP_SUPPORTED,
    CAP_UNSUPPORTED,
    QUALITY_ERROR,
    QUALITY_INSUFFICIENT,
    QUALITY_OK,
    QUALITY_PARTIAL,
    QUALITY_STALE,
    QUALITY_UNSUPPORTED,
    Candle,
    SeriesIdentity,
    SeriesResult,
)


def params_hash(params: dict[str, Any]) -> str:
    canonical = json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:12]


# 能力枚举 → 结果质量。UNSUPPORTED / NOT_IMPLEMENTED 必须原样透传为
# unsupported，不能再被压成 partial（否则数据源根本不支持的指标看起来"只是不完整"）。
_CAP_QUALITY: dict[str, str] = {
    CAP_SUPPORTED: QUALITY_OK,
    CAP_PARTIAL: QUALITY_PARTIAL,
    CAP_STALE: QUALITY_STALE,
    CAP_INSUFFICIENT: QUALITY_INSUFFICIENT,
    CAP_UNSUPPORTED: QUALITY_UNSUPPORTED,
    CAP_NOT_IMPLEMENTED: QUALITY_UNSUPPORTED,
    CAP_ERROR: QUALITY_ERROR,
}

# ts + OHLCV + 成交量口径列（quote_volume / taker_buy_*）。CVD 依赖 taker 列，
# 历史中段修正 taker 但 OHLCV 不变时也必须重算。
_DATA_STRUCT = struct.Struct("<q8d")
_NONE_AS = float("nan")


def _opt_float(value: Optional[float]) -> float:
    return _NONE_AS if value is None else float(value)


def data_version(candles: Sequence[Candle]) -> tuple:
    """整段历史的轻量数据版本（O(n)，序列已在内存）。

    旧实现只看根数与末根 OHLCV，历史中段被修正时（长度、末根都不变）会
    命中旧结果。这里对每一根做 CRC32 滚动摘要，任何一根 OHLCV/taker 变化
    都会改变版本号；同时保留首根 ts 与末根 OHLCV，便于排查与快速比对。
    """
    if not candles:
        return (0, 0, 0, 0, 0, 0, 0)
    crc = 0
    pack = _DATA_STRUCT.pack
    for candle in candles:
        crc = zlib.crc32(
            pack(
                candle.ts,
                candle.open,
                candle.high,
                candle.low,
                candle.close,
                candle.volume,
                _opt_float(candle.quote_volume),
                _opt_float(candle.taker_buy_base),
                _opt_float(candle.taker_buy_quote),
            ),
            crc,
        )
    first = candles[0]
    last = candles[-1]
    return (
        len(candles),
        first.ts,
        crc,
        last.ts,
        last.open,
        last.high,
        last.low,
        last.close,
        last.volume,
    )


@dataclass(frozen=True)
class IndicatorSpec:
    name: str
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        if not self.params:
            return self.name
        if set(self.params) == {"period"}:
            return f"{self.name}:{self.params['period']}"
        if len(self.params) == 1:
            key, value = next(iter(self.params.items()))
            return f"{self.name}:{value}"
        body = ",".join(f"{k}={v}" for k, v in sorted(self.params.items()))
        return f"{self.name}:{body}"

    def cache_key(self, identity: SeriesIdentity) -> tuple:
        entry = REGISTRY.get(self.name)
        version = int(getattr(entry.factory, "version", 0)) if entry else 0
        return identity.key() + (self.name, params_hash(self.params), version)


class IndicatorEngine:
    """指标计算入口。

    结果缓存 key 包含完整身份 + 参数 + 公式版本 + 数据版本。数据版本是对
    整段历史的滚动校验和（见 :func:`data_version`），因此数据源切换、历史
    中段修正、未收盘 K 线变动都会让旧条目自然失效；`invalidate(identity)`
    可在建立新序列时主动清理对应身份的全部结果。
    """

    def __init__(self, pool: Optional[IndicatorPool] = None, max_results: int = 256) -> None:
        self.pool = pool or IndicatorPool()
        self.max_results = max_results
        self._results: dict[tuple, tuple] = {}
        self.hits = 0
        self.misses = 0

    # ---------------------------------------------------------------- 计算

    def series(
        self,
        identity: SeriesIdentity,
        specs: Sequence[IndicatorSpec],
        candles: Sequence[Candle],
        interval_ms: Optional[int] = None,
    ) -> dict[str, SeriesResult]:
        out: dict[str, SeriesResult] = {}
        for spec in specs:
            out[spec.label] = self._one(identity, spec, candles, interval_ms)
        return out

    def snapshot(
        self,
        identity: SeriesIdentity,
        specs: Sequence[IndicatorSpec],
        candles: Sequence[Candle],
        interval_ms: Optional[int] = None,
    ) -> dict[str, Any]:
        results = self.series(identity, specs, candles, interval_ms)
        return {
            "identity": {
                "exchange": identity.exchange,
                "market_type": identity.market_type,
                "instrument_id": identity.instrument_id,
                "timeframe": identity.timeframe,
                "data_source": identity.data_source,
            },
            "ts": candles[-1].ts if candles else None,
            "values": {
                label: {
                    "value": result.values[-1] if result.values else None,
                    "quality": result.quality,
                    "version": result.version,
                }
                for label, result in results.items()
            },
        }

    def _one(
        self,
        identity: SeriesIdentity,
        spec: IndicatorSpec,
        candles: Sequence[Candle],
        interval_ms: Optional[int],
    ) -> SeriesResult:
        entry = REGISTRY.get(spec.name)
        if entry is None:
            # PLANNED 指标（oi/liquidation/funding）走能力判定拿到可解释原因；
            # 真正的未知指标由 capability 返回 UNSUPPORTED。
            status, reason = capability(
                spec.name, identity.market_type, identity.data_source, exchange=identity.exchange
            )
            return SeriesResult(
                name=spec.name,
                params=dict(spec.params),
                version=0,
                times=[],
                values=[],
                quality=_CAP_QUALITY.get(status, QUALITY_UNSUPPORTED),
                detail=reason or "未知指标",
            )

        key = spec.cache_key(identity)
        # 对整段历史做滚动摘要：历史中段修正、末根未收盘变化、taker 列变化
        # 都会改变版本号，避免同长度同末根的旧缓存被误命中。
        version = data_version(candles)
        cached = self._results.get(key)
        if cached is not None and cached[0] == version:
            self.hits += 1
            # 命中后移到队尾，让 _evict 按 LRU 而不是 FIFO 淘汰。
            self._results.pop(key, None)
            self._results[key] = cached
            result: SeriesResult = cached[1]
            return SeriesResult(
                name=result.name,
                params=dict(result.params),
                version=result.version,
                times=list(result.times),
                values=list(result.values),
                quality=result.quality,
                source=result.source,
                coverage_start=result.coverage_start,
                detail=result.detail,
            )
        self.misses += 1

        indicator = entry.build(spec.params, interval_ms=interval_ms)
        status, reason = capability(
            spec.name,
            identity.market_type,
            identity.data_source,
            exchange=identity.exchange,
            available_bars=len(candles),
            min_bars=indicator.min_bars,
        )
        quality = _CAP_QUALITY.get(status, QUALITY_PARTIAL)
        detail = reason

        values = indicator.warmup(candles)
        if len(candles) < indicator.min_bars:
            values = [None] * len(candles)
            if quality in (QUALITY_OK, QUALITY_PARTIAL):
                quality = QUALITY_INSUFFICIENT
                detail = f"历史不足：{len(candles)} < {indicator.min_bars}"

        # 指标自身可解释的质量提示（例如 anchored VWAP 缺 anchor_ts、
        # session 模式回退 day_utc）。参数问题比"看起来 ok"更严格。
        hint = entry.quality_hint(indicator) if entry.quality_hint is not None else None
        if hint is not None:
            hint_quality, hint_detail = hint
            if hint_quality == QUALITY_INSUFFICIENT or quality == QUALITY_OK:
                quality = hint_quality
                if hint_detail:
                    detail = hint_detail
            elif hint_detail and hint_detail not in detail:
                detail = f"{detail}；{hint_detail}" if detail else hint_detail

        # 值层面的质量升级：预热窗口之外的值为空是真问题，不能报 ok。
        # 结构类指标（BOS/CHoCH/FVG/摆动点）只在确认点输出，属稀疏输出，跳过。
        if candles and not entry.sparse and quality not in (QUALITY_UNSUPPORTED, QUALITY_ERROR, QUALITY_STALE):
            start = max(0, indicator.min_bars - 1)
            eligible = values[start:]
            nulls = sum(1 for value in eligible if value is None)
            if eligible and nulls == len(eligible):
                quality = QUALITY_INSUFFICIENT
                if not detail:
                    detail = f"无可计算值：{len(eligible)} 根全部为空"
            elif nulls:
                if quality == QUALITY_OK:
                    quality = QUALITY_PARTIAL
                gap = f"部分值为空：{nulls}/{len(eligible)}"
                if gap not in detail:
                    detail = f"{detail}；{gap}" if detail else gap

        result = SeriesResult(
            name=spec.name,
            params=dict(spec.params),
            version=indicator.version,
            times=indicator.get_times(),
            values=values,
            quality=quality,
            source=identity.data_source,
            coverage_start=candles[0].ts if candles else None,
            detail=detail,
        )
        self._results[key] = (version, result)
        self._evict()
        return SeriesResult(
            name=result.name,
            params=dict(result.params),
            version=result.version,
            times=list(result.times),
            values=list(result.values),
            quality=result.quality,
            source=result.source,
            coverage_start=result.coverage_start,
            detail=result.detail,
        )

    # ---------------------------------------------------------------- 维护

    def _evict(self) -> None:
        while len(self._results) > self.max_results:
            oldest = next(iter(self._results))
            self._results.pop(oldest, None)

    def invalidate(self, identity: Optional[SeriesIdentity] = None) -> int:
        if identity is None:
            count = len(self._results)
            self._results.clear()
            return count
        prefix = identity.key()
        dead = [k for k in self._results if k[: len(prefix)] == prefix]
        for key in dead:
            self._results.pop(key, None)
        return len(dead)

    def stats(self) -> dict:
        total = self.hits + self.misses
        return {
            "results": len(self._results),
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 4) if total else 0.0,
            "pool": self.pool.stats(),
        }


def build_indicator(name: str, params: dict[str, Any], interval_ms: Optional[int] = None) -> Indicator:
    entry = REGISTRY.get(name)
    if entry is None:
        raise KeyError(f"未知指标: {name}")
    return entry.build(params, interval_ms=interval_ms)
