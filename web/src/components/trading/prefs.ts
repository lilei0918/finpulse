/** 交易工作区布局偏好：只保存「怎么摆」，不保存任何交易参数或密钥。 */
import { readJson, writeJson, STORAGE_KEYS } from "../../storage";

export const POSITION_COLUMNS = [
  "symbol", "side", "leverage", "qty", "entry", "mark", "margin", "notional",
  "pnl", "roe", "liq", "liqDist", "protection",
] as const;

export type PositionColumn = (typeof POSITION_COLUMNS)[number];

export interface SortState {
  key: string;
  dir: "asc" | "desc";
}

export interface TradingPrefs {
  version: 1;
  ticketWidth: number;
  riskWidth: number;
  bottomHeight: number;
  /** 右下「收藏」面板宽度（px）。 */
  favWidth: number;
  showRisk: boolean;
  hiddenPositionColumns: PositionColumn[];
  positionsSort: SortState | null;
  ordersSort: SortState | null;
}

export const TICKET_MIN = 300;
export const TICKET_MAX = 460;
export const RISK_MIN = 240;
export const RISK_MAX = 420;
export const BOTTOM_MIN = 160;
export const BOTTOM_MAX = 420;
export const FAV_MIN = 300;
export const FAV_MAX = 560;

export const DEFAULT_TRADING_PREFS: TradingPrefs = {
  version: 1,
  ticketWidth: 336,
  riskWidth: 300,
  bottomHeight: 220,
  favWidth: 400,
  showRisk: true,
  hiddenPositionColumns: [],
  positionsSort: null,
  ordersSort: null,
};

function num(value: unknown, fallback: number, min: number, max: number): number {
  const n = Number(value);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(max, Math.max(min, n));
}

/** 把任意来源（localStorage、旧版本、手改）的偏好收敛成合法值。 */
export function clampPrefs(raw: unknown): TradingPrefs {
  const stored = (raw && typeof raw === "object" ? raw : {}) as Partial<TradingPrefs>;
  const hidden = Array.isArray(stored.hiddenPositionColumns)
    ? stored.hiddenPositionColumns.filter(
        (key): key is PositionColumn => (POSITION_COLUMNS as readonly string[]).includes(String(key)),
      )
    : [];
  const sort = (value: unknown): SortState | null => {
    if (!value || typeof value !== "object") return null;
    const { key, dir } = value as Partial<SortState>;
    if (typeof key !== "string" || !key) return null;
    return { key, dir: dir === "asc" ? "asc" : "desc" };
  };
  return {
    version: 1,
    ticketWidth: num(stored.ticketWidth, DEFAULT_TRADING_PREFS.ticketWidth, TICKET_MIN, TICKET_MAX),
    riskWidth: num(stored.riskWidth, DEFAULT_TRADING_PREFS.riskWidth, RISK_MIN, RISK_MAX),
    bottomHeight: num(stored.bottomHeight, DEFAULT_TRADING_PREFS.bottomHeight, BOTTOM_MIN, BOTTOM_MAX),
    favWidth: num(stored.favWidth, DEFAULT_TRADING_PREFS.favWidth, FAV_MIN, FAV_MAX),
    showRisk: stored.showRisk !== false,
    hiddenPositionColumns: hidden,
    positionsSort: sort(stored.positionsSort),
    ordersSort: sort(stored.ordersSort),
  };
}

export function readTradingPrefs(): TradingPrefs {
  return clampPrefs(readJson<unknown>(STORAGE_KEYS.tradingUi, {}));
}

export function writeTradingPrefs(prefs: TradingPrefs): void {
  writeJson(STORAGE_KEYS.tradingUi, { ...prefs, version: 1 });
}

/** 排序切换：同列再点一次反转，换列则默认降序。 */
export function toggleSort(current: SortState | null, key: string): SortState {
  if (current && current.key === key) {
    return { key, dir: current.dir === "desc" ? "asc" : "desc" };
  }
  return { key, dir: "desc" };
}
