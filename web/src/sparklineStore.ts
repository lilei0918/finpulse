import { useSyncExternalStore } from "react";
import { useApp } from "./store";
import {
  appendSparkSample, connectionBreak, pruneSparkSamples, SPARK_MAX_KEYS, SPARK_SAMPLE_MS,
  type SparkSample,
} from "./sparkline";

const histories = new Map<string, SparkSample[]>();
const EMPTY: SparkSample[] = [];
let pinnedKeys = new Set<string>();
const breakPending = new Set<string>();
let timer: number | undefined;
let unsubscribeConnection: (() => void) | undefined;
let version = 0;
const listeners = new Set<() => void>();

function emit() {
  version += 1;
  for (const listener of listeners) listener();
}

function sample() {
  const state = useApp.getState();
  const now = Date.now();
  const healthy = state.connected && state.snapshotAt > 0;
  let changed = false;
  for (const key of pinnedKeys) {
    const previous = histories.get(key) ?? [];
    let next = pruneSparkSamples(previous, now);
    const tick = state.ticks[key];
    const quality = state.tickQuality[key];
    const live = healthy && tick && tick.data_status === "live"
      && tick.price != null && Number.isFinite(Number(tick.price)) && Number(tick.price) > 0;
    if (!live) {
      // 断线/休市/缺报价：下一笔有效样本前插入断点，不能跨断线连线。
      breakPending.add(key);
      if (next !== previous) { histories.set(key, next); changed = true; }
      continue;
    }
    const ts = Number(quality?.ts_exchange || quality?.ts_recv || tick.ts_recv || 0);
    if (!(ts > 0)) {
      breakPending.add(key);
      if (next !== previous) { histories.set(key, next); changed = true; }
      continue;
    }
    const last = next[next.length - 1];
    if (last && ts <= last.ts) {
      if (next !== previous) { histories.set(key, next); changed = true; }
      continue;
    }
    const broken = breakPending.delete(key) || Boolean(last && last.source !== tick.source);
    next = appendSparkSample(next, {
      ts,
      price: Number(tick.price),
      source: String(tick.source || ""),
      recvAt: now,
      break: broken,
    }, now);
    if (next !== previous) { histories.set(key, next); changed = true; }
  }
  if (changed) emit();
}

function ensureConnectionWatcher() {
  if (unsubscribeConnection) return;
  unsubscribeConnection = useApp.subscribe((state, previous) => {
    if (!connectionBreak(previous.connected, state.connected)) return;
    // 五秒采样之间也可能完成一次断开+重连；store 状态入口必须留下断点。
    for (const key of pinnedKeys) breakPending.add(key);
  });
}

export function setPinnedKeys(keys: Iterable<string>) {
  ensureConnectionWatcher();
  // 总采样键有上限，避免大量置顶时 histories 和行渲染无界增长。
  const next = new Set([...keys].slice(0, SPARK_MAX_KEYS));
  for (const key of [...histories.keys()]) {
    if (!next.has(key)) {
      histories.delete(key);
      breakPending.delete(key);
    }
  }
  for (const key of next) {
    if (!histories.has(key)) histories.set(key, []);
  }
  pinnedKeys = next;
  if (next.size > 0) {
    if (timer === undefined) timer = window.setInterval(sample, SPARK_SAMPLE_MS);
    sample();
  } else if (timer !== undefined) {
    window.clearInterval(timer);
    timer = undefined;
  }
  emit();
}

export function getSparkSamples(key: string): SparkSample[] {
  return histories.get(key) ?? EMPTY;
}

export function subscribeSparkline(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function sparklineVersion(): number {
  return version;
}

export function usePinnedSparkline(key: string): SparkSample[] {
  return useSyncExternalStore(
    subscribeSparkline,
    () => getSparkSamples(key),
    () => EMPTY,
  );
}
