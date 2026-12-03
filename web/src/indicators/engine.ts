/** 前端指标引擎：结果缓存 + 多图共享。 */

import type { Indicator } from "./base";
import { REGISTRY, capability, type Capability } from "./registry";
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

/** 能力枚举 → 结果质量。UNSUPPORTED / NOT_IMPLEMENTED 原样透传为 unsupported。 */
const CAP_QUALITY: Record<Capability, IndicatorResult["quality"]> = {
  SUPPORTED: "ok",
  PARTIAL: "partial",
  STALE: "stale",
  INSUFFICIENT: "insufficient",
  UNSUPPORTED: "unsupported",
  NOT_IMPLEMENTED: "unsupported",
  ERROR: "error",
};

/** 把末根 OHLCV 拼进版本串；null/undefined/NaN 统一用 "null" 占位。 */
function versionField(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "null";
  return String(value);
}

/** 单根 K 线的指纹：OHLCV + 成交量口径列（CVD 依赖 taker 列）。 */
function candleFingerprint(candle: Candle): string {
  return [
    String(candle.ts),
    versionField(candle.open),
    versionField(candle.high),
    versionField(candle.low),
    versionField(candle.close),
    versionField(candle.volume),
    versionField(candle.quoteVolume),
    versionField(candle.takerBuyBase),
    versionField(candle.takerBuyQuote),
  ].join(",");
}

/** 整段历史的双路 FNV-1a 滚动摘要（O(n)，与 Python 侧同一思路）。 */
function historyDigest(candles: Candle[]): string {
  let h1 = 0x811c9dc5;
  let h2 = 0x9e3779b9;
  for (const candle of candles) {
    const text = candleFingerprint(candle);
    for (let i = 0; i < text.length; i += 1) {
      const code = text.charCodeAt(i);
      h1 = Math.imul(h1 ^ code, 0x01000193) >>> 0;
      h2 = Math.imul(h2 ^ code, 0x85ebca6b) >>> 0;
    }
    // 分隔符：避免 ["1","23"] 与 ["12","3"] 拼接后摘要相同。
    h1 = Math.imul(h1 ^ 0x2f, 0x01000193) >>> 0;
    h2 = Math.imul(h2 ^ 0x2f, 0x85ebca6b) >>> 0;
  }
  return `${h1.toString(16)}:${h2.toString(16)}`;
}

/** 数据版本：根数 + 首根 ts + 全历史摘要 + 末根 OHLCV。 */
function dataVersionOf(candles: Candle[]): string {
  if (!candles.length) return "0:0:0";
  const first = candles[0];
  const last = candles[candles.length - 1];
  return [
    String(candles.length),
    String(first.ts),
    historyDigest(candles),
    versionField(last.ts),
    versionField(last.open),
    versionField(last.high),
    versionField(last.low),
    versionField(last.close),
    versionField(last.volume),
  ].join(":");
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
      // PLANNED 指标（oi/liquidation/funding）用能力判定拿可解释原因。
      const cap = capability(spec.name, identity.marketType, identity.dataSource);
      return {
        name: spec.name,
        params: {},
        version: 0,
        times: [],
        values: [],
        quality: CAP_QUALITY[cap.status] ?? "unsupported",
        detail: cap.reason || "未知指标",
      };
    }

    const params = spec.params ?? {};
    const indicator = entry.build(params, intervalMs);
    const key = `${identityKey(identity)}|${spec.name}|${paramsHash(params)}|${indicator.version}`;
    // 对整段历史取滚动摘要：历史中段修正、末根未收盘变化、taker 列变化
    // 都会改变版本串，避免同长度同末根的旧缓存被误命中。
    const dataVersion = dataVersionOf(candles);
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
    let quality: IndicatorResult["quality"] = CAP_QUALITY[cap.status] ?? "partial";
    let detail = cap.reason;

    let values = indicator.warmup(candles);
    if (candles.length < indicator.minBars) {
      values = candles.map(() => null);
      if (quality === "ok" || quality === "partial") {
        quality = "insufficient";
        detail = `历史不足：${candles.length} < ${indicator.minBars}`;
      }
    }

    // 指标自身的质量提示（anchored 缺 anchor_ts、session 回退 day_utc 等）。
    const hint = entry.qualityHint?.(indicator) ?? null;
    if (hint) {
      if (hint.quality === "insufficient" || quality === "ok") {
        quality = hint.quality;
        if (hint.detail) detail = hint.detail;
      } else if (hint.detail && !detail.includes(hint.detail)) {
        detail = detail ? `${detail}；${hint.detail}` : hint.detail;
      }
    }

    // 值层面的质量升级：预热窗口之外的值全空 → insufficient；
    // 部分为空 → partial。结构类指标只在确认点输出，sparse 跳过。
    if (
      candles.length > 0 &&
      !entry.sparse &&
      quality !== "unsupported" &&
      quality !== "error" &&
      quality !== "stale"
    ) {
      const start = Math.max(0, indicator.minBars - 1);
      const eligible = values.slice(start);
      const nulls = eligible.filter((value) => value === null || value === undefined).length;
      if (eligible.length > 0 && nulls === eligible.length) {
        quality = "insufficient";
        if (!detail) detail = `无可计算值：${eligible.length} 根全部为空`;
      } else if (nulls > 0) {
        if (quality === "ok") quality = "partial";
        const gap = `部分值为空：${nulls}/${eligible.length}`;
        if (!detail.includes(gap)) detail = detail ? `${detail}；${gap}` : gap;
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
