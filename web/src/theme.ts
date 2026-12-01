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

export function readTheme(): ThemeId {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved && THEMES.some(([id]) => id === saved)) return saved as ThemeId;
    const legacy = localStorage.getItem("tboard_theme_v3");
    if (legacy === "light") return "light";
  } catch { /* ignore */ }
  return "tradingview";
}

export function writeTheme(theme: ThemeId): void {
  try { localStorage.setItem(THEME_KEY, theme); } catch { /* ignore */ }
}

export function readUpdown(): Updown {
  try {
    if (localStorage.getItem(UPDOWN_KEY) === "green-up") return "green-up";
  } catch { /* ignore */ }
  return "red-up";
}

export function writeUpdown(updown: Updown): void {
  try { localStorage.setItem(UPDOWN_KEY, updown); } catch { /* ignore */ }
}
