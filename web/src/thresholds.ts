export type ChangeThresholds = [number, number, number, number];

/** 4 档：加粗 / 左侧色条 / 增强背景 / 整行强调。可按市场覆盖。 */
export const DEFAULT_THRESHOLDS: Record<string, ChangeThresholds> = {
  default: [2, 4, 7, 10],
  crypto: [3, 5, 8, 12],
  us: [2, 4, 7, 10],
  hk: [3, 4, 7, 10],
  cn: [3, 5, 8, 10],
  us_perp: [2, 4, 7, 10],
};

const KEY = "finpulse_thresholds_v1";

let cached: Record<string, ChangeThresholds> | null = null;

function configured(): Record<string, ChangeThresholds> {
  if (cached) return cached;
  let value: Record<string, ChangeThresholds> = {};
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || "{}");
    if (raw && typeof raw === "object") value = raw;
  } catch { /* ignore */ }
  cached = value;
  return value;
}

export function thresholdsFor(market: string): ChangeThresholds {
  const saved = configured();
  const value = saved[market] || DEFAULT_THRESHOLDS[market] || DEFAULT_THRESHOLDS.default;
  return Array.isArray(value) && value.length === 4
    ? value as ChangeThresholds
    : DEFAULT_THRESHOLDS.default;
}

export function tierFor(value: number | null | undefined, market: string): 0 | 1 | 2 | 3 | 4 {
  if (value == null || !Number.isFinite(Number(value))) return 0;
  const abs = Math.abs(Number(value));
  const [t1, t2, t3, t4] = thresholdsFor(market);
  if (abs >= t4) return 4;
  if (abs >= t3) return 3;
  if (abs >= t2) return 2;
  if (abs >= t1) return 1;
  return 0;
}
