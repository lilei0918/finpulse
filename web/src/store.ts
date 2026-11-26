import { create } from "zustand";
import { readUiPrefs } from "./prefs";
import type { Meta, MetaItem, Snapshot, SourceStatus, Tick, Alert } from "./types";

const THEME_KEY = "tboard_theme_v2";
const MANUAL_KEY = "tboard_watch_order";
const ALERT_KEY = "tboard_alerts_v1";

export const WATCH_GROUP_ORDER = [
  "加密货币·主流",
  "加密货币·Meme",
  "美股·杠杆ETF",
  "美股·个股/ETF",
  "港股",
  "A股",
  "商品",
  "其他市场",
];
const LEVERAGED = new Set(["SOXLUSDT", "SOXSUSDT", "TQQQUSDT", "SQQQUSDT", "UVXYUSDT", "MUUUSDT"]);
const MEME_RE = /(PEPE|BONK|DOGE|WIF|FARTCOIN|PENGU|FLOKI|SPX|PUMP|BRETT|MEW|SHIB)/;

export function groupFor(item: MetaItem): string {
  const tag = item.tag || "";
  const sym = String(item.symbol || "").toUpperCase();
  if (tag === "加密" || item.market === "crypto") {
    return MEME_RE.test(sym) ? "加密货币·Meme" : "加密货币·主流";
  }
  if (tag === "港股") return "港股";
  if (tag === "A股") return "A股";
  if (tag === "商品") return "商品";
  if (tag === "韩国" || tag === "盘前") return "其他市场";
  if (LEVERAGED.has(sym)) return "美股·杠杆ETF";
  return "美股·个股/ETF";
}

export function groupLabel(g: string): string {
  return g === "美股·个股/ETF" ? "美股 · 个股/ETF" : g === "其他市场" ? "其他市场 · 盘前/韩国" : g.replace("·", " · ");
}

interface AppState {
  meta: Meta | null;
  ticks: Record<string, Tick>;
  sources: Record<string, SourceStatus>;
  connected: boolean;
  watchKeys: string[];
  futuKeys: string[];
  order: string[];
  manual: boolean;
  tab: "watch" | "futu";
  category: string;
  selectedKey: string | null;
  theme: "dark" | "light";
  alerts: Alert[];
  settingsOpen: boolean;
  alertOpen: boolean;
  alertsOpen: boolean;
  init: () => () => void;
  hydrateMeta: (meta: Meta) => void;
  applySnapshot: (snap: Snapshot) => void;
  setTab: (tab: "watch" | "futu") => void;
  setCategory: (cat: string) => void;
  selectKey: (key: string | null) => void;
  setTheme: (theme: "dark" | "light") => void;
  setManualOrder: (order: string[]) => void;
  setSettingsOpen: (open: boolean) => void;
  setAlertOpen: (open: boolean) => void;
  setAlertsOpen: (open: boolean) => void;
  addAlert: (a: Alert) => void;
  updateAlert: (id: string, patch: Partial<Alert>) => void;
  removeAlert: (id: string) => void;
  reloadWatchlist: () => Promise<void>;
}

