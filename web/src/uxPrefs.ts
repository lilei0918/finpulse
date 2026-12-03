/**
 * UX P0 新增持久化 blob 的唯一读写入口。
 *
 * 规则（AGENTS.md §4.3 / docs/UX_P0_IMPLEMENTATION.md §0）：
 * - 只通过 `storage.ts` 的 `readJson` / `writeJson` 访问 localStorage，不裸写；
 * - 每个 blob 内带 `version: 1`，读时校验版本与字段类型，不符则整体回落默认值；
 * - 读永不抛错（localStorage 被禁用 / 内容损坏 / 旧版本都返回默认值）。
 *
 * 三个 blob：
 *   `finpulse_movers_v1`        异动条偏好（pin / lastSeenAt / 折叠态）
 *   `finpulse_palette_v1`       命令面板最近加载过的标的
 *   `finpulse_market_focus_v1`  Alt+点击持久化的市场过滤焦点
 */
import { STORAGE_KEYS, readJson, writeJson } from "./storage";
import type { MarketFocus, RibbonMarket } from "./marketBuckets";

const VERSION = 1;

/** 异动条偏好。 */
export interface MoversPrefs {
  version: 1;
  /** 固定的标的 key，最多 8 个。 */
  pins: string[];
  /** 上次离开时刻（ms）；null = 从未记录。 */
  lastSeenAt: number | null;
  /** 异动条折叠。 */
  collapsed: boolean;
}

/** 命令面板偏好。 */
export interface PalettePrefs {
  version: 1;
  /** 最近加载过的标的 key，最多 5 个，最近的在前。 */
  recentKeys: string[];
}

/** 市场过滤焦点偏好。 */
export interface MarketFocusPrefs {
  version: 1;
  /** null = 没有市场过滤（默认显示全部市场）。 */
  focus: MarketFocus | null;
}

const MAX_PINS = 8;
const MAX_RECENT = 5;
const RIBBON_IDS: RibbonMarket[] = ["crypto", "us", "cn", "hk"];

const DEFAULT_MOVERS: MoversPrefs = { version: 1, pins: [], lastSeenAt: null, collapsed: false };
const DEFAULT_PALETTE: PalettePrefs = { version: 1, recentKeys: [] };
const DEFAULT_FOCUS: MarketFocusPrefs = { version: 1, focus: null };

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/** 过滤出非空字符串并去重，同时截断到上限。 */
function stringList(value: unknown, limit: number): string[] {
  if (!Array.isArray(value)) return [];
  const out: string[] = [];
  for (const entry of value) {
    if (typeof entry !== "string") continue;
    const key = entry.trim();
    if (!key || out.includes(key)) continue;
    out.push(key);
    if (out.length >= limit) break;
  }
  return out;
}

function asTimestamp(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : null;
}

export function readMoversPrefs(): MoversPrefs {
  const raw = asRecord(readJson<unknown>(STORAGE_KEYS.movers, null));
  if (!raw || raw.version !== VERSION) return { ...DEFAULT_MOVERS, pins: [] };
  return {
    version: 1,
    pins: stringList(raw.pins, MAX_PINS),
    lastSeenAt: asTimestamp(raw.lastSeenAt),
    collapsed: raw.collapsed === true,
  };
}

export function writeMoversPrefs(patch: Partial<MoversPrefs>): void {
  const current = readMoversPrefs();
  const next: MoversPrefs = {
    version: 1,
    pins: patch.pins !== undefined ? stringList(patch.pins, MAX_PINS) : current.pins,
    lastSeenAt: patch.lastSeenAt !== undefined ? asTimestamp(patch.lastSeenAt) : current.lastSeenAt,
    collapsed: patch.collapsed !== undefined ? patch.collapsed === true : current.collapsed,
  };
  writeJson(STORAGE_KEYS.movers, next);
}

export function readPalettePrefs(): PalettePrefs {
  const raw = asRecord(readJson<unknown>(STORAGE_KEYS.palette, null));
  if (!raw || raw.version !== VERSION) return { ...DEFAULT_PALETTE, recentKeys: [] };
  return { version: 1, recentKeys: stringList(raw.recentKeys, MAX_RECENT) };
}

export function writePalettePrefs(patch: Partial<PalettePrefs>): void {
  const current = readPalettePrefs();
  const next: PalettePrefs = {
    version: 1,
    recentKeys: patch.recentKeys !== undefined ? stringList(patch.recentKeys, MAX_RECENT) : current.recentKeys,
  };
  writeJson(STORAGE_KEYS.palette, next);
}

/**
 * 把一个 key 放到「最近」列表最前面（去重、最多 5 个）。
 *
 * 命令面板打开时要用它渲染「最近」分组；写盘失败不影响调用方。
 */
export function pushRecentKey(key: string): string[] {
  const trimmed = String(key || "").trim();
  if (!trimmed) return readPalettePrefs().recentKeys;
  const rest = readPalettePrefs().recentKeys.filter((k) => k !== trimmed);
  const recentKeys = [trimmed, ...rest].slice(0, MAX_RECENT);
  writePalettePrefs({ recentKeys });
  return recentKeys;
}

export function readMarketFocusPrefs(): MarketFocusPrefs {
  const raw = asRecord(readJson<unknown>(STORAGE_KEYS.marketFocus, null));
  if (!raw || raw.version !== VERSION) return { ...DEFAULT_FOCUS, focus: null };
  const focus = asRecord(raw.focus);
  const market = focus?.market;
  if (!focus || typeof market !== "string" || !RIBBON_IDS.includes(market as RibbonMarket)) {
    return { version: 1, focus: null };
  }
  return { version: 1, focus: { market: market as RibbonMarket, solo: focus.solo === true } };
}

export function writeMarketFocusPrefs(focus: MarketFocus | null): void {
  const next: MarketFocusPrefs = {
    version: 1,
    focus: focus && RIBBON_IDS.includes(focus.market)
      ? { market: focus.market, solo: focus.solo === true }
      : null,
  };
  writeJson(STORAGE_KEYS.marketFocus, next);
}
