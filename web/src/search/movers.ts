/**
 * 异动条的纯逻辑：成交额增量跟踪 + 排序。
 *
 * 为什么需要 `TurnoverTracker`：`extra.turnover` 是**累计口径**（加密=滚动 24h
 * 成交额，A股=当日累计，美股=成交量×价），跨市场绝对值不可比，且累计值本身
 * 不含「突增」信息。所以按 4 秒采样一次，用「当前 − 5 分钟前基准」得到增量。
 *
 * 为什么展示无量纲占比而不是 `x` 倍率：倍率需要「历史 5 分钟均值」做分母，
 * 而三个市场的分母含义不同，硬算会得到不可比的数字。`surge = Δ5m ÷ 累计成交额`
 * 是「最近 5 分钟成交额占该标的当前累计成交额的比例」，跨市场可比，也不需要
 * 后端为每个市场额外维护基线（那会动 `app/store.py` 热路径）。
 *
 * 本文件不 import 任何模块，可被 `node --test` 直接单测。
 */

/** 5 分钟基准窗口。 */
export const BASE_WINDOW_MS = 300_000;
/** 采样保留窗口：6 分钟（基准允许落在 5–6 分钟之间，与后端 change_5m 容差一致）。 */
export const SAMPLE_WINDOW_MS = 360_000;
/** 最小采样间隔：与 `quoteClock` 的 4 秒节拍一致。 */
export const MIN_SAMPLE_GAP_MS = 4_000;
/** 采样上限（6 分钟 / 4 秒 ≈ 90，留一倍余量防止节拍抖动堆积）。 */
const MAX_SAMPLES = 180;

/** 异动条一行所需的输入（派生自 ticks + turnover + 采样增量）。 */
export interface MoverInput {
  key: string;
  symbol: string;
  label: string;
  /** `extra.change_5m`；缺失为 null（不参与排序、不显示 0）。 */
  change5m: number | null;
  /** `extra.turnover` 累计口径；缺失为 null。 */
  turnover: number | null;
  /** Δ5m ÷ max(turnover, ε)；无 5 分钟基准时为 null。 */
  surge: number | null;
}

/** 异动条一行。 */
export interface MoverRow {
  kind: "up" | "down" | "surge";
  input: MoverInput;
  pinned: boolean;
}

interface TrackerSample {
  ts: number;
  values: Record<string, number>;
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/**
 * 成交额增量跟踪器：保留 6 分钟采样窗口，只给出基准落在 [5min, 6min] 的增量。
 *
 * 冷启动 1 分钟内没有基准，`delta()` 返回空对象——调用方据此显示「积累中」，
 * 而不是把缺失值当 0。
 */
export class TurnoverTracker {
  private readonly windowMs: number;
  private readonly minGapMs: number;
  private samples: TrackerSample[] = [];

  constructor(windowMs: number = SAMPLE_WINDOW_MS, minGapMs: number = MIN_SAMPLE_GAP_MS) {
    this.windowMs = windowMs > 0 ? windowMs : SAMPLE_WINDOW_MS;
    this.minGapMs = minGapMs > 0 ? minGapMs : MIN_SAMPLE_GAP_MS;
  }

  /** 当前保留的采样数（调试 / 测试用）。 */
  get size(): number {
    return this.samples.length;
  }

  clear(): void {
    this.samples = [];
  }

  /**
   * 记一次采样。
   *
   * 比 `minGapMs` 更密的调用直接丢弃（React 19 严格模式会重复执行 `useMemo`，
   * 这里的节流让重复执行变成幂等），时间回退的采样也丢弃。
   */
  sample(ts: number, values: Record<string, number>): void {
    if (!isFiniteNumber(ts)) return;
    const last = this.samples[this.samples.length - 1];
    if (last && ts - last.ts < this.minGapMs) return;
    const snapshot: Record<string, number> = {};
    for (const [key, value] of Object.entries(values || {})) {
      if (isFiniteNumber(value)) snapshot[key] = value;
    }
    this.samples.push({ ts, values: snapshot });
    const cutoff = ts - this.windowMs;
    while (this.samples.length > 2 && this.samples[1].ts <= cutoff) this.samples.shift();
    if (this.samples.length > MAX_SAMPLES) this.samples.splice(0, this.samples.length - MAX_SAMPLES);
  }

  /**
   * 返回 `key → 当前累计成交额 − 5 分钟前累计成交额`。
   *
   * 基准取「年龄落在 [5min, 6min] 且离 5 分钟最近」的那次采样；没有这样的基准，
   * 该 key 不出现在结果里（缺失即 null，不用 0 填充）。
   */
  delta(ts: number): Record<string, number> {
    const current = this.samples[this.samples.length - 1];
    if (!current) return {};
    const now = isFiniteNumber(ts) ? ts : current.ts;
    let base: TrackerSample | null = null;
    for (let i = this.samples.length - 1; i >= 0; i -= 1) {
      const age = now - this.samples[i].ts;
      if (age >= BASE_WINDOW_MS && age <= this.windowMs) {
        base = this.samples[i];
        break;
      }
      if (age > this.windowMs) break;
    }
    if (!base) return {};
    const out: Record<string, number> = {};
    for (const [key, value] of Object.entries(current.values)) {
      const previous = base.values[key];
      if (!isFiniteNumber(previous)) continue;
      out[key] = value - previous;
    }
    return out;
  }
}

function kindFor(input: MoverInput): "up" | "down" {
  return isFiniteNumber(input.change5m) && input.change5m < 0 ? "down" : "up";
}

function byKey(a: MoverInput, b: MoverInput): number {
  return a.key < b.key ? -1 : a.key > b.key ? 1 : 0;
}

/**
 * 排序：pin 优先（按 pins 顺序）→ |change_5m| 前 `up` 个 → surge 前 `surge` 个。
 *
 * - `change5m` 为 null 的标的不参与涨跌榜（不显示 0.00%）；
 * - `surge` 为 null 或 <= 0 的标的不参与放量榜；
 * - pin 的标的不会被后面两榜重复插入。
 */
export function topMovers(rows: MoverInput[], pins: string[], up = 3, surge = 2): MoverRow[] {
  const byKeyMap = new Map<string, MoverInput>();
  for (const row of rows) byKeyMap.set(row.key, row);
  const used = new Set<string>();
  const out: MoverRow[] = [];

  for (const key of pins) {
    const input = byKeyMap.get(key);
    if (!input || used.has(key)) continue;
    used.add(key);
    out.push({ kind: kindFor(input), input, pinned: true });
  }

  const candidates = rows.filter((row) => !used.has(row.key));

  const changes = candidates
    .filter((row) => isFiniteNumber(row.change5m))
    .sort((a, b) => Math.abs(b.change5m as number) - Math.abs(a.change5m as number) || byKey(a, b))
    .slice(0, Math.max(0, Math.floor(up)));
  for (const input of changes) {
    used.add(input.key);
    out.push({ kind: kindFor(input), input, pinned: false });
  }

  const surges = candidates
    .filter((row) => !used.has(row.key) && isFiniteNumber(row.surge) && row.surge > 0)
    .sort((a, b) => (b.surge as number) - (a.surge as number) || byKey(a, b))
    .slice(0, Math.max(0, Math.floor(surge)));
  for (const input of surges) {
    used.add(input.key);
    out.push({ kind: "surge", input, pinned: false });
  }

  return out;
}
