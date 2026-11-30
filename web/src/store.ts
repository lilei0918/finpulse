import { create } from "zustand";
import { useShallow } from "zustand/react/shallow";
import { markSnapshot } from "./perf";
import { bulkAlerts as bulkAlertsApi, createAlert, deleteAlert, fetchAlerts, patchAlert } from "./api";
import { readUiPrefs } from "./prefs";
import type { Meta, MetaItem, Snapshot, SourceStatus, Tick, Alert, AlertDraft, AlertEvent, LiveNewsItem } from "./types";

const THEME_KEY = "tboard_theme_v3";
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
  fiveMinute: Record<string, number>;
  sources: Record<string, SourceStatus>;
  connected: boolean;
  /** 行情排序/派生列表的低频时钟，默认每 4 秒推进一次。 */
  quoteClock: number;
  sortEveryMs: number;
  sortFrozen: boolean;
  watchKeys: string[];
  futuKeys: string[];
  order: string[];
  manual: boolean;
  tab: "watch" | "all" | "tradfi";
  category: string;
  selectedKey: string | null;
  theme: "dark" | "light";
  alerts: Alert[];
  alertEvents: AlertEvent[];
  alertEvent: { alert: Alert; event: AlertEvent } | null;
  alertDraft: AlertDraft | null;
  news1ms: LiveNewsItem[];
  news1msConnected: boolean;
  news1msError: string | null;
  newsEqn: LiveNewsItem[];
  newsEqnConnected: boolean;
  newsEqnError: string | null;
  settingsOpen: boolean;
  alertOpen: boolean;
  alertsOpen: boolean;
  init: () => () => void;
  hydrateMeta: (meta: Meta) => void;
  applySnapshot: (snap: Snapshot) => void;
  setTab: (tab: "watch" | "all" | "tradfi") => void;
  setCategory: (cat: string) => void;
  selectKey: (key: string | null) => void;
  setTheme: (theme: "dark" | "light") => void;
  setManualOrder: (order: string[]) => void;
  setSortEveryMs: (ms: number) => void;
  setSortFrozen: (frozen: boolean) => void;
  setSettingsOpen: (open: boolean) => void;
  setAlertOpen: (open: boolean) => void;
  setAlertsOpen: (open: boolean) => void;
  setAlertDraft: (draft: AlertDraft | null) => void;
  loadAlerts: () => Promise<void>;
  addAlert: (a: Partial<Alert>) => Promise<Alert | null>;
  updateAlert: (id: string, patch: Partial<Alert>) => Promise<void>;
  removeAlert: (id: string) => Promise<void>;
  bulkAlerts: (action: "enable" | "disable" | "delete", ids?: string[]) => Promise<void>;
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
  // 默认跟随 Hyperliquid 深色主题；用户手动切到浅色后才保持浅色。
  return localStorage.getItem(THEME_KEY) === "light" ? "light" : "dark";
}

const initialUi = readUiPrefs();

let pendingSnapshot: Snapshot | null = null;
let snapshotTimer: number | undefined;
let lastSortAt = 0;

function sameExtra(a: Record<string, any> = {}, b: Record<string, any> = {}): boolean {
  const ak = Object.keys(a), bk = Object.keys(b);
  if (ak.length !== bk.length) return false;
  for (const key of ak) {
    if (!(key in b)) return false;
    if (!Object.is(a[key], b[key])) return false;
  }
  return true;
}

function sameTick(a: Tick | undefined, b: Tick): boolean {
  if (!a) return false;
  return a.key === b.key
    && a.source === b.source
    && a.symbol === b.symbol
    && a.market === b.market
    && a.price === b.price
    && a.change_pct === b.change_pct
    && a.session === b.session
    && a.quality === b.quality
    && a.stale === b.stale
    && a.data_status === b.data_status
    // 时间/age 字段每轮都会变化；只要价格、状态和 extra 未变，保留旧对象引用，
    // 避免一次快照让所有 selector 同时失效。真正跨越 stale 阈值时 data_status/stale 会变。
    && sameExtra(a.extra, b.extra);
}

function sameSource(a: SourceStatus | undefined, b: SourceStatus): boolean {
  if (!a) return false;
  return a.name === b.name && a.connected === b.connected && a.detail === b.detail;
}

// Sample the displayed live quotes every five seconds, using server time.
const samples: { time: number; prices: Map<string, number> }[] = [];
function fiveMinuteChanges(snapshot: Snapshot): Record<string, number> {
  const now = snapshot.server_ts;
  const cutoff = now - 300_000;
  while (samples.length > 1 && samples[1].time <= cutoff) samples.shift();
  const base = samples[0];
  const last = samples[samples.length - 1];
  const sample = !last || now - last.time >= 5000;
  const prices = new Map<string, number>();
  const changes: Record<string, number> = {};
  for (const [key, tick] of Object.entries(snapshot.ticks)) {
    if (tick.data_status !== "live" || tick.price == null || tick.price <= 0) continue;
    if (sample) prices.set(key, tick.price);
    const start = base?.prices.get(key);
    if (start && base.time <= cutoff && cutoff - base.time <= 7500) {
      changes[key] = (tick.price / start - 1) * 100;
    }
  }
  if (sample) samples.push({ time: now, prices });
  return changes;
}

