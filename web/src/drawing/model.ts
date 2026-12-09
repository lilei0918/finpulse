/**
 * 图表绘图对象：数据模型与纯逻辑。
 *
 * 设计约束（来自任务书 §2）：
 * - 按「交易所 + 标的 + 周期」分开保存，切换品种不会串图；
 * - 只存数据（时间 + 价格），不存像素，窗口缩放/改尺寸后自动重算位置；
 * - 所有几何计算是纯函数，便于单测；渲染层只负责投影。
 */
import { readJson, writeJson } from "../storage";

export type DrawKind = "hline" | "trend" | "ray" | "rect" | "fib" | "measure";

/** 一个绘图锚点：t = K 线时间（**秒**，与 Lightweight Charts 的 time 轴一致），p = 价格。 */
export interface DrawPoint {
  t: number;
  p: number;
}

export interface Drawing {
  id: string;
  kind: DrawKind;
  points: DrawPoint[];
  color: string;
  /** 锁定后不可拖动、不可删除（防误触），但仍显示。 */
  locked: boolean;
  hidden: boolean;
}

export interface DrawingDoc {
  version: 1;
  items: Drawing[];
}

export const DRAW_VERSION = 1;
const KEY_PREFIX = "finpulse_drawings_v1";

/** 每个周期单独一套：画在 5m 上的趋势线不应该出现在 4h 上。 */
export function drawKey(exchange: string, symbol: string, interval: string): string {
  return `${KEY_PREFIX}|${exchange || "unknown"}@${symbol}@${interval}`;
}

/** 需要两个锚点的工具；水平线只有一个。 */
export function needsTwoPoints(kind: DrawKind): boolean {
  return kind !== "hline";
}

export const DRAW_TOOLS: { kind: DrawKind; label: string; hint: string }[] = [
  { kind: "hline", label: "水平线", hint: "点一下放置水平价线（支撑/阻力）" },
  { kind: "trend", label: "趋势线", hint: "拖出两点连线" },
  { kind: "ray", label: "射线", hint: "从第一点穿过第二点向右延伸" },
  { kind: "rect", label: "矩形", hint: "拖出一个价格区间" },
  { kind: "fib", label: "斐波那契", hint: "拖出高低点，自动 0/23.6/38.2/50/61.8/78.6/100%" },
  { kind: "measure", label: "测量", hint: "拖出两点，显示涨跌幅、价差与 K 线根数" },
];

export function emptyDoc(): DrawingDoc {
  return { version: DRAW_VERSION, items: [] };
}

function clampPoint(point: unknown): DrawPoint | null {
  if (!point || typeof point !== "object") return null;
  const t = Number((point as DrawPoint).t);
  const p = Number((point as DrawPoint).p);
  if (!Number.isFinite(t) || !Number.isFinite(p)) return null;
  return { t, p };
}

/** 收敛任意来源的数据：坏点、未知类型、重复 id 一律丢掉，绝不猜测。 */
export function sanitizeDoc(raw: unknown): DrawingDoc {
  const source = raw && typeof raw === "object" ? (raw as Partial<DrawingDoc>) : {};
  const items: Drawing[] = [];
  const seen = new Set<string>();
  for (const entry of Array.isArray(source.items) ? source.items : []) {
    if (!entry || typeof entry !== "object") continue;
    const item = entry as Partial<Drawing>;
    const kind = item.kind as DrawKind;
    if (!DRAW_TOOLS.some((tool) => tool.kind === kind)) continue;
    const points = (Array.isArray(item.points) ? item.points : [])
      .map(clampPoint)
      .filter((point): point is DrawPoint => point !== null);
    if (points.length !== (needsTwoPoints(kind) ? 2 : 1)) continue;
    const id = typeof item.id === "string" && item.id ? item.id : newId();
    if (seen.has(id)) continue;
    seen.add(id);
    items.push({
      id,
      kind,
      points,
      color: typeof item.color === "string" && item.color ? item.color : "#4da3ff",
      locked: item.locked === true,
      hidden: item.hidden === true,
    });
  }
  return { version: DRAW_VERSION, items };
}

export function loadDrawings(key: string): Drawing[] {
  return sanitizeDoc(readJson<unknown>(key, emptyDoc())).items;
}

export function saveDrawings(key: string, items: Drawing[]): void {
  writeJson(key, { version: DRAW_VERSION, items });
}

export function newId(): string {
  try {
    return `d-${crypto.randomUUID()}`;
  } catch {
    return `d-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
  }
}

/** 斐波那契回撤位（0 在高点、1 在低点；顺序与 TradingView 一致）。 */
export const FIB_RATIOS = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1] as const;

export function fibLevels(points: DrawPoint[]): { ratio: number; price: number }[] {
  if (points.length < 2) return [];
  const a = points[0].p;
  const b = points[1].p;
  return FIB_RATIOS.map((ratio) => ({ ratio, price: a + (b - a) * ratio }));
}

export interface MeasureStats {
  delta: number;
  pct: number;
  /** 两个锚点之间的时间跨度（秒，与 t 同单位）。 */
  spanT: number;
}

/** 两点测量：价差、涨跌幅、跨度。barCount 由调用方按周期换算，避免模型层依赖周期表。 */
export function measureStats(points: DrawPoint[]): MeasureStats | null {
  if (points.length < 2) return null;
  const [a, b] = points;
  if (!Number.isFinite(a.p) || !Number.isFinite(b.p) || a.p === 0) return null;
  return {
    delta: b.p - a.p,
    pct: ((b.p - a.p) / a.p) * 100,
    spanT: Math.abs(b.t - a.t),
  };
}

/** 射线：从 a 过 b 延伸到画布右边界，返回右边界上的交点。 */
export function rayPoint(a: DrawPoint, b: DrawPoint,
                         project: (p: DrawPoint) => { x: number; y: number },
                         right: number): { x: number; y: number } {
  const pa = project(a);
  const pb = project(b);
  if (pb.x === pa.x) return { x: right, y: pb.y };
  const slope = (pb.y - pa.y) / (pb.x - pa.x);
  return { x: right, y: pa.y + slope * (right - pa.x) };
}

/** 点是否落在矩形内（用于选择/拖动命中）。 */
export function insideRect(x: number, y: number, x1: number, y1: number, x2: number, y2: number): boolean {
  return x >= Math.min(x1, x2) - 3 && x <= Math.max(x1, x2) + 3
    && y >= Math.min(y1, y2) - 3 && y <= Math.max(y1, y2) + 3;
}

/** 点到线段的距离（命中容差用）。 */
export function distanceToSegment(x: number, y: number,
                                   x1: number, y1: number, x2: number, y2: number): number {
  const dx = x2 - x1;
  const dy = y2 - y1;
  const lenSq = dx * dx + dy * dy;
  if (lenSq === 0) return Math.hypot(x - x1, y - y1);
  let t = ((x - x1) * dx + (y - y1) * dy) / lenSq;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(x - (x1 + t * dx), y - (y1 + t * dy));
}
