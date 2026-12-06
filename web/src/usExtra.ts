/**
 * 收藏页美股附加行情的纯合并逻辑。
 *
 * 两类展示口径：
 * - 美股正股（global_stock + us）：盘前/盘后/夜盘「标签 + 价格 + 涨跌幅」；
 * - 美股合约（binance_tradifi）：只显示相对对应正股的涨跌幅（无文字标签）。
 *
 * 防闪烁：单次轮询没拿到数据时不直接丢弃条目。
 * - 本次有当前时段有效值 → 用当前值；
 * - 休市（`regular`/`closed`）或本次为空 → 用后端 `last` 里的「最近一次扩展时段」
 *   行情，标记 `stale` 并带 `quote_date`；该条目不受 5 分钟 TTL 影响；
 * - 响应顶层 `session` 为 `regular` / `closed` 说明扩展时段确实结束 → 删除（仅对非 stale 条目）；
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
  /** true = 休市兜底的历史扩展行情，不是实时数据；不参与 5 分钟 TTL。 */
  stale?: boolean;
  /** 历史扩展行情的行情日期（MM-DD），仅 stale 时有值。 */
  quoteDate?: string;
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
  /** 最近一次扩展时段行情（休市兜底），带 quote_date。 */
  last?: Record<string, ExtendedRow & { quote_date?: unknown }>;
}

export interface MergeUsExtraInput {
  keys: UsExtraKeySpec[];
  premiumData: PremiumResponse | null;
  extendedData: ExtendedResponse | null;
  /** 最近一次扩展时段行情；通常与 extendedData 同源。 */
  lastData: ExtendedResponse | null;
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
  const { keys, premiumData, extendedData, lastData, now } = input;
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
          stale: false,
        };
      } else {
        // 当前时段没有数据：退回后端给的「最近一次扩展时段」历史行情。
        // 历史值必须带日期并标记 stale，展示上弱化，绝不能伪装成实时。
        const last = lastData?.last?.[key];
        const lastSession = last?.session;
        const lastPct = finite(last?.change_pct);
        const lastPrice = finite(last?.price);
        if (typeof lastSession === "string" && EXTENDED_SESSIONS.has(lastSession)
            && lastPct != null && lastPrice != null) {
          const date = last?.quote_date;
          updated = {
            kind,
            premium: null,
            extended: { session: lastSession as ExtendedSession, change_pct: lastPct, price: lastPrice },
            updatedAt: now,
            stale: true,
            ...(typeof date === "string" && date ? { quoteDate: date } : {}),
          };
        }
      }
    }

    if (updated) {
      next[key] = updated;
      continue;
    }
    // 本次没拿到有效值：时段确实结束就删除；否则保留上一帧。
    if (!previous) continue;
    // 历史兜底条目不参与 5 分钟 TTL：它本来就是旧数据，等下次拿到实时值再替换。
    if (previous.stale) {
      next[key] = previous;
      continue;
    }
    if (sessionEnded) continue;
    if (now - previous.updatedAt > STALE_TTL_MS) continue;
    next[key] = previous;
  }

  return next;
}
