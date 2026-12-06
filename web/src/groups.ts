import { STORAGE_KEYS, readFlag, readJson, writeFlag, writeJson } from "./storage";
import underlyingMap from "./underlying-map.generated.json";

export interface CustomGroup {
  id: string;
  name: string;
}

export interface GroupConfig {
  groups: CustomGroup[];
  assignments: Record<string, string>;
  collapsed: string[];
  pinned: string[];
  groupView: boolean;
  /** 星标收藏集合，与自选 / 分组解耦。`undefined` 表示尚未初始化（需一次性迁移）。 */
  favorites?: string[];
}

const KEY = STORAGE_KEYS.groups;
const SEED_KEY = "tboard_groups_seed_ai_v1";
const FAV_KEY = "tboard_groups_fav_v1";
const DEFAULT_GROUP = "default";

// 分类分组（配合「收藏」= 默认分组：未归属的标的即收藏）
const CATEGORY_GROUPS: CustomGroup[] = [
  { id: "cat-crypto", name: "加密" },
  { id: "cat-us", name: "美股" },
  { id: "cat-etf", name: "ETF杠杆" },
  { id: "cat-commodity", name: "商品" },
];

// 这些是早期迁移生成的“伪自定义分组”，语义与「全部」的自动分类重复
// （尤其「商品」）。保留其 assignments 以维持非收藏状态，但不再展示分组本身。
export const LEGACY_AUTO_GROUPS = new Set([
  "cat-crypto", "cat-us", "cat-etf", "cat-commodity",
]);

const FAV_MOVE: Record<string, string> = {
  "SOLUSDT.WATCH": "cat-crypto",
  "XRPUSDT.WATCH": "cat-crypto",
  "BNBUSDT.WATCH": "cat-crypto",
  "SPXUSDT.WATCH": "cat-crypto",
  "BRETTUSDT.WATCH": "cat-crypto",
  "AAPLUSDT.PERP": "cat-us",
  "MSTRUSDT.PERP": "cat-us",
  "TENCENTUSDT.WATCH": "cat-us",
  "SPCXUSDT.WATCH": "cat-us",
  "TSLA.US": "cat-us",
  "MUUUSDT.WATCH": "cat-etf",
  "UVXYUSDT.WATCH": "cat-etf",
  "XAGUSDT.WATCH": "cat-commodity",
};

const FAV_KEYS = ["BTCUSDT.PERP", "ETHUSDT.PERP", "HYPEUSDT.WATCH", "XAUUSDT.WATCH"];

const LEVERAGED_KEYS = new Set([
  "SOXLUSDT", "SOXSUSDT", "TQQQUSDT", "SQQQUSDT", "UVXYUSDT", "MUUUSDT",
]);


// 一次性导入的 AI 标的清单分组（来源：用户的 ai-watchlist.md）。
// 只在首次加载时合并进 localStorage；之后用户可自由增删改，不受影响。
const SEED_GROUPS: CustomGroup[] = [
  { id: "ai-hw", name: "AI硬件" },
  { id: "ai-model", name: "AI模型层" },
  { id: "ai-compute", name: "AI算力DePIN" },
  { id: "ai-agent", name: "AI智能体" },
  { id: "ai-data", name: "AI数据层" },
  { id: "ai-other", name: "AI其他" },
];

