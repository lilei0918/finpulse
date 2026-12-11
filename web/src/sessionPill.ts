/**
 * 时段判定：把 `MarketSessionRow` 翻译成"当前能不能交易、下一个边界还有多久"。
 *
 * 两个坑（都踩过）：
 * 1. `item.market` 是小写 `crypto`，而 `marketLabel()` 的键是大写 `CRYPTO`，
 *    直接回退会把 "crypto" 原样显示出来 → 这里用独立 MARKET_TEXT。
 * 2. TradFi 永续（NVDAUSDT 这类）`item.market` 也是 crypto，但用户关心的是
 *    **正股时段**。直接按 crypto 映射会永远显示"24h 全天候"，把"美股盘前还有
 *    多久开盘"这条真正有用的信息藏掉 → 识别 tradfi 后按 us 取时段。
 */
import { marketLabel } from "./classification";
import { tradfiItemFor } from "./tradfi";
import type { MarketSessionRow, MetaItem, SessionCode } from "./types";

export const SESSION_TEXT: Record<SessionCode, string> = {
  "24x7": "24h",
  pre: "盘前",
  regular: "盘中",
  post: "盘后",
  overnight: "夜盘",
  closed: "已收盘",
  unknown: "时段未知",
};

/** 倒计时指向哪个动作。 */
const NEXT_ACTION: Record<SessionCode, string> = {
  "24x7": "",
  pre: "开盘",
  regular: "收盘",
  post: "结束",
  overnight: "结束",
  closed: "开盘",
  unknown: "",
};

const MARKET_TO_SESSION: Record<string, string> = {
  crypto: "crypto", us: "us", cn: "cn", hk: "hk",
};

const MARKET_TEXT: Record<string, string> = {
  crypto: "加密", us: "美股", cn: "A股", hk: "港股", jp: "日股", kr: "韩股",
};

export interface SessionInfo {
  /** 是否 TradFi 永续（合约 24h，但要看正股时段）。 */
  tradfi: boolean;
  /** 展示用市场名：加密 / 美股永续 / A股 … */
  venue: string;
  session: SessionCode | null;
  nextTs: number | null;
  /** 倒计时动作：开盘 / 收盘 / 结束。 */
  nextAction: string;
  /** 剩余毫秒；无边界时为 null。 */
  remainMs: number | null;
}

export function sessionOf(
  item: MetaItem | undefined,
  rows: MarketSessionRow[] | null,
  now: number,
): SessionInfo {
  const empty: SessionInfo = {
    tradfi: false, venue: "", session: null, nextTs: null,
    nextAction: "", remainMs: null,
  };
  if (!item) return empty;

  const tradfi = Boolean(tradfiItemFor(item.key));
  const marketKey = String(item.market || "").toLowerCase();
  const venue = tradfi
    ? "美股永续"
    : (MARKET_TEXT[marketKey] || (item.market ? marketLabel(item.market) : ""));

  const key = tradfi ? "us" : MARKET_TO_SESSION[marketKey];
  const row = key ? (rows || []).find((r) => r.market === key) : undefined;
  const session = (row?.session ?? null) as SessionCode | null;
  const nextTs = row?.next_change_ts ?? null;
  const remainMs = nextTs != null ? nextTs - now : null;

  return {
    tradfi,
    venue,
    session,
    nextTs,
    nextAction: session ? NEXT_ACTION[session] : "",
    remainMs,
  };
}

/** `10 分 25 秒` / `1 小时 5 分`。 */
export function remainText(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (hours > 0) return `${hours} 小时 ${minutes} 分`;
  return `${minutes} 分 ${seconds} 秒`;
}
