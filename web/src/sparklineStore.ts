import { useSyncExternalStore } from "react";
import { useApp } from "./store";
import {
  appendSparkSample, SPARK_SAMPLE_MS, SPARK_WINDOW_MS,
  type SparkSample,
} from "./sparkline";

const histories = new Map<string, SparkSample[]>();
const EMPTY: SparkSample[] = [];
let pinnedKeys = new Set<string>();
let timer: number | undefined;
let version = 0;
const listeners = new Set<() => void>();

function emit() {
  version += 1;
  for (const listener of listeners) listener();
}

function sample() {
  const state = useApp.getState();
  const now = Date.now();
  const cutoff = now - SPARK_WINDOW_MS;
  let changed = false;
  for (const key of pinnedKeys) {
    const previous = histories.get(key) ?? [];
    const pruned = previous.filter((item) => item.recvAt >= cutoff);
    let next = pruned;
    const tick = state.ticks[key];
    if (state.connected && state.snapshotAt > 0 && tick
      && tick.price != null && Number.isFinite(Number(tick.price)) && Number(tick.price) > 0
      && tick.data_status === "live") {
      const ts = Number(tick.ts_exchange || tick.ts_recv || 0);
      if (ts > 0) {
        next = appendSparkSample(pruned, {
          ts,
          price: Number(tick.price),
          source: String(tick.source || ""),
          recvAt: now,
        }, now);
      }
    }
    if (next.length !== previous.length || next !== previous) {
      histories.set(key, next);
      changed = true;
    }
  }
  if (changed) emit();
}

export function setPinnedKeys(keys: Iterable<string>) {
  const next = new Set(keys);
  for (const key of [...histories.keys()]) {
    if (!next.has(key)) histories.delete(key);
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