const SEED_ASSIGNMENTS: Record<string, string> = {
  // A. AI 硬件
  "NVDAUSDT.PERP": "ai-hw",
  "AVGOUSDT.PERP": "ai-hw",
  "AMDUSDT.PERP": "ai-hw",
  "INTCUSDT.PERP": "ai-hw",
  "TSMUSDT.PERP": "ai-hw",
  "MUUSDT.PERP": "ai-hw",
  "SKHYNIXUSDT.WATCH": "ai-hw",
  "SKHYUSDT.WATCH": "ai-hw",
  "SNDKUSDT.WATCH": "ai-hw",
  "LITEUSDT.WATCH": "ai-hw",
  "AAOIUSDT.WATCH": "ai-hw",
  "ZHONGJIUSDT.WATCH": "ai-hw",
  "CXMTUSDT.WATCH": "ai-hw",
  "CRWVUSDT.PERP": "ai-hw",
  "NBISUSDT.WATCH": "ai-hw",
  "DELLUSDT.PERP": "ai-hw",
  "ORCLUSDT.PERP": "ai-hw",
  "MSFTUSDT.PERP": "ai-hw",
  "GOOGLUSDT.PERP": "ai-hw",
  "AMZNUSDT.PERP": "ai-hw",
  "METAUSDT.PERP": "ai-hw",
  "TSLAUSDT.PERP": "ai-hw",
  "QQQUSDT.WATCH": "ai-hw",
  "TQQQUSDT.WATCH": "ai-hw",
  "SQQQUSDT.WATCH": "ai-hw",
  "SOXLUSDT.WATCH": "ai-hw",
  "SOXSUSDT.WATCH": "ai-hw",
  "MINIMAXUSDT.WATCH": "ai-hw",
  "ZHIPUUSDT.WATCH": "ai-hw",
  "OPENAIUSDT.WATCH": "ai-hw",
  "UNITREEUSDT.WATCH": "ai-hw",
  "ANTUSDT.WATCH": "ai-hw",
  // B1. 智能网络 / 模型层
  "NEARUSDT.WATCH": "ai-model",
  "TAOUSDT.WATCH": "ai-model",
  "ICPUSDT.WATCH": "ai-model",
  "VVVUSDT.WATCH": "ai-model",
  "FETUSDT.WATCH": "ai-model",
  // B2. 算力 / DePIN
  "RENDERUSDT.WATCH": "ai-compute",
  "AKTUSDT.WATCH": "ai-compute",
  "IOUSDT.WATCH": "ai-compute",
  "ATHUSDT.WATCH": "ai-compute",
  "0GUSDT.WATCH": "ai-compute",
  // B3. AI 智能体（AI16Z 已不在币安合约列表，跳过）
  "VIRTUALUSDT.WATCH": "ai-agent",
  "GOATUSDT.WATCH": "ai-agent",
  "AIXBTUSDT.WATCH": "ai-agent",
  "ACTUSDT.WATCH": "ai-agent",
  "COOKIEUSDT.WATCH": "ai-agent",
  "ZEREBROUSDT.WATCH": "ai-agent",
  // B4. 数据层
  "GRASSUSDT.WATCH": "ai-data",
  "GRTUSDT.WATCH": "ai-data",
  "ARUSDT.WATCH": "ai-data",
  "FILUSDT.WATCH": "ai-data",
  "VANAUSDT.WATCH": "ai-data",
  // B5. 其他
  "WLDUSDT.WATCH": "ai-other",
  "LINKUSDT.WATCH": "ai-other",
  "EIGENUSDT.WATCH": "ai-other",
  "KAITOUSDT.WATCH": "ai-other",
};

function applySeed(cfg: GroupConfig): GroupConfig {
  if (readFlag(SEED_KEY)) return cfg;
  writeFlag(SEED_KEY);
  for (const g of SEED_GROUPS) {
    if (!cfg.groups.some((x) => x.id === g.id)) cfg.groups.push({ ...g });
  }
  // 文档分组优先；用户已有的自定义归属保留
  cfg.assignments = { ...SEED_ASSIGNMENTS, ...cfg.assignments };
  cfg.groupView = true;
  writeJson(KEY, cfg);
  return cfg;
}

// 一次性迁移：默认分组改名「收藏」+ 非收藏标的归入分类分组 + 指定标的进入收藏。
function applyFavMigration(cfg: GroupConfig): GroupConfig {
  try {
    if (localStorage.getItem(FAV_KEY)) return cfg;
    localStorage.setItem(FAV_KEY, "1");
  } catch {
    return cfg;
  }
  cfg.groups = cfg.groups.map((g) =>
    g.id === DEFAULT_GROUP ? { ...g, name: "收藏" } : g,
  );
  for (const g of CATEGORY_GROUPS) {
    if (!cfg.groups.some((x) => x.id === g.id)) cfg.groups.push({ ...g });
  }
  cfg.assignments = { ...cfg.assignments, ...FAV_MOVE };
  // 这些进入收藏（= 不归属任何分组）
  delete cfg.assignments["NVDAUSDT.PERP"];
  for (const k of FAV_KEYS) delete cfg.assignments[k];
  writeJson(KEY, cfg);
  return cfg;
}

