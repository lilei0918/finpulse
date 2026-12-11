/**
 * 有界的 K 线历史缓存。
 *
 * 只服务「布局卸载后重新挂载」这一个场景：短期复用同一份历史快照，避免四图/
 * 单图往返重复请求。尾部 5 秒轮询、显式 retry 与补洞必须由调用方绕过缓存
 * （见 Chart.tsx 的 useCache 判定），否则旧尾部会覆盖新 WS 末根。
 *
 * 依赖通过工厂注入，便于用假时钟与可控 fetch 做数据新鲜度/取消回归。
 */
import { fetchKlines, type KlineResult } from "./api";

export interface KlineFetchItem {
  source: string;
  symbol: string;
}

export type KlineFetcher = (
  item: KlineFetchItem,
  interval: string,
  limit: number,
  signal?: AbortSignal,
) => Promise<KlineResult>;

interface Entry {
  result: KlineResult;
  ts: number;
}

export interface KlineCacheOptions {
  fetcher?: KlineFetcher;
  ttlMs?: number;
  maxEntries?: number;
  now?: () => number;
}

export interface KlineCache {
  fetch(item: KlineFetchItem, interval: string, limit: number, signal?: AbortSignal): Promise<KlineResult>;
  remember(item: KlineFetchItem, interval: string, limit: number, result: KlineResult): void;
  /** 把 5 秒尾部的新 bar 合并进已缓存历史，只更新实际来源匹配的档位。 */
  mergeTail(item: KlineFetchItem, interval: string, bars: number[][], source?: string): void;
  clear(): void;
  size(): number;
}

const DEFAULT_TTL_MS = 120_000;
const DEFAULT_MAX_ENTRIES = 48;

export function klineCacheKey(item: KlineFetchItem, interval: string, limit: number): string {
  return `${item.source}|${item.symbol}|${interval}|${limit}`;
}

/** 同标的的 Binance / OKX / 股票来源不能互相污染；local/stream 标签归同一家族。 */
export function klineSourceFamily(source: string | null | undefined): string {
  const value = String(source || "").toLowerCase();
  if (value.startsWith("okx")) return "okx";
  if (value.startsWith("binance")) return "binance";
  if (value.startsWith("tencent")) return "tencent";
  if (value.startsWith("yahoo")) return "yahoo";
  return value || "unknown";
}

/**
 * ChartPanel 是否允许命中缓存。只有「首次历史加载」允许；尾部轮询、retry、
 * klineEpoch 补洞都必须直连。
 */
export function shouldReuseHistory(
  history: boolean,
  retry: number,
  klineEpoch: number,
  force = false,
): boolean {
  return history && !force && retry === 0 && klineEpoch === 0;
}

