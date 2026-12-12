import { STORAGE_KEYS, readFlag, readJson, writeFlag, writeJson } from "./storage";

export type ChartSlot = "top" | "bottom";
export type Tab = "watch" | "all" | "tradfi";

export const DEFAULT_CHART_KEYS = [
  "BTCUSDT.PERP",
  "ANTUSDT.PERP",
  "NVDAUSDT.PERP",
  "XAUUSDT.PERP",
];

export const DEFAULT_CHART_INTERVAL = "3m";
export type RowDensity = "cozy" | "standard" | "compact";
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
  slotPeriods: string[];
  activeChart: number;
  tab: Tab;
  category: string;
  cardSize: CardSize;
  /** 自选行密度：舒适（默认，含溢价标签） / 紧凑（更矮、去掉次要标签）。 */
  rowDensity: RowDensity;
  fontFamily: FontFamily;
  fontScale: FontScale;
  /** 价格闪烁等动效；关闭后行情变化只留静态高亮。 */
  motion: boolean;
  /** 实时资讯语音播报（后端 Edge TTS，失败回退浏览器语音）。 */
  voiceNews: boolean;
  /** Edge TTS 音色 id。 */
  ttsVoice: string;
  /** Edge TTS 语速，如 +15%。 */
  ttsRate: string;
}

const STORAGE_KEY = STORAGE_KEYS.ui;
const FONT_MIGRATION_KEY = "tboard_font_default_v2";
const INTERVAL_15M_KEY = "tboard_default_15m_v1";
const FOUR_CHART_DEFAULT_KEY = "tboard_default_4charts_v1";
const FOUR_CHART_DEFAULT_KEY_V2 = "tboard_default_4charts_v2";
const INTERVAL_3M_KEY = "tboard_default_interval_3m_v2";
const INTERVALS = new Set(["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w", "1M", "1y"]);
const DEFAULTS: UiPrefs = {
  chartTop: null,
  chartBottom: null,
  intervalTop: "3m",
  intervalBottom: "3m",
  activeSlot: "top",
  chartKeys: DEFAULT_CHART_KEYS,
  chartInterval: DEFAULT_CHART_INTERVAL,
  slotPeriods: Array(4).fill(DEFAULT_CHART_INTERVAL),
  activeChart: 0,
  tab: "watch",
  category: "全部",
  cardSize: "auto",
  rowDensity: "cozy",
  fontFamily: "pro",
  fontScale: 1,
  motion: true,
  voiceNews: false,
  ttsVoice: "zh-CN-YunyangNeural",
  ttsRate: "+15%",
};

function asString(value: unknown): string | null {
  return typeof value === "string" && value ? value : null;
}

export function readUiPrefs(): UiPrefs {
  const raw = readJson<Record<string, any>>(STORAGE_KEY, {});
  // 一次性把旧默认「文楷」迁移到新的专业字体；用户之后仍可主动选回文楷。
  const migrateFont = !readFlag(FONT_MIGRATION_KEY);
  if (migrateFont) writeFlag(FONT_MIGRATION_KEY);
  let family = ["pro", "wenkai", "system", "sans"].includes(raw.fontFamily) ? raw.fontFamily : "pro";
  if (migrateFont && family === "wenkai") {
    family = "pro";
    raw.fontFamily = "pro";
    writeJson(STORAGE_KEY, raw);
  }
  const migrate15m = !readFlag(INTERVAL_15M_KEY);
  if (migrate15m) {
    writeFlag(INTERVAL_15M_KEY);
    raw.chartInterval = "15m";
    writeJson(STORAGE_KEY, raw);
  }
  const migrateFourCharts = !readFlag(FOUR_CHART_DEFAULT_KEY);
  if (migrateFourCharts) {
    writeFlag(FOUR_CHART_DEFAULT_KEY);
    raw.chartKeys = [...DEFAULT_CHART_KEYS];
    raw.chartInterval = "15m";
    raw.activeChart = 0;
    writeJson(STORAGE_KEY, raw);
  }
  const migrateFourChartsV2 = !readFlag(FOUR_CHART_DEFAULT_KEY_V2);
  if (migrateFourChartsV2) {
    writeFlag(FOUR_CHART_DEFAULT_KEY_V2);
    raw.chartKeys = [...DEFAULT_CHART_KEYS];
    raw.chartInterval = "15m";
    raw.activeChart = 0;
    writeJson(STORAGE_KEY, raw);
  }
  // 默认周期 3m：必须放在 migrate15m / migrateFourChartsV2 **之后**，
  // 否则会被它们改回 15m（第一次就是这么失效的：flag 写了、周期还是 15m）。
  const migrate3m = !readFlag(INTERVAL_3M_KEY);
  if (migrate3m) {
    writeFlag(INTERVAL_3M_KEY);
    raw.chartInterval = "3m";
    raw.slotPeriods = Array(4).fill("3m");
    raw.syncPeriods = true;
    writeJson(STORAGE_KEY, raw);
  }
  const resolvedInterval = raw.chartInterval === "3m"
    ? "3m"
    : (migrate15m
      ? "15m"
      : (INTERVALS.has(raw.chartInterval) ? raw.chartInterval : DEFAULT_CHART_INTERVAL));
  return {
    chartTop: asString(raw.chartTop),
    chartBottom: asString(raw.chartBottom),
    intervalTop: INTERVALS.has(raw.intervalTop) ? raw.intervalTop : DEFAULTS.intervalTop,
    intervalBottom: INTERVALS.has(raw.intervalBottom) ? raw.intervalBottom : DEFAULTS.intervalBottom,
    activeSlot: raw.activeSlot === "bottom" ? "bottom" : "top",
    chartKeys: Array.isArray(raw.chartKeys) && raw.chartKeys.length === 4 && raw.chartKeys.every((k: any) => typeof k === "string")
      ? raw.chartKeys
      : [...DEFAULT_CHART_KEYS],
    chartInterval: resolvedInterval,
    // 旧版「周期联动」开启时四图共用一个周期；迁移为把 chartInterval 填进四槽。
    // 关闭联动的老用户保留各自 slot，符合新规则下"图内周期独立"。
    slotPeriods: raw.syncPeriods === false
      ? Array.from({ length: 4 }, (_, i) => INTERVALS.has(raw.slotPeriods?.[i]) ? raw.slotPeriods[i] : DEFAULT_CHART_INTERVAL)
      : Array(4).fill(resolvedInterval),
    activeChart: Number.isInteger(raw.activeChart) && raw.activeChart >= 0 && raw.activeChart < 4 ? raw.activeChart : 0,
    tab: raw.tab === "other" || raw.tab === "futu" ? "watch" : (["tradfi", "all"].includes(raw.tab) ? raw.tab : "watch"),
    category: asString(raw.category) || DEFAULTS.category,
    cardSize: ["small", "medium", "large"].includes(raw.cardSize) ? raw.cardSize : "auto",
    rowDensity: raw.rowDensity === "compact" ? "compact" : raw.rowDensity === "standard" ? "standard" : "cozy",
    fontFamily: family,
    fontScale: [0.9, 1, 1.12, 1.25].includes(raw.fontScale) ? raw.fontScale : 1,
    motion: raw.motion !== false,
    voiceNews: raw.voiceNews === true,
    ttsVoice: typeof raw.ttsVoice === "string" ? raw.ttsVoice : "zh-CN-YunyangNeural",
    ttsRate: typeof raw.ttsRate === "string" ? raw.ttsRate : "+15%",
  };
}

export function writeUiPrefs(prefs: Partial<UiPrefs>) {
  writeJson(STORAGE_KEY, { ...readUiPrefs(), ...prefs });
}