// 「收藏」切换用：把标的放回它天然所属的分组
export function naturalGroupId(key: string, symbol: string, market?: string): string | null {
  const ai = SEED_ASSIGNMENTS[key];
  if (ai) return ai;
  const base = String(symbol || "")
    .replace(/USDT$/i, "")
    .replace(/^US\./i, "")
    .toUpperCase();
  if (["XAU", "XAG", "GC", "SI", "CL", "NG", "OIL"].includes(base)) return "cat-commodity";
  if (LEVERAGED_KEYS.has(String(symbol || "").toUpperCase())) return "cat-etf";
  if (market === "crypto") return "cat-crypto";
  return "cat-us";
}


function defaults(): GroupConfig {
  return {
    groups: [{ id: DEFAULT_GROUP, name: "收藏" }],
    assignments: {},
    collapsed: [],
    pinned: [],
    groupView: true,
  };
}

/**
 * 正股跟随合约分组：合约在自定义分组里时，对应正股放进同一分组。
 * 只补空缺，不覆盖用户后来手动调整的正股分组。
 */
function applyUnderlyingGroups(cfg: GroupConfig): GroupConfig {
  let assignments = cfg.assignments;
  let changed = false;
  for (const [contractKey, stockKey] of Object.entries(underlyingMap as Record<string, string>)) {
    const group = assignments[contractKey];
    if (!group || group === DEFAULT_GROUP) continue;
    if (!assignments[stockKey]) {
      if (!changed) assignments = { ...assignments };
      assignments[stockKey] = group;
      changed = true;
    }
  }
  if (!changed) return cfg;
  const next = { ...cfg, assignments };
  writeGroups(next);
  return next;
}

export function normalizeGroups(raw: unknown): GroupConfig {
  try {
    const value = (raw && typeof raw === "object" ? raw : {}) as Record<string, any>;
    const groups = Array.isArray(value.groups)
      ? value.groups.filter((g: any) => g && typeof g.id === "string" && typeof g.name === "string")
      : [];
    if (!groups.some((g: CustomGroup) => g.id === DEFAULT_GROUP)) {
      groups.unshift({ id: DEFAULT_GROUP, name: "收藏" });
    }
    return {
      groups,
      assignments: value.assignments && typeof value.assignments === "object" ? value.assignments : {},
      collapsed: Array.isArray(value.collapsed) ? value.collapsed.filter((x: any) => typeof x === "string") : [],
      pinned: Array.isArray(value.pinned) ? value.pinned.filter((x: any) => typeof x === "string") : [],
      groupView: value.groupView !== false,
      // 保留 undefined 语义：旧配置没有该字段时表示「未初始化」，与空数组（用户清空收藏）不同。
      favorites: Array.isArray(value.favorites)
        ? Array.from(new Set(value.favorites.filter((x: any): x is string => typeof x === "string")))
        : undefined,
    };
  } catch {
    return defaults();
  }
}

export function readGroups(): GroupConfig {
  let cfg: GroupConfig;
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || "{}");
    cfg = normalizeGroups(raw);
  } catch {
    cfg = defaults();
  }
  cfg = applyUnderlyingGroups(applyFavMigration(applySeed(cfg)));
  if (cfg.groups.some((g) => LEGACY_AUTO_GROUPS.has(g.id))) {
    cfg = { ...cfg, groups: cfg.groups.filter((g) => !LEGACY_AUTO_GROUPS.has(g.id)) };
    writeGroups(cfg);
  }
  return cfg;
}

export function writeGroups(config: GroupConfig) {
  try {
    localStorage.setItem(KEY, JSON.stringify(config));
  } catch {
    /* localStorage unavailable */
  }
}

export function newGroupId() {
  return `g-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
}

export { DEFAULT_GROUP };
