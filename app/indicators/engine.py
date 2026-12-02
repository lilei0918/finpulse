"""指标引擎：批量计算、结果缓存与共享实例管理。"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Sequence

from .base import Indicator
from .cache import IndicatorPool
from .registry import REGISTRY, capability
from .types import (
    CAP_INSUFFICIENT,
    QUALITY_INSUFFICIENT,
    QUALITY_OK,
    QUALITY_PARTIAL,
    Candle,
    SeriesIdentity,
    SeriesResult,
)


def params_hash(params: dict[str, Any]) -> str:
    canonical = json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:12]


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

    结果缓存 key 包含完整身份 + 参数 + 公式版本 + 数据版本（K 线长度与末根
    OHLCV），数据源切换、历史修正与未收盘 K 线变动都会让旧条目自然失效。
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
            return SeriesResult(
                name=spec.name,
                params=dict(spec.params),
                version=0,
                times=[],
                values=[],
                quality="unsupported",
                detail="未知指标",
            )

        key = spec.cache_key(identity)
        # 末根 K 线未收盘时 close/high/low/volume 会持续变化，仅看长度与 ts
        # 会把上一根的指标值当成当前值返回，因此必须把 OHLCV 纳入版本。
        last = candles[-1] if candles else None
        data_version = (
            len(candles),
            last.ts if last is not None else 0,
            last.close if last is not None else None,
            last.high if last is not None else None,
            last.low if last is not None else None,
            last.volume if last is not None else None,
        )
        cached = self._results.get(key)
        if cached is not None and cached[0] == data_version:
            self.hits += 1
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
        quality = QUALITY_OK
        detail = ""
        if status == CAP_INSUFFICIENT:
            quality = QUALITY_INSUFFICIENT
            detail = reason
        elif status not in {"SUPPORTED"}:
            quality = QUALITY_PARTIAL
            detail = reason

        values = indicator.warmup(candles)
        if len(candles) < indicator.min_bars:
            values = [None] * len(candles)
            if quality == QUALITY_OK:
                quality = QUALITY_INSUFFICIENT
                detail = f"历史不足：{len(candles)} < {indicator.min_bars}"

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
        self._results[key] = (data_version, result)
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
