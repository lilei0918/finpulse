/** 交易模块的展示格式化。数字统一走这里，保证等宽、对齐与「不可用」口径一致。 */
import { parseNumber } from "./calc";

const EMPTY = "—";

export function fmtNum(value: string | number | null | undefined, dp = 2): string {
  const n = parseNumber(value ?? null);
  if (n == null) return EMPTY;
  return n.toLocaleString("en-US", { minimumFractionDigits: dp, maximumFractionDigits: dp });
}

/** 价格：按量级自动决定小数位，避免 0.00001234 被压成 0.00。 */
export function fmtPrice(value: string | number | null | undefined): string {
  const n = parseNumber(value ?? null);
  if (n == null) return EMPTY;
  const abs = Math.abs(n);
  const dp = abs >= 1000 ? 2 : abs >= 10 ? 2 : abs >= 1 ? 3 : abs >= 0.01 ? 5 : 8;
  return n.toLocaleString("en-US", { minimumFractionDigits: dp, maximumFractionDigits: dp });
}

export function fmtQty(value: string | number | null | undefined): string {
  const n = parseNumber(value ?? null);
  if (n == null) return EMPTY;
  return n.toLocaleString("en-US", { maximumFractionDigits: 6 });
}

export function fmtSigned(value: string | number | null | undefined, dp = 2): string {
  const n = parseNumber(value ?? null);
  if (n == null) return EMPTY;
  const text = Math.abs(n).toLocaleString("en-US", { minimumFractionDigits: dp, maximumFractionDigits: dp });
  return n > 0 ? `+${text}` : n < 0 ? `-${text}` : text;
}

export function fmtPct(value: string | number | null | undefined, dp = 2): string {
  const n = parseNumber(value ?? null);
  if (n == null) return EMPTY;
  return `${n.toFixed(dp)}%`;
}

export function fmtSignedPct(value: string | number | null | undefined, dp = 2): string {
  const n = parseNumber(value ?? null);
  if (n == null) return EMPTY;
  return `${n > 0 ? "+" : ""}${n.toFixed(dp)}%`;
}

/** 涨跌配色：正数=红（中国习惯），负数=绿。 */
export function toneClass(value: string | number | null | undefined): "up" | "down" | "" {
  const n = parseNumber(value ?? null);
  if (n == null || n === 0) return "";
  return n > 0 ? "up" : "down";
}

export function fmtTime(ts: number | null | undefined): string {
  if (!ts) return EMPTY;
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return EMPTY;
  return d.toLocaleString("zh-CN", { hour12: false, month: "2-digit", day: "2-digit",
                                     hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function fmtClock(ts: number | null | undefined): string {
  if (!ts) return EMPTY;
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return EMPTY;
  return d.toLocaleTimeString("zh-CN", { hour12: false });
}

export function fmtAgo(ts: number | null | undefined, now = Date.now()): string {
  if (!ts) return EMPTY;
  const delta = Math.max(0, now - ts);
  if (delta < 1000) return "刚刚";
  if (delta < 60_000) return `${Math.floor(delta / 1000)}s 前`;
  if (delta < 3_600_000) return `${Math.floor(delta / 60_000)}m 前`;
  return `${Math.floor(delta / 3_600_000)}h 前`;
}

/** 大数字压缩：12.3K / 4.5M，用于盘口与成交列。 */
export function fmtCompact(value: string | number | null | undefined): string {
  const n = parseNumber(value ?? null);
  if (n == null) return EMPTY;
  const abs = Math.abs(n);
  if (abs >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(2)}B`;
  if (abs >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (abs >= 10_000) return `${(n / 1_000).toFixed(1)}K`;
  return n.toLocaleString("en-US", { maximumFractionDigits: 4 });
}

export const ORDER_STATUS_LABEL: Record<string, string> = {
  CREATED: "已创建",
  VALIDATING: "校验中",
  SUBMITTING: "提交中",
  ACKNOWLEDGED: "已受理",
  OPEN: "挂单中",
  PARTIALLY_FILLED: "部分成交",
  FILLED: "已成交",
  CANCEL_PENDING: "撤单中",
  CANCELED: "已撤销",
  REJECTED: "已拒绝",
  EXPIRED: "已过期",
  UNKNOWN: "状态未知",
};

export type StatusTone = "open" | "ok" | "muted" | "error" | "warn";

export function orderStatusTone(status: string): StatusTone {
  switch (status) {
    case "FILLED": return "ok";
    case "REJECTED": return "error";
    case "UNKNOWN": return "warn";
    case "CANCELED":
    case "EXPIRED": return "muted";
    default: return "open";
  }
}

export function orderStatusLabel(status: string): string {
  return ORDER_STATUS_LABEL[status] || status;
}

export function isOpenStatus(status: string): boolean {
  return ["CREATED", "VALIDATING", "SUBMITTING", "ACKNOWLEDGED", "OPEN",
          "PARTIALLY_FILLED", "CANCEL_PENDING", "UNKNOWN"].includes(status);
}

export function isTerminalStatus(status: string): boolean {
  return ["FILLED", "CANCELED", "REJECTED", "EXPIRED"].includes(status);
}

export const CONDITIONAL_STATUS_LABEL: Record<string, string> = {
  ARMED: "监控中",
  TRIGGERED: "已触发",
  CANCELED: "已撤销",
  FAILED: "失败",
};

export function conditionalStatusLabel(status: string): string {
  return CONDITIONAL_STATUS_LABEL[status] || status;
}
