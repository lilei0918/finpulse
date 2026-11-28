export type ChartSlot = "top" | "bottom";
export type Tab = "watch" | "all" | "tradfi";

export const DEFAULT_CHART_KEYS = [
  "BTCUSDT.PERP",
  "ANTUSDT.WATCH",
  "NVDAUSDT.PERP",
  "XAUUSDT.PERP",
];

export const DEFAULT_CHART_INTERVAL = "15m";
export type CardSize = "auto" | "small" | "medium" | "large";
export type FontFamily = "pro" | "wenkai" | "system" | "sans";
export type FontScale = 0.9 | 1 | 1.12 | 1.25;

export interface UiPrefs {
  chartTop: string | null;
  chartBottom: string | null;
  intervalTop: string;
  intervalBottom: string;
  activeSlot: ChartSlot;
  chartKeys: string[];
  chartInterval: string;
  syncPeriods: boolean;
  slotPeriods: string[];
  activeChart: number;
  tab: Tab;
  category: string;
  cardSize: CardSize;
  fontFamily: FontFamily;
  fontScale: FontScale;
}

const STORAGE_KEY = "tboard_ui_v1";
const FONT_MIGRATION_KEY = "tboard_font_default_v2";
const INTERVAL_15M_KEY = "tboard_default_15m_v1";
const FOUR_CHART_DEFAULT_KEY = "tboard_default_4charts_v1";
const FOUR_CHART_DEFAULT_KEY_V2 = "tboard_default_4charts_v2";
const INTERVALS = new Set(["1m", "3m", "5m", "15m", "1h", "4h", "8h", "1d", "1w", "1M", "1y"]);
const DEFAULTS: UiPrefs = {
  chartTop: null,
  chartBottom: null,
  intervalTop: "3m",
  intervalBottom: "3m",
  activeSlot: "top",
  chartKeys: DEFAULT_CHART_KEYS,
  chartInterval: DEFAULT_CHART_INTERVAL,
  syncPeriods: true,
  slotPeriods: Array(4).fill(DEFAULT_CHART_INTERVAL),
  activeChart: 0,
  tab: "watch",
  category: "全部",
  cardSize: "auto",
  fontFamily: "pro",
  fontScale: 1,
};

function asString(value: unknown): string | null {
  return typeof value === "string" && value ? value : null;
}

export function readUiPrefs(): UiPrefs {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
    // 一次性把旧默认「文楷」迁移到新的专业字体；用户之后仍可主动选回文楷。
    const migrateFont = !localStorage.getItem(FONT_MIGRATION_KEY);
    if (migrateFont) localStorage.setItem(FONT_MIGRATION_KEY, "1");
    let family = ["pro", "wenkai", "system", "sans"].includes(raw.fontFamily) ? raw.fontFamily : "pro";
    if (migrateFont && family === "wenkai") {
      family = "pro";
      raw.fontFamily = "pro";
      localStorage.setItem(STORAGE_KEY, JSON.stringify(raw));
    }
    const migrate15m = !localStorage.getItem(INTERVAL_15M_KEY);
    if (migrate15m) {
      localStorage.setItem(INTERVAL_15M_KEY, "1");
      raw.chartInterval = "15m";
      localStorage.setItem(STORAGE_KEY, JSON.stringify(raw));
    }
    const migrateFourCharts = !localStorage.getItem(FOUR_CHART_DEFAULT_KEY);
    if (migrateFourCharts) {
      localStorage.setItem(FOUR_CHART_DEFAULT_KEY, "1");
      raw.chartKeys = [...DEFAULT_CHART_KEYS];
      raw.chartInterval = "15m";
      raw.activeChart = 0;
      localStorage.setItem(STORAGE_KEY, JSON.stringify(raw));
    }
    const migrateFourChartsV2 = !localStorage.getItem(FOUR_CHART_DEFAULT_KEY_V2);
    if (migrateFourChartsV2) {
      localStorage.setItem(FOUR_CHART_DEFAULT_KEY_V2, "1");
      raw.chartKeys = [...DEFAULT_CHART_KEYS];
      raw.chartInterval = "15m";
      raw.activeChart = 0;
      localStorage.setItem(STORAGE_KEY, JSON.stringify(raw));
    }
    return {
      chartTop: asString(raw.chartTop),
      chartBottom: asString(raw.chartBottom),
      intervalTop: INTERVALS.has(raw.intervalTop) ? raw.intervalTop : DEFAULTS.intervalTop,
      intervalBottom: INTERVALS.has(raw.intervalBottom) ? raw.intervalBottom : DEFAULTS.intervalBottom,
      activeSlot: raw.activeSlot === "bottom" ? "bottom" : "top",
      chartKeys: Array.isArray(raw.chartKeys) && raw.chartKeys.length === 4 && raw.chartKeys.every((k: any) => typeof k === "string")
        ? raw.chartKeys
        : [...DEFAULT_CHART_KEYS],
      chartInterval: migrate15m ? "15m" : (INTERVALS.has(raw.chartInterval) ? raw.chartInterval : DEFAULT_CHART_INTERVAL),
      syncPeriods: raw.syncPeriods !== false,
      slotPeriods: Array.from({ length: 4 }, (_, i) => INTERVALS.has(raw.slotPeriods?.[i]) ? raw.slotPeriods[i] : DEFAULT_CHART_INTERVAL),
      activeChart: Number.isInteger(raw.activeChart) && raw.activeChart >= 0 && raw.activeChart < 4 ? raw.activeChart : 0,
      tab: raw.tab === "other" || raw.tab === "futu" ? "watch" : (["tradfi", "all"].includes(raw.tab) ? raw.tab : "watch"),
      category: asString(raw.category) || DEFAULTS.category,
      cardSize: ["small", "medium", "large"].includes(raw.cardSize) ? raw.cardSize : "auto",
      fontFamily: family,
      fontScale: [0.9, 1, 1.12, 1.25].includes(raw.fontScale) ? raw.fontScale : 1,
    };
  } catch {
    return { ...DEFAULTS };
  }
}

export function writeUiPrefs(prefs: Partial<UiPrefs>) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...readUiPrefs(), ...prefs }));
  } catch {
    /* localStorage unavailable */
  }
}