export function createKlineCache(options: KlineCacheOptions = {}): KlineCache {
  const fetcher = options.fetcher ?? fetchKlines;
  const ttlMs = options.ttlMs ?? DEFAULT_TTL_MS;
  const maxEntries = options.maxEntries ?? DEFAULT_MAX_ENTRIES;
  const now = options.now ?? Date.now;
  const cache = new Map<string, Entry>();
  const invalidateIncompatible = (prefix: string, source: string) => {
    const family = klineSourceFamily(source);
    for (const key of [...cache.keys()]) {
      if (!key.startsWith(prefix)) continue;
      const entry = cache.get(key);
      if (entry && klineSourceFamily(entry.result.source) !== family) cache.delete(key);
    }
  };

  return {
    async fetch(item, interval, limit, signal) {
      const key = klineCacheKey(item, interval, limit);
      const hit = cache.get(key);
      if (hit && now() - hit.ts < ttlMs) {
        cache.delete(key);
        cache.set(key, hit); // LRU touch
        return { ...hit.result, cache: "client-memory", cachedAt: hit.ts };
      }
      const result = await fetcher(item, interval, limit, signal);
      // 取消/失败的请求已在 fetcher 抛出；这里只缓存完整成功响应。
      invalidateIncompatible(`${item.source}|${item.symbol}|${interval}|`, result.source);
      cache.delete(key);
      cache.set(key, { result, ts: now() });
      while (cache.size > maxEntries) {
        const oldest = cache.keys().next().value;
        if (oldest == null) break;
        cache.delete(oldest);
      }
      return result;
    },
    remember(item, interval, limit, result) {
      const key = klineCacheKey(item, interval, limit);
      invalidateIncompatible(`${item.source}|${item.symbol}|${interval}|`, result.source);
      cache.delete(key);
      cache.set(key, { result, ts: now() });
      while (cache.size > maxEntries) {
        const oldest = cache.keys().next().value;
        if (oldest == null) break;
        cache.delete(oldest);
      }
    },
    mergeTail(item, interval, bars, source) {
      const prefix = `${item.source}|${item.symbol}|${interval}|`;
      const family = source == null ? null : klineSourceFamily(source);
      for (const [key, entry] of cache) {
        if (!key.startsWith(prefix)) continue;
        if (family != null && klineSourceFamily(entry.result.source) !== family) {
          // 换源后的尾部已经属于新来源，其他长度的旧来源快照必须失效，
          // 否则“全部”仍会把旧交易所的 20000 档当成当前序列。
          cache.delete(key);
          continue;
        }
        const byTime = new Map<number, number[]>();
        for (const bar of entry.result.bars) {
          byTime.set(Math.floor(Number(bar[0]) / 1000), bar);
        }
        for (const bar of bars) {
          byTime.set(Math.floor(Number(bar[0]) / 1000), bar);
        }
        const merged = [...byTime.entries()].sort((a, b) => a[0] - b[0])
          .slice(-entry.result.bars.length).map(([, bar]) => bar);
        entry.result = { ...entry.result, bars: merged };
        entry.ts = now();
      }
    },
    clear() { cache.clear(); },
    size() { return cache.size; },
  };
}

export interface KlineRequestMode {
  /** 首次历史 / 布局恢复，还是 5 秒尾部刷新。 */
  history: boolean;
  /** ChartPanel 的显式重连次数；>0 必须绕过缓存。 */
  retry: number;
  /** 跳根/乱序补洞 epoch；>0 必须绕过缓存。 */
  klineEpoch: number;
  /** 换源/断流后要求整段恢复，必须绕过缓存。 */
  force?: boolean;
  /** 调用方在来源校验/WS 修正后再写缓存；此模式下 loader 不自动 remember。 */
  noWrite?: boolean;
}

export type KlineLoader = (
  item: KlineFetchItem,
  interval: string,
  limit: number,
  mode: KlineRequestMode,
  signal?: AbortSignal,
) => Promise<KlineResult>;

/** 组合缓存读取策略；尾部/retry/补洞走 fresh，并把成功历史写回供布局恢复。 */
export function createKlineLoader(
  cache: KlineCache,
  fresh: KlineFetcher = fetchKlines,
): KlineLoader {
  return async (item, interval, limit, mode, signal) => {
    if (shouldReuseHistory(mode.history, mode.retry, mode.klineEpoch, mode.force)) {
      return cache.fetch(item, interval, limit, signal);
    }
    const result = await fresh(item, interval, limit, signal);
    if (mode.history && !mode.noWrite) cache.remember(item, interval, limit, result);
    return result;
  };
}

const shared = createKlineCache();
const sharedLoader = createKlineLoader(shared);

export function fetchKlinesForChart(
  item: KlineFetchItem,
  interval: string,
  limit: number,
  mode: KlineRequestMode,
  signal?: AbortSignal,
): Promise<KlineResult> {
  return sharedLoader(item, interval, limit, mode, signal);
}

/** 尾部成功响应合并进历史快照；不改变读取策略，只避免布局恢复时旧历史触发补洞。 */
export function mergeKlineTail(
  item: KlineFetchItem,
  interval: string,
  bars: number[][],
  source?: string,
): void {
  shared.mergeTail(item, interval, bars, source);
}

export function fetchKlinesCached(
  item: KlineFetchItem,
  interval: string,
  limit: number,
  signal?: AbortSignal,
): Promise<KlineResult> {
  return shared.fetch(item, interval, limit, signal);
}

/** 绕过读取的新鲜历史（retry/补洞）仍写入缓存，供随后布局恢复复用。 */
export function rememberKlineHistory(
  item: KlineFetchItem,
  interval: string,
  limit: number,
  result: KlineResult,
): void {
  shared.remember(item, interval, limit, result);
}

export function clearKlineCache(): void {
  shared.clear();
}
