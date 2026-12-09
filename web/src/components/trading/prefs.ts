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

/**
 * 布局版本 2：左侧分析 + 持仓，右侧独立下单。
 *
 * v1 是「左侧下单、右侧持仓 + 收藏 + 双图」，字段语义变了，所以升版本并保留
 * 旧字段（riskWidth/bottomHeight/showRisk）避免老用户偏好丢失读不出来的问题。
 */
export interface TradingPrefs {
  version: 3;
  /** 右侧下单面板宽度（px）。0 = 自动（窗口宽度的 30%，受上下限约束）。 */
  ticketWidth: number;
  /** 左上分析区里「收藏面板」宽度（px）。0 = 自动（分析区宽度的 30%）。 */
  favWidth: number;
  /** 左栏里分析区高度占比（0.45–0.85），其余给持仓/委托。 */
  analysisRatio: number;
  /** 左下方「持仓 vs 委托」的高度占比（0.30–0.80）。 */
  tablesRatio: number;
  /** 主 K 线与下单品种联动。关掉后点收藏只切图，不改交易品种。 */
  linkChart: boolean;
  /** 盘口面板是否展开（默认展开，点档位填价用）。 */
  showBook: boolean;
  /** 账户/连接/风控等低频信息是否展开（默认收起，让下单区优先占空间）。 */
  showInfo: boolean;
  // ---- v1 兼容字段（仍被表格组件读取） ----
  riskWidth: number;
  bottomHeight: number;
  showRisk: boolean;
  hiddenPositionColumns: PositionColumn[];
  positionsSort: SortState | null;
  ordersSort: SortState | null;
}

export const TICKET_MIN = 320;
export const TICKET_MAX = 720;
export const RISK_MIN = 240;
export const RISK_MAX = 420;
export const BOTTOM_MIN = 160;
export const BOTTOM_MAX = 420;
export const FAV_MIN = 260;
export const FAV_MAX = 620;
/** 分析区（K 线 + 收藏）在左栏中的高度占比上下限：低于 0.45 图就看不清了。 */
export const ANALYSIS_MIN = 0.45;
export const ANALYSIS_MAX = 0.85;
export const TABLES_MIN = 0.30;
export const TABLES_MAX = 0.80;

export const DEFAULT_TRADING_PREFS: TradingPrefs = {
  version: 3,
  // 0 = 按比例自适应：右侧下单约 30%、收藏约 30%，拖动后变成固定像素。
  ticketWidth: 0,
  favWidth: 0,
  analysisRatio: 0.65,
  tablesRatio: 0.5,
  linkChart: true,
  showBook: true,
  showInfo: false,
  riskWidth: 300,
  bottomHeight: 220,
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

function ratio(value: unknown, fallback: number, min: number, max: number): number {
  const n = Number(value);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(max, Math.max(min, n));
}

/** 0 表示「自动」，否则收敛到 [min,max]。 */
function width(value: unknown, fallback: number, min: number, max: number): number {
  const n = Number(value);
  if (n === 0 || fallback === 0 && !Number.isFinite(n)) return 0;
  if (!Number.isFinite(n) || n <= 0) return fallback;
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
  // v3 换了整体布局（下单从左移到右、K 线只留一张、持仓移到左下），旧的
  // 像素宽度在新布局里没有任何意义甚至会挤坏版面 —— 只迁移这一次尺寸字段，
  // 其余（列宽、排序、折叠、联动）保持用户原样。
  const legacyLayout = stored.version !== 3;
  return {
    version: 3,
    ticketWidth: legacyLayout ? DEFAULT_TRADING_PREFS.ticketWidth
      : width(stored.ticketWidth, DEFAULT_TRADING_PREFS.ticketWidth, TICKET_MIN, TICKET_MAX),
    favWidth: legacyLayout ? DEFAULT_TRADING_PREFS.favWidth
      : width(stored.favWidth, DEFAULT_TRADING_PREFS.favWidth, FAV_MIN, FAV_MAX),
    analysisRatio: legacyLayout ? DEFAULT_TRADING_PREFS.analysisRatio
      : ratio(stored.analysisRatio, DEFAULT_TRADING_PREFS.analysisRatio,
              ANALYSIS_MIN, ANALYSIS_MAX),
    tablesRatio: legacyLayout ? DEFAULT_TRADING_PREFS.tablesRatio
      : ratio(stored.tablesRatio, DEFAULT_TRADING_PREFS.tablesRatio,
              TABLES_MIN, TABLES_MAX),
    // 联动默认开；只有显式存成 false 才关，避免旧数据（没有该字段）误判成「关」。
    linkChart: stored.linkChart !== false,
    showBook: stored.showBook !== false,
    showInfo: stored.showInfo === true,
    riskWidth: num(stored.riskWidth, DEFAULT_TRADING_PREFS.riskWidth, RISK_MIN, RISK_MAX),
    bottomHeight: num(stored.bottomHeight, DEFAULT_TRADING_PREFS.bottomHeight, BOTTOM_MIN, BOTTOM_MAX),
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
  writeJson(STORAGE_KEYS.tradingUi, { ...prefs, version: 3 });
}

/** 排序切换：同列再点一次反转，换列则默认降序。 */
export function toggleSort(current: SortState | null, key: string): SortState {
  if (current && current.key === key) {
    return { key, dir: current.dir === "desc" ? "asc" : "desc" };
  }
  return { key, dir: "desc" };
}
