/**
 * 金融组件的纯逻辑：方向、实时性分级、迷你走势几何。
 *
 * 不依赖 React / DOM / store，由 web/scripts/test-ui-finance.cjs 直接在 node 里测。
 * 数据真实性规则（AGENTS.md §3.2）在这里落到代码：
 * - 缺失值是 null，不是 0；
 * - 走势图遇到缺口就断开，不插值、不连线。
 */

export type Direction = "up" | "down" | "flat";

/** 缺失返回 null（调用方显示「—」且不上涨跌色）；0 是 flat，不是缺失。 */
export function directionOf(value: number | null | undefined): Direction | null {
  if (value == null || !Number.isFinite(value)) return null;
  if (value > 0) return "up";
  if (value < 0) return "down";
  return "flat";
}

/** DESIGN.md §5.8 的七类实时性。 */
export type FreshnessLevel = "live" | "poll" | "delayed" | "closed" | "stale" | "offline" | "unknown";

export const FRESHNESS_LABEL: Record<FreshnessLevel, string> = {
  live: "LIVE",
  poll: "POLL",
  delayed: "DELAYED",
  closed: "CLOSED",
  stale: "STALE",
  offline: "OFFLINE",
  unknown: "UNKNOWN",
};

export const FRESHNESS_TEXT: Record<FreshnessLevel, string> = {
  live: "实时",
  poll: "轮询",
  delayed: "延迟",
  closed: "休市",
  stale: "过期",
  offline: "断线",
  unknown: "未知",
};

export interface FreshnessInput {
  /** 后端给的行情状态：live / delayed / source_offline / no_data / closed。 */
  dataStatus?: string | null;
  /** 后端判定的过期标记。 */
  stale?: boolean | null;
  /** 数据源连接是否在线；undefined 表示不知道（不当作在线）。 */
  sourceConnected?: boolean | null;
  /** 传输方式：推送还是轮询。不知道就不传。 */
  transport?: "push" | "poll" | null;
  /** 是否有过任何一笔行情。 */
  hasData?: boolean;
}

/**
 * 实时性分级。优先级：断线 > 休市 > 无数据 > 过期 > 延迟 > 实时/轮询。
 *
 * 连接状态与行情实时性分开判断：连接在线但行情过期 → STALE，不是 LIVE；
 * 连接状态未知且没有行情 → UNKNOWN，不乐观地显示 LIVE。
 */
export function freshnessOf(input: FreshnessInput): FreshnessLevel {
  const status = input.dataStatus ?? null;
  if (input.sourceConnected === false || status === "source_offline") return "offline";
  if (status === "closed") return "closed";
  if (status === "no_data" || input.hasData === false) return "unknown";
  if (input.stale) return "stale";
  if (status === "delayed") return "delayed";
  if (status === "live") return input.transport === "poll" ? "poll" : "live";
  return "unknown";
}

/** 数据年龄：`850ms` / `12s` / `3m` / `2h` / `5d`；缺失或负数返回「—」。 */
export function ageText(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return "—";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  const seconds = ms / 1000;
  if (seconds < 60) return `${seconds < 10 ? seconds.toFixed(1) : Math.round(seconds)}s`;
  const minutes = seconds / 60;
  if (minutes < 60) return `${Math.floor(minutes)}m`;
  const hours = minutes / 60;
  if (hours < 48) return `${Math.floor(hours)}h`;
  return `${Math.floor(hours / 24)}d`;
}

export interface SparkPath {
  /** 每段一条 polyline 的 points；缺口处分段。 */
  segments: string[];
  /** 首尾有效值的方向；有效点不足 2 个时为 null。 */
  direction: Direction | null;
  /** 有效点数量。 */
  count: number;
}

/**
 * 把一列读数变成 SVG polyline。
 *
 * - `null` / 非有限数是缺口：在此断开成两段，**不插值**；
 * - 单独一个被缺口包围的点画不成线，丢弃该段（不画成一个点冒充走势）；
 * - x 按下标等距（调用方保证采样等间隔），y 取全体有效值的 min–max。
 */
export function buildSparkPath(values: readonly (number | null | undefined)[], width: number, height: number): SparkPath {
  const valid: number[] = [];
  for (const value of values) if (value != null && Number.isFinite(value)) valid.push(value);
  if (valid.length < 2 || values.length < 2) return { segments: [], direction: null, count: valid.length };
  let min = valid[0], max = valid[0];
  for (const value of valid) { if (value < min) min = value; if (value > max) max = value; }
  const stepX = (width - 2) / (values.length - 1);
  const toY = (value: number) => (max === min ? height / 2 : height - 1 - ((value - min) / (max - min)) * (height - 2));
  const segments: string[] = [];
  let current: string[] = [];
  const flush = () => { if (current.length >= 2) segments.push(current.join(" ")); current = []; };
  values.forEach((value, index) => {
    if (value == null || !Number.isFinite(value)) { flush(); return; }
    current.push(`${(1 + index * stepX).toFixed(1)},${toY(value).toFixed(1)}`);
  });
  flush();
  return { segments, direction: directionOf(valid[valid.length - 1] - valid[0]), count: valid.length };
}
