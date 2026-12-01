/** 指标配置：默认值、预设、持久化与旧版 MA 迁移。 */

export type OverlayName = "sma" | "ema" | "vwap" | "swing_high" | "swing_low" | "bos" | "choch" | "fvg";
export type PaneName = "rsi" | "atr" | "cvd" | "oi";

export interface OverlayConfig {
  id: string;
  name: OverlayName;
  period?: number;
  mode?: string;
  output?: string;
  market?: string;
  flatMode?: string;
  color: string;
  visible: boolean;
}

export interface PaneConfig {
  id: string;
  name: PaneName;
  period?: number;
  mode?: string;
  output?: string;
  market?: string;
  flatMode?: string;
  basis?: string;
  color: string;
  visible: boolean;
}

export interface ChartIndicatorConfig {
  overlays: OverlayConfig[];
  panes: PaneConfig[];
}

export const STORAGE_KEY = "finpulse_indicators_v1";
export const MAX_PANES = 2;

export const COLORS = {
  sma: "#5ab8ff",
  ema9: "#ffb020",
  ema21: "#8f6bff",
  ema50: "#f2683c",
  vwap: "#2fd0a8",
  rsi: "#c58cff",
  atr: "#ffd166",
  cvd: "#4fd1c5",
  oi: "#f78fb3",
} as const;

export const DEFAULT_MONITOR: ChartIndicatorConfig = {
  overlays: [
    { id: "ema-9", name: "ema", period: 9, color: COLORS.ema9, visible: true },
    { id: "ema-21", name: "ema", period: 21, color: COLORS.ema21, visible: true },
  ],
  panes: [],
};

export const DEFAULT_ANALYSIS: ChartIndicatorConfig = {
  overlays: [
    { id: "ema-9", name: "ema", period: 9, color: COLORS.ema9, visible: true },
    { id: "ema-21", name: "ema", period: 21, color: COLORS.ema21, visible: true },
    { id: "ema-50", name: "ema", period: 50, color: COLORS.ema50, visible: true },
    { id: "vwap-day", name: "vwap", mode: "day_utc", output: "vwap", market: "crypto", color: COLORS.vwap, visible: true },
  ],
  panes: [{ id: "rsi-14", name: "rsi", period: 14, flatMode: "finpulse", color: COLORS.rsi, visible: true }],
};

export interface Preset {
  id: string;
  label: string;
  build: () => ChartIndicatorConfig;
}

export const PRESETS: Preset[] = [
  {
    id: "monitor",
    label: "极简监控",
    build: () => clone(DEFAULT_MONITOR),
  },
  {
    id: "classic-ma",
    label: "经典均线",
    build: () => ({
      overlays: [
        { id: "sma-5", name: "sma", period: 5, color: "#ffb020", visible: true },
        { id: "sma-10", name: "sma", period: 10, color: "#5ab8ff", visible: true },
        { id: "sma-20", name: "sma", period: 20, color: "#8f6bff", visible: true },
        { id: "sma-60", name: "sma", period: 60, color: "#50d2c1", visible: true },
      ],
      panes: [],
    }),
  },
  {
    id: "short-term",
    label: "短线投机",
    build: () => ({
      overlays: [
        { id: "ema-9", name: "ema", period: 9, color: COLORS.ema9, visible: true },
        { id: "ema-21", name: "ema", period: 21, color: COLORS.ema21, visible: true },
        { id: "ema-50", name: "ema", period: 50, color: COLORS.ema50, visible: true },
        { id: "vwap-day", name: "vwap", mode: "day_utc", output: "vwap", market: "crypto", color: COLORS.vwap, visible: true },
      ],
      panes: [
        { id: "rsi-14", name: "rsi", period: 14, color: COLORS.rsi, visible: true },
        { id: "atr-14", name: "atr", period: 14, color: COLORS.atr, visible: true },
      ],
    }),
  },
  {
    id: "trend",
    label: "趋势交易",
    build: () => ({
      overlays: [
        { id: "sma-50", name: "sma", period: 50, color: COLORS.sma, visible: true },
        { id: "sma-200", name: "sma", period: 200, color: "#9aa7b8", visible: true },
        { id: "ema-21", name: "ema", period: 21, color: COLORS.ema21, visible: true },
      ],
      panes: [{ id: "rsi-14", name: "rsi", period: 14, flatMode: "finpulse", color: COLORS.rsi, visible: true }],
    }),
  },
  {
    id: "derivatives",
    label: "合约资金",
    build: () => ({
      overlays: [
        { id: "ema-9", name: "ema", period: 9, color: COLORS.ema9, visible: true },
        { id: "ema-21", name: "ema", period: 21, color: COLORS.ema21, visible: true },
        { id: "vwap-day", name: "vwap", mode: "day_utc", output: "vwap", market: "crypto", color: COLORS.vwap, visible: true },
      ],
      panes: [
        { id: "oi", name: "oi", color: COLORS.oi, visible: true },
        { id: "cvd", name: "cvd", color: COLORS.cvd, visible: true },
      ],
    }),
  },
];

