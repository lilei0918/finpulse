/** 前端指标引擎：结果缓存 + 多图共享。 */

import type { Indicator } from "./base";
import { REGISTRY, capability } from "./registry";
import type { Candle, IndicatorResult, SeriesIdentity } from "./types";

export interface IndicatorSpec {
  name: string;
  params?: Record<string, unknown>;
}

export function specLabel(spec: IndicatorSpec): string {
  const params = spec.params ?? {};
  const keys = Object.keys(params);
  if (keys.length === 0) return spec.name;
  if (keys.length === 1 && keys[0] === "period") return `${spec.name}:${params.period}`;
  return `${spec.name}:${keys.sort().map((k) => `${k}=${params[k]}`).join(",")}`;
}

export function paramsHash(params: Record<string, unknown>): string {
  const canonical = JSON.stringify(
    Object.keys(params)
      .sort()
      .map((k) => [k, params[k]]),
  );
  let hash = 5381;
  for (let i = 0; i < canonical.length; i += 1) {
    hash = ((hash << 5) + hash + canonical.charCodeAt(i)) | 0;
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}

export function identityKey(identity: SeriesIdentity): string {
  return [
    identity.exchange,
    identity.marketType,
    identity.instrumentId,
    identity.timeframe,
    identity.dataSource,
    identity.sessionConfig ?? "default",
  ].join("|");
}

interface CacheEntry {
  dataVersion: string;
  result: IndicatorResult;
}

/** 把末根 OHLCV 拼进版本串；null/undefined/NaN 统一用 "null" 占位。 */
function versionField(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "null";
  return String(value);
}

export class IndicatorEngine {
  private cache = new Map<string, CacheEntry>();
  private hits = 0;
  private misses = 0;

  constructor(private readonly maxResults = 256) {}

  build(spec: IndicatorSpec, intervalMs?: number): Indicator {
    const entry = REGISTRY[spec.name];
    if (!entry) throw new Error(`未知指标: ${spec.name}`);
    return entry.build(spec.params ?? {}, intervalMs);
  }

  series(
    identity: SeriesIdentity,
    specs: IndicatorSpec[],
    candles: Candle[],
    intervalMs?: number,
  ): Record<string, IndicatorResult> {
    const out: Record<string, IndicatorResult> = {};
    for (const spec of specs) out[specLabel(spec)] = this.one(identity, spec, candles, intervalMs);
    return out;
  }

  snapshot(
    identity: SeriesIdentity,
    specs: IndicatorSpec[],
    candles: Candle[],
    intervalMs?: number,
  ): Record<string, unknown> {
    const results = this.series(identity, specs, candles, intervalMs);
    const values: Record<string, unknown> = {};
    for (const [label, result] of Object.entries(results)) {
      values[label] = {
        value: result.values.length ? result.values[result.values.length - 1] : null,
        quality: result.quality,
        version: result.version,
      };
    }
    return {
      identity,
      ts: candles.length ? candles[candles.length - 1].ts : null,
      values,
    };
  }

  invalidate(identity?: SeriesIdentity): number {
    if (!identity) {
      const count = this.cache.size;
      this.cache.clear();
      return count;
    }
    const prefix = `${identityKey(identity)}|`;
    let removed = 0;
    for (const key of Array.from(this.cache.keys())) {
      if (key.startsWith(prefix)) {
        this.cache.delete(key);
        removed += 1;
      }
    }
    return removed;
  }

  stats(): { results: number; hits: number; misses: number; hitRate: number } {
    const total = this.hits + this.misses;
    return {
      results: this.cache.size,
      hits: this.hits,
      misses: this.misses,
      hitRate: total ? this.hits / total : 0,
    };
  }

  private one(
    identity: SeriesIdentity,
    spec: IndicatorSpec,
    candles: Candle[],
    intervalMs?: number,
  ): IndicatorResult {
    const entry = REGISTRY[spec.name];
    if (!entry) {
      return {
        name: spec.name,
        params: {},
        version: 0,
        times: [],
        values: [],
        quality: "unsupported",
        detail: "未知指标",
      };
    }

    const params = spec.params ?? {};
    const indicator = entry.build(params, intervalMs);
    const key = `${identityKey(identity)}|${spec.name}|${paramsHash(params)}|${indicator.version}`;
    // 与后端 data_version 对齐：末根未收盘的 close/high/low/volume 变化必须重算。
    const last = candles.length ? candles[candles.length - 1] : null;
    const dataVersion = [
      String(candles.length),
      versionField(last?.ts ?? 0),
      versionField(last?.close),
      versionField(last?.high),
      versionField(last?.low),
      versionField(last?.volume),
    ].join(":");
    const cached = this.cache.get(key);
    if (cached && cached.dataVersion === dataVersion) {
      this.hits += 1;
      return { ...cached.result, times: cached.result.times.slice(), values: cached.result.values.slice() };
    }
    this.misses += 1;

    const cap = capability(
      spec.name,
      identity.marketType,
      identity.dataSource,
      candles.length,
      indicator.minBars,
    );
    let quality: IndicatorResult["quality"] = "ok";
    let detail = "";
    if (cap.status === "INSUFFICIENT") quality = "insufficient";
    else if (cap.status !== "SUPPORTED") quality = "partial";
    if (cap.status !== "SUPPORTED") detail = cap.reason;

    let values = indicator.warmup(candles);
    if (candles.length < indicator.minBars) {
      values = candles.map(() => null);
      if (quality === "ok") {
        quality = "insufficient";
        detail = `历史不足：${candles.length} < ${indicator.minBars}`;
      }
    }

    const result: IndicatorResult = {
      name: spec.name,
      params: { ...params },
      version: indicator.version,
      times: indicator.getTimes(),
      values,
      quality,
      detail,
    };
    this.cache.set(key, { dataVersion, result });
    this.evict();
    return { ...result, times: result.times.slice(), values: result.values.slice() };
  }

  private evict(): void {
    while (this.cache.size > this.maxResults) {
      const oldest = this.cache.keys().next();
      if (oldest.done) break;
      this.cache.delete(oldest.value);
    }
  }
}
