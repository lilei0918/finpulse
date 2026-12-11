/**
 * 有界的 K 线响应缓存。
 *
 * 布局在「四图 / 单图」之间切换时，ChartPanel 会卸载再挂载；如果没有客户端
 * 缓存，每次都会重新请求 4–5 份历史。这里按 数据源/标的/周期/数量 复用同一
 * 份响应，挂载后仍由 WebSocket 增量更新最新一根。
 */
import { fetchKlines, type KlineResult } from "./api";

interface Entry {
  result: KlineResult;
  ts: number;
}

const CACHE = new Map<string, Entry>();
const MAX_ENTRIES = 48;
const TTL_MS = 120_000;

function keyOf(item: { source: string; symbol: string }, interval: string, limit: number): string {
  return `${item.source}|${item.symbol}|${interval}|${limit}`;
}

export async function fetchKlinesCached(
  item: { source: string; symbol: string },
  interval: string,
  limit: number,
  signal?: AbortSignal,
): Promise<KlineResult> {
  const key = keyOf(item, interval, limit);
  const now = Date.now();
  const hit = CACHE.get(key);
  if (hit && now - hit.ts <= TTL_MS) {
    CACHE.delete(key);
    CACHE.set(key, hit); // LRU touch
    return { ...hit.result, cache: "client-memory" };
  }
  const result = await fetchKlines(item, interval, limit, signal);
  CACHE.delete(key);
  CACHE.set(key, { result, ts: Date.now() });
  while (CACHE.size > MAX_ENTRIES) {
    const oldest = CACHE.keys().next().value;
    if (oldest == null) break;
    CACHE.delete(oldest);
  }
  return result;
}

export function clearKlineCache(): void {
  CACHE.clear();
}
