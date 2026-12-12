export type SessionBoundaryKind = "open" | "close" | "pre" | "post" | "night";

export interface SessionBoundary {
  ts: number;
  kind: SessionBoundaryKind;
}

export const US_23H_START_MS = 1_796_608_800_000;

const TZ: Record<"CN" | "HK" | "US", string> = {
  CN: "Asia/Shanghai",
  HK: "Asia/Hong_Kong",
  US: "America/New_York",
};

const FORMATTERS = new Map<string, Intl.DateTimeFormat>();
function formatter(tz: string): Intl.DateTimeFormat {
  let value = FORMATTERS.get(tz);
  if (!value) {
    value = new Intl.DateTimeFormat("en-GB", {
      timeZone: tz, weekday: "short", year: "numeric", month: "2-digit",
      day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
      hourCycle: "h23",
    });
    FORMATTERS.set(tz, value);
  }
  return value;
}

function partsAt(ms: number, tz: string) {
  const parts = formatter(tz).formatToParts(new Date(ms));
  const get = (type: string) => parts.find((part) => part.type === type)?.value || "";
  return {
    year: Number(get("year")), month: Number(get("month")), day: Number(get("day")),
    weekday: get("weekday"),
  };
}

function wallTimeToUtcMs(date: { year: number; month: number; day: number }, minutes: number, tz: string): number {
  const target = Date.UTC(date.year, date.month - 1, date.day, Math.floor(minutes / 60), minutes % 60);
  const fmt = formatter(tz);
  let guess = target;
  for (let i = 0; i < 3; i += 1) {
    const parts = fmt.formatToParts(new Date(guess));
    const get = (type: string) => Number(parts.find((part) => part.type === type)?.value || 0);
    const asUtc = Date.UTC(get("year"), get("month") - 1, get("day"), get("hour"), get("minute"), get("second"));
    const delta = target - asUtc;
    if (delta === 0) break;
    guess += delta;
  }
  return guess;
}

/**
 * 生成给定时间窗口内的股票时段边界。
 *
 * 关键：夜盘边界只由「边界时间本身是否 >= 23/5 生效时刻」决定，
 * 与查看当天的系统日期无关；回看旧行情不会突然多出夜盘刻线。
 */
export function buildSessionBoundaries(
  market: "CN" | "HK" | "US",
  startMs: number,
  endMs: number,
): SessionBoundary[] {
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs) || endMs < startMs) return [];
  const tz = TZ[market];
  const base: { minutes: number; kind: SessionBoundaryKind }[] = market === "US"
    ? [
        { minutes: 4 * 60, kind: "pre" },
        { minutes: 9 * 60 + 30, kind: "open" },
        { minutes: 16 * 60, kind: "close" },
        { minutes: 20 * 60, kind: "post" },
      ]
    : [
        { minutes: 9 * 60 + 30, kind: "open" },
        { minutes: (market === "CN" ? 15 : 16) * 60, kind: "close" },
      ];
  const result: SessionBoundary[] = [];
  const seen = new Set<string>();
  const first = startMs - 86_400_000;
  const last = endMs + 86_400_000;
  for (let cursor = first; cursor <= last; cursor += 86_400_000) {
    const date = partsAt(cursor, tz);
    if (date.weekday === "Sat") continue;
    if (market !== "US" && date.weekday === "Sun") continue;
    const entries = [...base];
    if (market === "US") {
      const night = wallTimeToUtcMs(date, 21 * 60, tz);
      if (night >= US_23H_START_MS) entries.push({ minutes: 21 * 60, kind: "night" });
    }
    for (const entry of entries) {
      if (market === "US" && date.weekday === "Sun" && entry.kind !== "night") continue;
      if (market === "US" && date.weekday === "Fri" && entry.kind === "night") continue;
      const ts = Math.round(wallTimeToUtcMs(date, entry.minutes, tz) / 1000);
      if (ts < startMs / 1000 || ts > endMs / 1000) continue;
      const key = `${ts}:${entry.kind}`;
      if (seen.has(key)) continue;
      seen.add(key);
      result.push({ ts, kind: entry.kind });
    }
  }
  return result.sort((a, b) => a.ts - b.ts);
}

/**
 * 标的自带的交易时段市场。
 *
 * 不能只看 `source`：币安的美股/港股**永续**是 `source: binance_tradifi`
 * 且 `market: us_perp`，它们 24 小时连续交易，但用户仍需要看"底层股票什么时候开盘"。
 * 所以按 market 判定，永续与现货一视同仁。
 */
export function sessionMarketOf(item: { market?: string; source?: string }): "CN" | "HK" | "US" | null {
  const market = String(item.market || "");
  if (item.source === "cn_stock" || market === "cn" || market === "cn_perp") return "CN";
  if (market === "hk" || market === "hk_perp") return "HK";
  if (item.source === "global_stock" || market === "us" || market === "us_perp") return "US";
  return null;
}