export function clone(cfg: ChartIndicatorConfig): ChartIndicatorConfig {
  return {
    overlays: cfg.overlays.map((o) => ({ ...o })),
    panes: cfg.panes.map((p) => ({ ...p })),
  };
}

type Store = Record<string, ChartIndicatorConfig>;

function readStore(): Store {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? (parsed as Store) : {};
  } catch {
    return {};
  }
}

function writeStore(store: Store): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(store));
  } catch {
    /* 存储不可用时忽略，不影响图表 */
  }
}

export function configKey(slot: number, symbol: string, mode: "monitor" | "analysis", interval: string): string {
  return `slot${slot}:${mode}:${interval}:${symbol}`;
}

export function loadConfig(
  slot: number,
  symbol: string,
  mode: "monitor" | "analysis",
  interval: string,
): ChartIndicatorConfig {
  const store = readStore();
  const key = configKey(slot, symbol, mode, interval);
  let saved = store[key];
  // 迁移旧版 key（不含 mode/interval）
  if (!saved) {
    const legacyKey = `slot${slot}:${symbol}`;
    saved = store[legacyKey];
    if (saved && Array.isArray(saved.overlays) && Array.isArray(saved.panes)) {
      writeStore({ ...store, [key]: saved });
    }
  }
  if (saved && Array.isArray(saved.overlays) && Array.isArray(saved.panes)) {
    return clone(saved);
  }
  return clone(mode === "analysis" ? DEFAULT_ANALYSIS : DEFAULT_MONITOR);
}

export function saveConfig(
  slot: number,
  symbol: string,
  mode: "monitor" | "analysis",
  interval: string,
  cfg: ChartIndicatorConfig,
): void {
  const store = readStore();
  store[configKey(slot, symbol, mode, interval)] = clone(cfg);
  writeStore(store);
}

/** 旧版 MA5/10/20/60 开关迁移为 SMA 覆盖线。 */
export function migrateLegacyMa(maEnabled: Record<string, boolean>): OverlayConfig[] {
  const defs: [string, number, string][] = [
    ["ma5", 5, "#ffb020"],
    ["ma10", 10, "#5ab8ff"],
    ["ma20", 20, "#8f6bff"],
    ["ma60", 60, "#50d2c1"],
  ];
  return defs
    .filter(([key]) => maEnabled[key])
    .map(([, period, color]) => ({
      id: `sma-${period}`,
      name: "sma" as const,
      period,
      color,
      visible: true,
    }));
}

export function overlayLabel(o: OverlayConfig): string {
  if (o.name === "vwap") {
    const suffix = o.output && o.output !== "vwap" ? ` ${o.output.replace("_", "")}` : "";
    return `VWAP ${o.mode ?? "day_utc"}${suffix}`;
  }
  if (o.name === "bos") return "BOS";
  if (o.name === "choch") return "CHoCH";
  if (o.name === "fvg") return "FVG";
  if (o.name === "swing_high") return "Swing High";
  if (o.name === "swing_low") return "Swing Low";
  return `${o.name.toUpperCase()}${o.period ?? ""}`;
}

export function paneLabel(p: PaneConfig): string {
  if (p.name === "oi") return "OI";
  if (p.name === "cvd") return "CVD";
  return `${p.name.toUpperCase()}${p.period ?? ""}`;
}
