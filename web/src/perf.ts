import { useRef } from "react";

type PerfState = {
  startedAt: number;
  renders: Record<string, number>;
  snapshots: number;
  lastSnapshot: { server_ts: number; applied_at: number; epoch: number; total: number; changed: number } | null;
};

declare global {
  interface Window {
    __FINPULSE_PERF__?: boolean;
    __finpulsePerf?: PerfState;
  }
}

function state(): PerfState | null {
  if (typeof window === "undefined" || !window.__FINPULSE_PERF__) return null;
  if (!window.__finpulsePerf) {
    window.__finpulsePerf = {
      startedAt: performance.now(),
      renders: {},
      snapshots: 0,
      lastSnapshot: null,
    };
  }
  return window.__finpulsePerf;
}

/** 仅在 URL 已注入 window.__FINPULSE_PERF__ 时计数，生产默认零开销。 */
export function useRenderCount(name: string): void {
  const count = useRef(0);
  count.current += 1;
  const perf = state();
  if (perf) perf.renders[name] = (perf.renders[name] || 0) + 1;
}

export function markSnapshot(serverTs: number, total: number, changed: number): void {
  const perf = state();
  if (!perf) return;
  perf.snapshots += 1;
  perf.lastSnapshot = {
    server_ts: Number(serverTs) || 0,
    applied_at: performance.now(),
    epoch: Date.now(),
    total,
    changed,
  };
}
