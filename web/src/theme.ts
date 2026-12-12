import { readText, writeText } from "./storage";
export const THEMES = [
  ["fiapp-dark", "Fiapp 暗色"],
  ["fiapp-light", "Fiapp 明色"],
  ["dark", "暗色"],
  ["light", "明色"],
] as const;

export type ThemeId = (typeof THEMES)[number][0];
export type Updown = "red-up" | "green-up";

const THEME_KEY = "finpulse_theme_v2";
const UPDOWN_KEY = "finpulse_updown_v1";

/**
 * 归一化主题 id。
 *
 * 历史版本把所有非 light 的值都归成 "dark" —— 这会把新增的 fiapp-dark 也吃掉，
 * 表现是"设置里选了 Fiapp，页面却还是旧暗色"（本轮踩到，主题样式一条都没生效）。
 * 现在显式放行已知 id，未知值才回退 dark。
 */
export function normalizeTheme(value: string): ThemeId {
  if (value === "light") return "light";
  if (value === "fiapp-dark") return "fiapp-dark";
  if (value === "fiapp-light") return "fiapp-light";
  return "dark";
}

export function readTheme(): ThemeId {
  const saved = readText(THEME_KEY, "");
  if (saved) return normalizeTheme(saved);
  const legacy = readText("finpulse_theme_v1", "") || readText("tboard_theme_v3", "");
  // 完全没有历史记录 → 用新的默认主题；有历史记录（哪怕是旧主题名）一律按老规则迁移到 dark。
  if (!legacy) {
    writeText(THEME_KEY, "fiapp-dark");
    return "fiapp-dark";
  }
  const theme = normalizeTheme(legacy);
  writeText(THEME_KEY, theme);
  return theme;
}

export function writeTheme(theme: ThemeId): void {
  writeText(THEME_KEY, normalizeTheme(theme));
}

export function readLastDark(): ThemeId {
  return "fiapp-dark";
}

/** 右上角主题按钮：在 Fiapp 明/暗之间切换（成对主题，不跳到别的设计语言）。 */
export function toggleTheme(current: ThemeId): ThemeId {
  if (current === "fiapp-light") return "fiapp-dark";
  if (current === "fiapp-dark") return "fiapp-light";
  return current === "light" ? readLastDark() : "light";
}

export function themeLabel(id: ThemeId): string {
  return THEMES.find(([tid]) => tid === id)?.[1] || id;
}

export function readUpdown(): Updown {
  // 首次使用（从未保存过）采用国际惯例绿涨红跌 —— 与 Fiapp 参考一致。
  // 只要用户保存过偏好，这里一律以保存值为准，绝不覆盖。
  const saved = readText(UPDOWN_KEY, "");
  if (saved === "red-up") return "red-up";
  if (saved === "green-up") return "green-up";
  return "green-up";
}

export function writeUpdown(updown: Updown): void {
  writeText(UPDOWN_KEY, updown);
}