export const useApp = create<AppState>((set, get) => ({
  meta: null,
  ticks: {},
  fiveMinute: {},
  sources: {},
  connected: false,
  watchKeys: [],
  futuKeys: [],
  quoteClock: 0,
  sortEveryMs: 4000,
  sortFrozen: false,
  order: [],
  manual: readManual().length > 0,
  tab: initialUi.tab,
  category: initialUi.category,
  selectedKey: null,
  theme: readTheme(),
  alerts: [],
  alertEvents: [],
  alertEvent: null,
  alertDraft: null,
  news1ms: [],
  news1msConnected: false,
  news1msError: null,
  newsEqn: [],
  newsEqnConnected: false,
  newsEqnError: null,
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
      ws.onopen = () => {
        set({ connected: true });
        get().loadAlerts();
      };
      ws.onclose = () => {
        samples.length = 0;
        pendingSnapshot = null;
        set({ connected: false, fiveMinute: {} });
        if (!closed) retry = window.setTimeout(connect, 2000);
      };
      ws.onerror = () => { try { ws?.close(); } catch { /* ignore */ } };
      ws.onmessage = (ev) => {
        let msg: any;
        try { msg = JSON.parse(ev.data); } catch { return; }
        if (msg.type === "meta") get().hydrateMeta(msg as Meta);
        else if (msg.type === "snapshot") get().applySnapshot(msg as Snapshot);
        else if (msg.type === "alert" && msg.alert && msg.event) {
          const alert = msg.alert as Alert;
          const event = msg.event as AlertEvent;
          set({
            alerts: [alert, ...get().alerts.filter((a) => a.id !== alert.id)],
            alertEvents: [event, ...get().alertEvents].slice(0, 200),
            alertEvent: { alert, event },
          });
        } else if (msg.type === "news_1ms_snapshot") {
          set({
            news1ms: Array.isArray(msg.data) ? msg.data.slice(0, 200) : [],
            news1msConnected: !!msg.connected,
            news1msError: msg.last_error || null,
          });
        } else if (msg.type === "news_1ms") {
          const item = msg.data as LiveNewsItem;
          if (!item?.id) return;
          const list = get().news1ms.filter((x) => String(x.id) !== String(item.id));
          set({ news1ms: [item, ...list].slice(0, 200) });
        } else if (msg.type === "news_1ms_status") {
          set({ news1msConnected: !!msg.connected, news1msError: msg.last_error || null });
        } else if (msg.type === "news_eqn_snapshot") {
          set({
            newsEqn: Array.isArray(msg.data) ? msg.data.slice(0, 200) : [],
            newsEqnConnected: !!msg.connected,
            newsEqnError: msg.last_error || null,
          });
        } else if (msg.type === "news_eqn") {
          const item = msg.data as LiveNewsItem;
          if (!item?.id) return;
          const list = get().newsEqn.filter((x) => String(x.id) !== String(item.id));
          set({ newsEqn: [item, ...list].slice(0, 200) });
        } else if (msg.type === "news_eqn_status") {
          set({ newsEqnConnected: !!msg.connected, newsEqnError: msg.last_error || null });
        }
      };
    };
    connect();
    get().reloadWatchlist();
    return () => {
      closed = true;
      if (retry) window.clearTimeout(retry);
      if (snapshotTimer) window.cancelAnimationFrame(snapshotTimer);
      snapshotTimer = undefined;
      pendingSnapshot = null;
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

  applySnapshot: (snap) => {
    pendingSnapshot = snap;
    if (snapshotTimer) return;
    snapshotTimer = window.requestAnimationFrame(() => {
      const next = pendingSnapshot;
      pendingSnapshot = null;
      snapshotTimer = undefined;
      if (next) {
        const current = useApp.getState();
        const incoming = next.ticks || {};
        let ticks = current.ticks;
        let changed = 0;
        for (const [key, tick] of Object.entries(incoming)) {
          if (sameTick(ticks[key], tick)) continue;
          if (ticks === current.ticks) ticks = { ...ticks };
          ticks[key] = tick;
          changed += 1;
        }
        for (const key of Object.keys(ticks)) {
          if (key in incoming) continue;
          if (ticks === current.ticks) ticks = { ...ticks };
          delete ticks[key];
          changed += 1;
        }

        let sources = current.sources;
        const incomingSources = next.sources || {};
        for (const [name, status] of Object.entries(incomingSources)) {
          if (sameSource(sources[name], status)) continue;
          if (sources === current.sources) sources = { ...sources };
          sources[name] = status;
        }

        const fromServer: Record<string, number> = {};
        for (const [key, tick] of Object.entries(incoming)) {
          const value = (tick as any).extra?.change_5m;
          if (value != null && Number.isFinite(Number(value))) fromServer[key] = Number(value);
        }
        const fiveMinute = { ...fiveMinuteChanges(next), ...fromServer };
        const now = Date.now();
        let quoteClock = current.quoteClock;
        if (!current.sortFrozen && now - lastSortAt >= current.sortEveryMs) {
          quoteClock += 1;
          lastSortAt = now;
        }
        markSnapshot(Number(next.server_ts || 0), Object.keys(incoming).length, changed);
        if (changed || sources !== current.sources || quoteClock !== current.quoteClock) {
          useApp.setState({ ticks, fiveMinute, sources, quoteClock });
        }
      }
    });
  },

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
  setSortEveryMs: (ms) => {
    const value = Math.max(1000, Math.min(60_000, Number(ms) || 4000));
    set({ sortEveryMs: value });
  },
  setSortFrozen: (sortFrozen) => set({ sortFrozen }),
  setSettingsOpen: (settingsOpen) => set({ settingsOpen }),
  setAlertOpen: (alertOpen) => set({ alertOpen }),
  setAlertsOpen: (alertsOpen) => set({ alertsOpen }),
  setAlertDraft: (alertDraft) => set({ alertDraft }),

  loadAlerts: async () => {
    try {
      let data = await fetchAlerts();
      // 兼容旧版：后端还没有提醒时，把浏览器里的旧提醒迁到后端。
      if (!data.alerts?.length) {
        const legacy = readAlerts();
        if (legacy.length) {
          for (const alert of legacy) await createAlert(alert);
          localStorage.removeItem(ALERT_KEY);
          data = await fetchAlerts();
        }
      }
      set({ alerts: data.alerts || [], alertEvents: [...(data.events || [])].reverse() });
    } catch {
      /* backend unavailable */
    }
  },
  addAlert: async (a) => {
    try {
      const data = await createAlert(a);
      set({ alerts: [data.alert, ...get().alerts.filter((x) => x.id !== data.alert.id)] });
      return data.alert;
    } catch {
      return null;
    }
  },
  updateAlert: async (id, patch) => {
    try {
      const data = await patchAlert(id, patch);
      set({ alerts: get().alerts.map((a) => (a.id === id ? data.alert : a)) });
    } catch {
      /* keep current list */
    }
  },
  removeAlert: async (id) => {
    try {
      await deleteAlert(id);
      set({ alerts: get().alerts.filter((a) => a.id !== id) });
    } catch {
      /* keep current list */
    }
  },
  bulkAlerts: async (action, ids) => {
    try {
      const data = await bulkAlertsApi(action, ids);
      set({ alerts: data.alerts || [], alertEvents: [...(data.events || [])].reverse() });
    } catch {
      /* keep current list */
    }
  },

  reloadWatchlist: async () => {
    try {
      const data = await fetch("/api/watchlist", { cache: "no-store" }).then((r) => r.json());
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
  if (a >= 1e12) return `${(n / 1e12).toFixed(2)}T`;
  if (a >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
  if (a >= 1e6) return `${(n / 1e6).toFixed(2)}M`;
  if (a >= 1e3) return `${(n / 1e3).toFixed(1)}K`;
  return n.toFixed(0);
}

export function useTick(key: string): Tick | undefined {
  return useApp((s) => s.ticks[key]);
}

export function useFiveMinute(key: string): number | undefined {
  return useApp((s) => s.fiveMinute[key]);
}

export function useSourceConnected(key: string): boolean {
  return useApp((s) => {
    const tick = s.ticks[key];
    return tick?.source ? s.sources[tick.source]?.connected !== false : true;
  });
}

export type WatchTick = {
  price: number | null;
  change_pct: number | null;
  data_status?: Tick["data_status"];
  stale: boolean;
  source?: string;
  stale_secs?: number;
  age_ms?: number | null;
};

export function useWatchTick(key: string): WatchTick | undefined {
  return useApp(useShallow((s) => {
    const tick = s.ticks[key];
    if (!tick) return undefined;
    const showAge = tick.data_status === "delayed" || tick.stale;
    return {
      price: tick.price,
      change_pct: tick.change_pct,
      data_status: tick.data_status,
      stale: tick.stale,
      source: tick.source,
      stale_secs: showAge ? tick.stale_secs : undefined,
      age_ms: showAge ? tick.age_ms : undefined,
    };
  }));
}
