import { fetchKlineHealth } from "./api";
import type { KlineHealthPayload } from "./types";

/**
 * K 线数据健康状态的共享轮询。
 *
 * 设计约束（对齐前端性能红线）：
 * - 多个图表面板可能同时订阅同一个 (symbol, interval)，但**只发一份请求**；
 * - 轮询节奏由全局定时器统一驱动，新增订阅不会拉高请求频率；
 * - 组件用 useSyncExternalStore 订阅，快照对象按引用缓存，避免重复渲染。
 */

const POLL_INTERVAL_MS = 20_000;

interface Entry {
  payload: KlineHealthPayload | null;
  error: string | null;
  updatedAt: number;
}

const cache = new Map<string, Entry>();
const listeners = new Map<string, Set<() => void>>();
const inflight = new Set<string>();
let timer: number | null = null;
let lastPollAt = 0;

function keyOf(symbol: string, interval: string, market = "futures") {
  return `${symbol}|${interval}|${market}`;
}

function emit(key: string) {
  const set = listeners.get(key);
  if (!set) return;
  for (const fn of set) fn();
}

function snapshotOf(key: string): Entry {
  let entry = cache.get(key);
  if (!entry) {
    entry = { payload: null, error: null, updatedAt: 0 };
    cache.set(key, entry);
  }
  return entry;
}

async function refresh(key: string, symbol: string, interval: string, market: string) {
  if (inflight.has(key)) return;
  inflight.add(key);
  try {
    const payload = await fetchKlineHealth(symbol, interval, market);
    cache.set(key, { payload, error: null, updatedAt: Date.now() });
  } catch (err) {
    const prev = snapshotOf(key);
    cache.set(key, { ...prev, error: err instanceof Error ? err.message : String(err) });
  } finally {
    inflight.delete(key);
    emit(key);
  }
}

function ensureTimer() {
  if (timer !== null) return;
  timer = window.setInterval(() => {
    const now = Date.now();
    if (now - lastPollAt < POLL_INTERVAL_MS) return;
    lastPollAt = now;
    for (const [key, set] of listeners.entries()) {
      if (set.size === 0) continue;
      const [symbol, interval, market] = key.split("|");
      void refresh(key, symbol, interval, market || "futures");
    }
  }, 5_000);
}

export function subscribeKlineHealth(symbol: string, interval: string, onChange: () => void,
                                     market = "futures"): () => void {
  const key = keyOf(symbol, interval, market);
  let set = listeners.get(key);
  if (!set) {
    set = new Set();
    listeners.set(key, set);
  }
  set.add(onChange);
  ensureTimer();
  void refresh(key, symbol, interval, market);
  return () => {
    const current = listeners.get(key);
    if (!current) return;
    current.delete(onChange);
    if (current.size === 0) listeners.delete(key);
  };
}

export function getKlineHealthSnapshot(symbol: string, interval: string,
                                       market = "futures"): Entry {
  return snapshotOf(keyOf(symbol, interval, market));
}

/** 从健康载荷里取出指定标的/周期的完整性条目。 */
export function pickIntegrity(payload: KlineHealthPayload | null, symbol: string, interval: string) {
  // 防御形状不匹配：端点换过口径（单序列对象 vs 聚合 items），
  // 少一个 Array.isArray 就让每个图表在 render 里抛 find of undefined，
  // 整块 K 线白屏——这种"数据接口变了、图表崩了"必须在这里兜住。
  if (!payload || !Array.isArray(payload.items)) return null;
  return payload.items.find((i) => i.symbol === symbol && i.interval === interval) || null;
}
