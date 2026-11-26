export type ChartSlot = "top" | "bottom";
export type Tab = "watch" | "futu";
export type CardSize = "auto" | "small" | "medium" | "large";
export type FontFamily = "wenkai" | "system" | "sans";
export type FontScale = 0.9 | 1 | 1.12 | 1.25;

export interface UiPrefs {
  chartTop: string | null;
  chartBottom: string | null;
  intervalTop: string;
  intervalBottom: string;
  activeSlot: ChartSlot;
  tab: Tab;
  category: string;
  cardSize: CardSize;
  fontFamily: FontFamily;
  fontScale: FontScale;
}

const STORAGE_KEY = "tboard_ui_v1";
const INTERVALS = new Set(["1m", "3m", "5m", "15m", "1h", "4h", "1d"]);
const DEFAULTS: UiPrefs = {
  chartTop: null,
  chartBottom: null,
  intervalTop: "3m",
  intervalBottom: "3m",
  activeSlot: "top",
  tab: "watch",
  category: "全部",
  cardSize: "auto",
  fontFamily: "wenkai",
  fontScale: 1,
};

function asString(value: unknown): string | null {
  return typeof value === "string" && value ? value : null;
}

export function readUiPrefs(): UiPrefs {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
    return {
      chartTop: asString(raw.chartTop),
      chartBottom: asString(raw.chartBottom),
      intervalTop: INTERVALS.has(raw.intervalTop) ? raw.intervalTop : DEFAULTS.intervalTop,
      intervalBottom: INTERVALS.has(raw.intervalBottom) ? raw.intervalBottom : DEFAULTS.intervalBottom,
      activeSlot: raw.activeSlot === "bottom" ? "bottom" : "top",
      tab: raw.tab === "futu" ? "futu" : "watch",
      category: asString(raw.category) || DEFAULTS.category,
      cardSize: ["small", "medium", "large"].includes(raw.cardSize) ? raw.cardSize : "auto",
      fontFamily: ["wenkai", "system", "sans"].includes(raw.fontFamily) ? raw.fontFamily : "wenkai",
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
