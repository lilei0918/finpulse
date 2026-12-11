import { readText, writeText } from "./storage";
export const THEMES = [
  ["dark", "暗色"],
  ["light", "明色"],
] as const;

export type ThemeId = (typeof THEMES)[number][0];
export type Updown = "red-up" | "green-up";

const THEME_KEY = "finpulse_theme_v2";
const UPDOWN_KEY = "finpulse_updown_v1";

/** 旧主题统一归入明暗，不修改旧键，便于旧版本继续读取。 */
export function normalizeTheme(value: string): ThemeId {
  return value === "light" ? "light" : "dark";
}

export function readTheme(): ThemeId {
  const saved = readText(THEME_KEY, "");
  if (saved) return normalizeTheme(saved);
  const legacy = readText("finpulse_theme_v1", "") || readText("tboard_theme_v3", "");
  const theme = normalizeTheme(legacy);
  writeText(THEME_KEY, theme);
  return theme;
}

export function writeTheme(theme: ThemeId): void {
  writeText(THEME_KEY, normalizeTheme(theme));
}

export function readLastDark(): ThemeId {
  return "dark";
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
