import { readText, writeText } from "./storage";
export const THEMES = [
  ["tradingview", "TradingView"],
  ["hyperliquid", "Hyperliquid"],
  ["light", "Light"],
  ["bloomberg", "Bloomberg"],
  ["gruvbox", "Gruvbox"],
  ["tokyo-night", "Tokyo Night"],
  ["catppuccin", "Catppuccin"],
  ["nord", "Nord"],
  ["linear", "Linear"],
] as const;

export type ThemeId = (typeof THEMES)[number][0];
export type Updown = "red-up" | "green-up";

const THEME_KEY = "finpulse_theme_v1";
const UPDOWN_KEY = "finpulse_updown_v1";
const LAST_DARK_KEY = "finpulse_last_dark_v1";


export function readTheme(): ThemeId {
  const saved = readText(THEME_KEY, "");
  if (saved && THEMES.some(([id]) => id === saved)) return saved as ThemeId;
  const legacy = readText("tboard_theme_v3", "");
  if (legacy === "light") return "light";
  return "tradingview";
}

export function writeTheme(theme: ThemeId): void {
  writeText(THEME_KEY, theme);
  // 记住最近一套深色主题：顶栏的明暗按钮据此来回切换，
  // 否则用户选了 Nord / Bloomberg，点一下就被重置成 tradingview。
  if (theme !== "light") writeText(LAST_DARK_KEY, theme);
}

export function readLastDark(): ThemeId {
  const saved = readText(LAST_DARK_KEY, "");
  if (saved && saved !== "light" && THEMES.some(([id]) => id === saved)) return saved as ThemeId;
  return "tradingview";
}

export function themeLabel(id: ThemeId): string {
  return THEMES.find(([tid]) => tid === id)?.[1] || id;
}

export function readUpdown(): Updown {
  if (readText(UPDOWN_KEY, "") === "green-up") return "green-up";
  return "red-up";
}

export function writeUpdown(updown: Updown): void {
  writeText(UPDOWN_KEY, updown);
}
