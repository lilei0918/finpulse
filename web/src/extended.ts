import type { Tick } from "./types";

export interface ExtendedQuote {
  session: "pre" | "post";
  price: number;
  change_pct: number;
  regular_price?: number;
  ts?: number;
}

/** 盘前/盘后扩展行情；只有美股在对应时段才会由后端写入。 */
export function extendedOf(tick?: Tick | null): ExtendedQuote | null {
  const raw = tick?.extra?.extended;
  if (!raw || (raw.session !== "pre" && raw.session !== "post")) return null;
  if (typeof raw.change_pct !== "number" || typeof raw.price !== "number") return null;
  return raw as ExtendedQuote;
}

export function extendedLabel(session: ExtendedQuote["session"]): string {
  return session === "pre" ? "盘前" : "盘后";
}


/** WatchTick 只带 primitive 字段，避免每笔 tick 的对象引用变化触发列表重渲染。 */
export function extendedOfWatch(tick?: {
  extended_session?: "pre" | "post";
  extended_price?: number;
  extended_change_pct?: number;
  extended_regular_price?: number;
}): ExtendedQuote | null {
  const session = tick?.extended_session;
  const price = tick?.extended_price;
  const change = tick?.extended_change_pct;
  if ((session !== "pre" && session !== "post") || typeof price !== "number" || typeof change !== "number") {
    return null;
  }
  return { session, price, change_pct: change, regular_price: tick?.extended_regular_price };
}
