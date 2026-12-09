/**
 * localStorage 的唯一入口。
 *
 * 之前 8 个键散落在 App.tsx / groups.ts / prefs.ts / theme.ts 里，各写一套
 * try/catch，键名改一次要全局搜索。这里集中键名与读写，组件只关心类型。
 */

export const STORAGE_KEYS = {
  ui: "tboard_ui_v1",
  notes: "tboard_notes_v1",
  groups: "tboard_groups_v1",
  tradfiCollapsed: "tboard_tradfi_collapsed_v1",
  allView: "tboard_all_view_v1",
  watchOrder: "tboard_watch_order",
  alerts: "tboard_alerts_v1",
  /** 一次性迁移标记：二级赛道默认折叠 */
  subCollapsedMigrated: "tboard_sub_default_collapsed_v1",
  /** 在「全部」中手动隐藏的标的（symbol 级别，不删除行情订阅） */
  hiddenSymbols: "finpulse_hidden_symbols_v1",
  /** 异动条偏好：pin / lastSeenAt / 折叠态（读写统一走 uxPrefs.ts） */
  movers: "finpulse_movers_v1",
  /** 命令面板偏好：最近加载过的标的（读写统一走 uxPrefs.ts） */
  palette: "finpulse_palette_v1",
  /** 市场状态条过滤焦点（Alt+点击持久化，读写统一走 uxPrefs.ts） */
  marketFocus: "finpulse_market_focus_v1",
  /** 交易工作区布局偏好（读写统一走 components/trading/prefs.ts） */
  tradingUi: "finpulse_trading_ui_v1",
} as const;

export function readJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

export function writeJson(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* 配额已满或隐私模式：界面照常工作，只是不持久化 */
  }
}

/** 读取字符串；兼容历史上写入的裸字符串和一度写入的 JSON 字符串。 */
export function readText(key: string, fallback: string): string {
  try {
    const raw = localStorage.getItem(key);
    if (raw == null) return fallback;
    if (raw.startsWith('"')) {
      const parsed = JSON.parse(raw);
      if (typeof parsed === "string") return parsed;
    }
    return raw;
  } catch {
    return fallback;
  }
}

export function writeText(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* ignore */
  }
}

export function readFlag(key: string): boolean {
  try {
    return !!localStorage.getItem(key);
  } catch {
    return false;
  }
}

export function writeFlag(key: string, value = "1"): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* ignore */
  }
}