function readManual(): string[] {
  try {
    const raw = JSON.parse(localStorage.getItem(MANUAL_KEY) || "[]");
    return Array.isArray(raw) ? raw.filter((x) => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function readAlerts(): Alert[] {
  try {
    const raw = JSON.parse(localStorage.getItem(ALERT_KEY) || "[]");
    return Array.isArray(raw) ? raw : [];
  } catch {
    return [];
  }
}

function readTheme(): "dark" | "light" {
  return localStorage.getItem(THEME_KEY) === "dark" ? "dark" : "light";
}

const initialUi = readUiPrefs();

export const useApp = create<AppState>((set, get) => ({
  meta: null,
  ticks: {},
  sources: {},
  connected: false,
  watchKeys: [],
  futuKeys: [],
  order: [],
  manual: readManual().length > 0,
  tab: initialUi.tab,
  category: initialUi.category,
  selectedKey: null,
  theme: readTheme(),
  alerts: readAlerts(),
  settingsOpen: false,
  alertOpen: false,
  alertsOpen: false,

  init: () => {
    let ws: WebSocket | null = null;
    let closed = false;
    let retry: number | undefined;
    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws`);
      ws.onopen = () => set({ connected: true });
      ws.onclose = () => {
        set({ connected: false });
        if (!closed) retry = window.setTimeout(connect, 2000);
      };
      ws.onerror = () => { try { ws?.close(); } catch { /* ignore */ } };
      ws.onmessage = (ev) => {
        let msg: any;
        try { msg = JSON.parse(ev.data); } catch { return; }
        if (msg.type === "meta") get().hydrateMeta(msg as Meta);
        else if (msg.type === "snapshot") get().applySnapshot(msg as Snapshot);
      };
    };
    connect();
    get().reloadWatchlist();
    return () => {
      closed = true;
      if (retry) window.clearTimeout(retry);
      ws?.close();
    };
  },

  hydrateMeta: (meta) => {
    const items = Object.fromEntries(
      Object.entries(meta.items || {}).map(([k, v]) => [k, { ...v, key: k }]),
    );
    const normalized = { ...meta, items };
    const group = (meta.groups || []).find((g) => g.id === "user:watchlist");
    const watchKeys = group ? group.keys.filter((k) => items[k]) : [];
    const futuSet = new Set<string>();
    for (const g of meta.groups || []) {
      if (g.market !== "us") continue;
      for (const k of g.keys) {
        const item = items[k];
        if (item && item.source === "futu") futuSet.add(k);
      }
    }
    const prev = get().order.length ? get().order : readManual();
    const order = [...prev.filter((k) => watchKeys.includes(k)), ...watchKeys.filter((k) => !prev.includes(k))];
    const manual = get().manual || readManual().length > 0;
    let selectedKey = get().selectedKey;
    if (!selectedKey && watchKeys.length) {
      selectedKey = watchKeys.find((k) => k.startsWith("NVDAUSDT"))
        || watchKeys.find((k) => /AAPLUSDT|MSFTUSDT|TSLAUSDT/.test(k))
        || watchKeys[0];
    }
    set({ meta: normalized, watchKeys, futuKeys: [...futuSet], order, manual, selectedKey });  },

  applySnapshot: (snap) => set({ ticks: snap.ticks || {}, sources: snap.sources || {} }),

  setTab: (tab) => set({ tab }),
  setCategory: (category) => set({ category }),
  selectKey: (selectedKey) => set({ selectedKey }),
  setTheme: (theme) => {
    localStorage.setItem(THEME_KEY, theme);
    document.documentElement.dataset.theme = theme;
    set({ theme });
  },
  setManualOrder: (order) => {
    localStorage.setItem(MANUAL_KEY, JSON.stringify(order));
    set({ order, manual: true });
  },
  setSettingsOpen: (settingsOpen) => set({ settingsOpen }),
  setAlertOpen: (alertOpen) => set({ alertOpen }),
  setAlertsOpen: (alertsOpen) => set({ alertsOpen }),

  addAlert: (a) => {
    const alerts = [a, ...get().alerts];
    localStorage.setItem(ALERT_KEY, JSON.stringify(alerts));
    set({ alerts });
  },
  updateAlert: (id, patch) => {
    const alerts = get().alerts.map((a) => (a.id === id ? { ...a, ...patch } : a));
    localStorage.setItem(ALERT_KEY, JSON.stringify(alerts));
    set({ alerts });
  },
  removeAlert: (id) => {
    const alerts = get().alerts.filter((a) => a.id !== id);
    localStorage.setItem(ALERT_KEY, JSON.stringify(alerts));
    set({ alerts });
  },

  reloadWatchlist: async () => {
    try {
      const data = await fetch("/api/watchlist").then((r) => r.json());
      if (Array.isArray(data.keys)) {
        const order = get().order.length ? get().order : readManual();
        const keys = data.keys as string[];
        set({
          watchKeys: keys,
          order: [...order.filter((k) => keys.includes(k)), ...keys.filter((k) => !order.includes(k))],
        });
        if (!get().selectedKey && keys.length) {
          set({ selectedKey: keys.find((k) => k.startsWith("NVDAUSDT")) || keys.find((k) => /AAPLUSDT|MSFTUSDT|TSLAUSDT/.test(k)) || keys[0] });
        }
      }
    } catch {
      /* backend unavailable */
    }
  },
}));

export function displaySymbol(item: MetaItem): string {
  return item.symbol || item.key;
}

export function sortedWatchKeys(state: AppState): string[] {
  if (!state.meta) return [];
  const keys = [...state.watchKeys];
  if (state.manual) {
    const rank = new Map(state.order.map((k, i) => [k, i]));
    return keys.sort((a, b) => (rank.get(a) ?? 1e9) - (rank.get(b) ?? 1e9));
  }
  const rank = new Map(WATCH_GROUP_ORDER.map((g, i) => [g, i]));
  return keys.sort((a, b) => {
    const ia = state.meta!.items[a];
    const ib = state.meta!.items[b];
    if (!ia || !ib) return 0;
    const ga = rank.get(groupFor(ia)) ?? 99;
    const gb = rank.get(groupFor(ib)) ?? 99;
    if (ga !== gb) return ga - gb;
    const va = Number(state.ticks[a]?.extra?.turnover ?? -1);
    const vb = Number(state.ticks[b]?.extra?.turnover ?? -1);
    return vb - va;
  });
}

export function fmtPrice(x: number | null | undefined): string {
  if (x == null || !Number.isFinite(Number(x))) return "—";
  const n = Number(x);
  const abs = Math.abs(n);
  const dec = abs >= 100 ? 2 : abs >= 1 ? 3 : abs >= 0.01 ? 5 : 8;
  return n.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });
}

export function fmtPct(x: number | null | undefined): string {
  if (x == null || !Number.isFinite(Number(x))) return "—";
  const n = Number(x);
  return `${n > 0 ? "+" : ""}${n.toFixed(2)}%`;
}

export function fmtCompact(x: number | null | undefined): string {
  if (x == null || !Number.isFinite(Number(x))) return "—";
  const n = Number(x);
  const a = Math.abs(n);
  if (a >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `${(n / 1e3).toFixed(1)}K`;
  return n.toFixed(0);
}
