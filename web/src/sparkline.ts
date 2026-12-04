export interface SparkSample {
  /** 行情时间（毫秒，去重用）。 */
  ts: number;
  price: number;
  source: string;
  /** 本机采样时间（毫秒，5 分钟窗口用）。 */
  recvAt: number;
  /** 断线/休市/换源后的首点，绘制时在此断开。 */
  break?: boolean;
}

export interface SparkPoint {
  x: number;
  y: number;
}

export interface SparkGeometry {
  segments: SparkPoint[][];
  width: number;
  height: number;
}

export const SPARK_WINDOW_MS = 5 * 60_000;
export const SPARK_SAMPLE_MS = 5_000;
export const SPARK_MAX_SAMPLES = 120;
export const SPARK_GAP_MS = SPARK_SAMPLE_MS * 3;
export const SPARK_MAX_KEYS = 16;

/** 不改数据时返回原数组引用，避免置顶行在恒价/重复采样时无谓重渲染。 */
export function pruneSparkSamples(samples: readonly SparkSample[], now: number): SparkSample[] {
  if (samples.length === 0) return samples as SparkSample[];
  const cutoff = now - SPARK_WINDOW_MS;
  const firstKept = samples.findIndex((item) => item.recvAt >= cutoff);
  if (firstKept === 0) return samples as SparkSample[];
  if (firstKept < 0) return [];
  const kept = samples.slice(firstKept);
  return kept.length > SPARK_MAX_SAMPLES ? kept.slice(-SPARK_MAX_SAMPLES) : kept;
}

/** 追加低温采样：按行情时间去重，拒绝回退/重复时间戳，按本机 5 分钟窗口淘汰。 */
export function appendSparkSample(
  samples: readonly SparkSample[],
  sample: SparkSample,
  now = Date.now(),
): SparkSample[] {
  if (!Number.isFinite(sample.price) || sample.price <= 0) return samples as SparkSample[];
  if (!Number.isFinite(sample.ts) || sample.ts <= 0) return samples as SparkSample[];
  const last = samples[samples.length - 1];
  if (last && sample.ts <= last.ts) return samples as SparkSample[];
  const kept = pruneSparkSamples(samples, now);
  const next = [...kept, { ...sample, recvAt: now }];
  return next.length > SPARK_MAX_SAMPLES ? next.slice(-SPARK_MAX_SAMPLES) : next;
}

function breaks(previous: SparkSample, sample: SparkSample, gapMs: number): boolean {
  return Boolean(sample.break) || sample.source !== previous.source || sample.ts - previous.ts > gapMs;
}

/**
 * 生成迷你走势几何：按行情时间等距映射 x，断线/换源/时间跳跃处断开。
 * 少于 2 个点不画线，由调用方显示短横线。
 */
export function buildSparkGeometry(
  samples: readonly SparkSample[],
  width = 64,
  height = 18,
  gapMs = SPARK_GAP_MS,
): SparkGeometry {
  if (samples.length < 2) return { segments: [], width, height };
  const first = samples[0];
  const last = samples[samples.length - 1];
  const span = last.ts - first.ts;
  if (span <= 0) return { segments: [], width, height };
  const prices = samples.map((sample) => sample.price);
  const min = Math.min(...prices);
  const max = Math.max(...prices);
  const toY = (price: number) => max === min ? height / 2 : height - ((price - min) / (max - min)) * (height - 2) - 1;
  const segments: SparkPoint[][] = [];
  let current: SparkPoint[] = [];
  for (let index = 0; index < samples.length; index += 1) {
    const sample = samples[index];
    const point = {
      x: ((sample.ts - first.ts) / span) * (width - 2) + 1,
      y: toY(sample.price),
    };
    const previous = samples[index - 1];
    if (previous && breaks(previous, sample, gapMs)) {
      if (current.length > 0) segments.push(current);
      current = [];
    }
    current.push(point);
  }
  if (current.length > 0) segments.push(current);
  return { segments, width, height };
}

/** 最后一个连续段（同源、无断点、无时间跳跃）；用于标题和区间涨跌。 */
export function lastSparkSegment(samples: readonly SparkSample[], gapMs = SPARK_GAP_MS): SparkSample[] {
  if (samples.length === 0) return [];
  let start = samples.length - 1;
  while (start > 0) {
    if (breaks(samples[start - 1], samples[start], gapMs)) break;
    start -= 1;
  }
  return samples.slice(start);
}

/** 只比较最后一个连续段的区间涨跌。 */
export function sparkChange(samples: readonly SparkSample[], gapMs = SPARK_GAP_MS): number | null {
  const segment = lastSparkSegment(samples, gapMs);
  if (segment.length < 2) return null;
  const first = segment[0];
  const last = segment[segment.length - 1];
  if (first.price <= 0) return null;
  return (last.price / first.price - 1) * 100;
}

/** 连接状态变化本身就要在下一有效点分段，即使断连发生在两次 5 秒采样之间。 */
export function connectionBreak(previousConnected: boolean, connected: boolean): boolean {
  return previousConnected !== connected;
}
