/**
 * 收藏页美股附加行情的纯合并逻辑。
 *
 * 两类展示口径：
 * - 美股正股（global_stock + us）：盘前/盘后/夜盘「标签 + 价格 + 涨跌幅」；
 * - 美股合约（binance_tradifi）：只显示相对对应正股的涨跌幅（无文字标签）。
 *
 * 防闪烁：单次轮询没拿到数据时不直接丢弃条目。
 * - 响应顶层 `session` 为 `regular` / `closed` 说明扩展时段确实结束 → 删除；
 * - 其余情况（`pre`/`post`/`overnight` 但本次为空、`unknown`、请求失败）→ 保留上一帧；
 * - 保留超过 `STALE_TTL_MS`（5 分钟）没有新值则丢弃，避免长期展示过期价格。
 *
 * 该模块不依赖 React / store，便于 node 单测直接 require 编译产物。
 */

export type ExtendedSession = "pre" | "post" | "overnight";
export type MarketSession = ExtendedSession | "regular" | "closed" | "unknown";
export type UsExtraKind = "stock" | "contract";

export interface UsExtendedQuote {
  session: ExtendedSession;
  change_pct: number;
  price: number;
}

export interface UsExtra {
  kind: UsExtraKind;
  /** 合约：相对对应正股的涨跌幅（%）；正股为 null。 */
  premium: number | null;
  /** 正股：扩展时段行情；合约为 null。 */
  extended: UsExtendedQuote | null;
  /** 最近一次拿到有效值的时间（epoch ms），用于 5 分钟过期。 */
  updatedAt: number;
}

export interface UsExtraKeySpec {
  key: string;
  kind: UsExtraKind;
}

interface PremiumRow {
  premium_pct?: unknown;
}
interface ExtendedRow {
  session?: unknown;
  change_pct?: unknown;
  price?: unknown;
}

export interface PremiumResponse {
  items?: Record<string, PremiumRow>;
}
export interface ExtendedResponse {
  session?: unknown;
  items?: Record<string, ExtendedRow>;
}

export interface MergeUsExtraInput {
  keys: UsExtraKeySpec[];
  premiumData: PremiumResponse | null;
  extendedData: ExtendedResponse | null;
  now: number;
}

export const STALE_TTL_MS = 5 * 60_000;

const EXTENDED_SESSIONS = new Set<string>(["pre", "post", "overnight"]);
const FINISHED_SESSIONS = new Set<string>(["regular", "closed"]);

function finite(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** 只接受已知时段字符串，其余（含缺失）一律按 `unknown` 处理。 */
export function normalizeSession(value: unknown): MarketSession {
  if (typeof value === "string" && (EXTENDED_SESSIONS.has(value) || FINISHED_SESSIONS.has(value) || value === "unknown")) {
    return value as MarketSession;
  }
  return "unknown";
}

/**
 * 把一次轮询结果合并进上一帧。返回新对象，不修改 `prev`。
 */
export function mergeUsExtra(prev: Record<string, UsExtra>, input: MergeUsExtraInput): Record<string, UsExtra> {
  const { keys, premiumData, extendedData, now } = input;
  const serverSession = normalizeSession(extendedData?.session);
  const sessionEnded = serverSession === "regular" || serverSession === "closed";
  const next: Record<string, UsExtra> = {};

  for (const { key, kind } of keys) {
    const previous = prev[key];
    let updated: UsExtra | null = null;

    if (kind === "contract") {
      const pct = finite(premiumData?.items?.[key]?.premium_pct);
      if (pct != null) {
        updated = { kind, premium: pct, extended: null, updatedAt: now };
      }
    } else {
      const row = extendedData?.items?.[key];
      const session = row?.session;
      const pct = finite(row?.change_pct);
      const price = finite(row?.price);
      // 正股要显示价格：price 缺失即视为无效，绝不显示半条行情。
      if (typeof session === "string" && EXTENDED_SESSIONS.has(session) && pct != null && price != null) {
        updated = {
          kind,
          premium: null,
          extended: { session: session as ExtendedSession, change_pct: pct, price },
          updatedAt: now,
        };
      }
    }

    if (updated) {
      next[key] = updated;
      continue;
    }
    // 本次没拿到有效值：时段确实结束就删除；否则保留上一帧。
    if (!previous) continue;
    if (sessionEnded) continue;
    if (now - previous.updatedAt > STALE_TTL_MS) continue;
    next[key] = previous;
  }

  return next;
}
