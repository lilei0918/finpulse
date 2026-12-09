import { create } from "zustand";
import { useShallow } from "zustand/react/shallow";
import { markSnapshot } from "./perf";
import { deltaBase, mergeSources, mergeTicks, type TickQuality } from "./snapshotMerge";
import { readTheme, readUpdown, writeTheme, writeUpdown, type ThemeId, type Updown } from "./theme";
import {
  bulkAlerts as bulkAlertsApi,
  cancelPaperOrder,
  cancelRealOrder,
  closePaperPosition,
  closeRealPosition,
  createAlert,
  deleteAlert,
  fetchAlerts,
  fetchHealth,
  fetchMarketSessions,
  fetchPaperAccount,
  fetchPaperOrders,
  fetchPaperPositions,
  fetchRealAccount,
  fetchRealOrders,
  fetchRealPositions,
  fetchRealStatus,
  patchAlert,
  placePaperOrder,
  placeRealOrder,
  resetPaperAccount,
  setPaperLeverage,
} from "./api";
import { readUiPrefs } from "./prefs";
import { STORAGE_KEYS, readJson, writeJson } from "./storage";
import type { Meta, MetaItem, Snapshot, SnapshotDelta, SourceStatus, Tick, Alert, AlertDraft, AlertEvent, LiveNewsItem, CryptoMode, HealthPayload, PaperAccount, PaperOrder, PaperPosition, MarketSessionRow } from "./types";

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

export interface LiveKline {
  bar: number[];
  closed: boolean;
  /** 后端 WS 收到币安消息的时间。 */
  recvTs: number;
  /** 币安事件时间（交易所侧）。 */
  exchangeTs: number;
  /** 后端广播时间。 */
  broadcastTs: number;
  /** 浏览器收到并写入 Zustand 的时间。 */
  receivedAt: number;
}

interface AppState {
  meta: Meta | null;
  ticks: Record<string, Tick>;
  /** 币安 K 线 WS 的实时末根：key = `${symbol}|${interval}`。 */
  liveKlines: Record<string, LiveKline>;
  tickQuality: Record<string, TickQuality>;
  fiveMinute: Record<string, number>;
  /** 低频成交额快照：排序用它，避免每个快照都重排 250+ 行。 */
  turnover: Record<string, number>;
  sources: Record<string, SourceStatus>;
  /** 加密行情当前来源（币安 / OKX 备用）与切换原因。 */
  cryptoMode: CryptoMode;
  connected: boolean;
  /** 最近一次完整/增量快照被应用到 store 的浏览器时间；连接握手后重置为 0。 */
  snapshotAt: number;
  /** 行情排序/派生列表的低频时钟，默认每 4 秒推进一次。 */
  quoteClock: number;
  sortEveryMs: number;
  sortFrozen: boolean;
  /**
   * 命令面板打开时冻结行情渲染：`applySnapshot` 只写 `pendingSnapshot`，不 `setState`。
   *
   * 与 `sortFrozen`（冻结列表排序，鼠标悬停时用）**不是一回事**：前者冻结整条
   * 行情更新链路，后者只冻结一次排序结果。
   */
  snapshotPaused: boolean;
  /** 各市场时段（`/api/market-sessions`），30 秒轮询；失败时保留上一次结果。 */
  marketSessions: MarketSessionRow[] | null;
  /** 最近一次 `/api/market-sessions` 的 `server_ts`，供顶栏校正时钟偏移。 */
  marketSessionsTs: number;
  watchKeys: string[];
  futuKeys: string[];
  order: string[];
  manual: boolean;
  tab: "watch" | "all" | "tradfi";
  category: string;
  selectedKey: string | null;
  theme: ThemeId;
  updown: Updown;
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
  healthOpen: boolean;
  healthPayload: HealthPayload | null;
  tradingDockOpen: boolean;
  tradingVenue: "binance" | "okx" | "oms";
  tradingDockSymbol: string | null;
  tradingDockSide: "buy" | "sell" | null;
  paperAccount: PaperAccount | null;
  paperPositions: PaperPosition[];
  paperOrders: PaperOrder[];
  tradingMode: "paper" | "real";
  realStatus: import("./types").RealStatus | null;
  realAccount: import("./types").RealAccount | null;
  realPositions: import("./types").RealPosition[];
  realOrders: import("./types").RealOrder[];
  init: () => () => void;
  hydrateMeta: (meta: Meta) => void;
  applySnapshot: (snap: Snapshot) => void;
  applySnapshotDelta: (delta: SnapshotDelta) => void;
  applyKline: (symbol: string, interval: string, bar: number[], closed: boolean, recvTs: number, exchangeTs?: number, broadcastTs?: number) => void;
  setTab: (tab: "watch" | "all" | "tradfi") => void;
  setCategory: (cat: string) => void;
  selectKey: (key: string | null) => void;
  setTheme: (theme: ThemeId) => void;
  setUpdown: (updown: Updown) => void;
  setManualOrder: (order: string[]) => void;
  setSortEveryMs: (ms: number) => void;
  setSortFrozen: (frozen: boolean) => void;
  setSnapshotPaused: (paused: boolean) => void;
  refreshMarketSessions: () => Promise<void>;
  setSettingsOpen: (open: boolean) => void;
  setAlertOpen: (open: boolean) => void;
  setAlertsOpen: (open: boolean) => void;
  setHealthOpen: (open: boolean) => void;
  setHealthPayload: (payload: HealthPayload | null) => void;
  setTradingDockOpen: (open: boolean) => void;
  setTradingVenue: (venue: "binance" | "okx" | "oms") => void;
  openTradingDock: (symbol?: string | null, side?: "buy" | "sell") => void;
  closeTradingDock: () => void;
  loadPaper: () => Promise<void>;
  placePaperOrder: (side: "buy" | "sell", symbol: string, qty: number, type: "market" | "limit", price?: number) => Promise<PaperOrder | null>;
  cancelPaperOrder: (id: string) => Promise<void>;
  closePaperPosition: (symbol: string, qty?: number) => Promise<PaperOrder | null>;
  setPaperLeverage: (leverage: number) => Promise<void>;
  resetPaperAccount: (balance?: number, leverage?: number) => Promise<void>;
  setTradingMode: (mode: "paper" | "real") => void;
  loadReal: () => Promise<void>;
  placeRealOrder: (side: "buy" | "sell", symbol: string, qty: number, type: "market" | "limit", price?: number) => Promise<import("./types").RealOrder | null>;
  cancelRealOrder: (symbol: string, orderId: string) => Promise<void>;
  closeRealPosition: (symbol: string) => Promise<import("./types").RealOrder | null>;
  setAlertDraft: (draft: AlertDraft | null) => void;
  loadAlerts: () => Promise<void>;
  addAlert: (a: Partial<Alert>) => Promise<Alert | null>;
  updateAlert: (id: string, patch: Partial<Alert>) => Promise<void>;
  removeAlert: (id: string) => Promise<void>;
  bulkAlerts: (action: "enable" | "disable" | "delete", ids?: string[]) => Promise<void>;
  reloadWatchlist: () => Promise<void>;
}

function readManual(): string[] {
  const raw = readJson<unknown>(STORAGE_KEYS.watchOrder, []);
  return Array.isArray(raw) ? raw.filter((x): x is string => typeof x === "string") : [];
}

function readAlerts(): Alert[] {
  const raw = readJson<unknown>(STORAGE_KEYS.alerts, []);
  return Array.isArray(raw) ? raw : [];
}

const initialUi = readUiPrefs();

let pendingSnapshot: Snapshot | null = null;
let lastSnapshot: Snapshot | null = null;
let snapshotTimer: number | undefined;
let lastSortAt = 0;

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

/**
 * 在下一帧把 `pendingSnapshot` 应用进 store（一帧内多次快照自动合并）。
 *
 * 冻结期间（`snapshotPaused`）不排帧；解冻时由 `setSnapshotPaused(false)`
 * 调一次 `scheduleFlush()` 把最新一帧补上，不补放历史帧。
 */
function flushPendingSnapshot(): void {
  const next = pendingSnapshot;
  pendingSnapshot = null;
  snapshotTimer = undefined;
  if (!next) return;
  lastSnapshot = next;
  const current = useApp.getState();
  const incoming = next.ticks || {};
  const merged = mergeTicks(current.ticks, current.tickQuality, incoming);
  const ticks = merged.ticks;
  const tickQuality = merged.quality;
  const changed = merged.changed;
  const sources = mergeSources(current.sources, next.sources || {});
  const incomingMode = next.crypto_mode;
  const modeChanged = !!incomingMode && (
    incomingMode.mode !== current.cryptoMode.mode
    || incomingMode.active !== current.cryptoMode.active
    || incomingMode.reason !== current.cryptoMode.reason
  );
  const cryptoMode = modeChanged ? incomingMode! : current.cryptoMode;

  const fromServer: Record<string, number> = {};
  for (const [key, tick] of Object.entries(incoming)) {
    const value = (tick as any).extra?.change_5m;
    if (value != null && Number.isFinite(Number(value))) fromServer[key] = Number(value);
  }
  const fiveMinute = { ...fiveMinuteChanges(next), ...fromServer };
  const now = Date.now();
  let quoteClock = current.quoteClock;
  let turnover = current.turnover;
  if (!current.sortFrozen && now - lastSortAt >= current.sortEveryMs) {
    quoteClock += 1;
    lastSortAt = now;
    const snapshotTurnover: Record<string, number> = {};
    for (const [key, tick] of Object.entries(ticks)) {
      const v = tick?.extra?.turnover;
      if (v != null) snapshotTurnover[key] = Number(v);
    }
    turnover = snapshotTurnover;
  }
  markSnapshot(Number(next.server_ts || 0), Object.keys(incoming).length, changed);
  if (changed || tickQuality !== current.tickQuality || sources !== current.sources
    || modeChanged || quoteClock !== current.quoteClock || turnover !== current.turnover
    || current.snapshotAt !== now) {
    useApp.setState({ ticks, tickQuality, fiveMinute, sources, cryptoMode, quoteClock, turnover, snapshotAt: now });
  }
}

/** 排一帧；`snapshotTimer` 去重，保证一个 rAF 内最多应用一次。 */
function scheduleFlush(): void {
  if (snapshotTimer) return;
  snapshotTimer = window.requestAnimationFrame(flushPendingSnapshot);
}

export const useApp = create<AppState>((set, get) => ({
  meta: null,
  ticks: {},
  liveKlines: {},
  tickQuality: {},
  fiveMinute: {},
  turnover: {},
  sources: {},
  cryptoMode: { mode: "auto", active: "binance", reason: "", since: 0 },
  connected: false,
  snapshotAt: 0,
  watchKeys: [],
  futuKeys: [],
  quoteClock: 0,
  sortEveryMs: 4000,
  sortFrozen: false,
  snapshotPaused: false,
  marketSessions: null,
  marketSessionsTs: 0,
  order: [],
  manual: readManual().length > 0,
  tab: initialUi.tab,
  category: initialUi.category,
  selectedKey: null,
  theme: readTheme(),
  updown: readUpdown(),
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
  healthOpen: false,
  healthPayload: null,
  tradingDockOpen: false,
  tradingVenue: "oms",
  tradingDockSymbol: null,
  tradingDockSide: null,
  paperAccount: null,
  paperPositions: [],
  paperOrders: [],
  tradingMode: "paper",
  realStatus: null,
  realAccount: null,
  realPositions: [],
  realOrders: [],

  init: () => {
    let ws: WebSocket | null = null;
    let closed = false;
    let retry: number | undefined;
    let healthTimer: number | undefined;
    let sessionsTimer: number | undefined;
    const pollHealth = async () => {
      // 页面隐藏时不轮询，避免后台标签页持续占用后端与电量。
      if (document.hidden) return;
      try {
        const payload = await fetchHealth();
        set({ healthPayload: payload });
      } catch {
        /* keep previous payload on transient errors */
      }
    };
    let retryDelay = 2000;
    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws`);
      ws.onopen = () => {
        retryDelay = 2000;
        // 新连接不能继承旧连接的完整帧；首个完整快照到达前，增量无基准可合并。
        pendingSnapshot = null;
        lastSnapshot = null;
        set({ connected: true, snapshotAt: 0 });
        get().loadAlerts();
      };
      ws.onclose = () => {
        samples.length = 0;
        pendingSnapshot = null;
        lastSnapshot = null;
        set({ connected: false, snapshotAt: 0, fiveMinute: {} });
        if (!closed) {
          // 指数退避 + 上限：网络/后端长时间不可用时不要每 2 秒重连。
          retry = window.setTimeout(connect, retryDelay);
          retryDelay = Math.min(retryDelay * 2, 30_000);
        }
      };
      ws.onerror = () => { try { ws?.close(); } catch { /* ignore */ } };
      ws.onmessage = (ev) => {
        let msg: any;
        try { msg = JSON.parse(ev.data); } catch { return; }
        if (msg.type === "meta") get().hydrateMeta(msg as Meta);
        else if (msg.type === "kline" && msg.symbol && msg.interval && Array.isArray(msg.bar)) {
          get().applyKline(
            msg.symbol, msg.interval, msg.bar, !!msg.closed,
            Number(msg.recv_ts || Date.now()),
            Number(msg.exchange_ts || 0),
            Number(msg.broadcast_ts || 0),
          );
        } else if (msg.type === "snapshot") get().applySnapshot(msg as Snapshot);
        else if (msg.type === "snapshot_delta") get().applySnapshotDelta(msg as SnapshotDelta);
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
    pollHealth();
    healthTimer = window.setInterval(pollHealth, 5000);
    // 市场时段：30 秒轮询一次（时段边界最小粒度是分钟），失败保留上一次结果。
    void get().refreshMarketSessions();
    sessionsTimer = window.setInterval(() => {
      if (document.hidden) return;
      void get().refreshMarketSessions();
    }, 30_000);
    const onVisible = () => {
      if (document.hidden) return;
      void pollHealth();
      void get().refreshMarketSessions();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      closed = true;
      if (retry) window.clearTimeout(retry);
      if (healthTimer) window.clearInterval(healthTimer);
      if (sessionsTimer) window.clearInterval(sessionsTimer);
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

  applyKline: (symbol, interval, bar, closed, recvTs, exchangeTs = 0, broadcastTs = 0) => {
    const key = `${symbol}|${interval}`;
    const current = get().liveKlines;
    const now = Date.now();
    const next: Record<string, LiveKline> = { ...current, [key]: {
      bar, closed, recvTs, exchangeTs, broadcastTs, receivedAt: now,
    } };
    // 最多保留 64 个活跃标的，防止长时间切换后无限增长。
    if (Object.keys(next).length > 64) {
      const oldest = Object.entries(next).sort((a, b) => a[1].receivedAt - b[1].receivedAt)[0];
      if (oldest) delete next[oldest[0]];
    }
    const w = window as unknown as {
      __FINPULSE_KLINE_LATENCY__?: number[];
      __FINPULSE_KLINE_STAGES__?: Record<string, number[]>;
    };
    // 分段延迟：不得把内部传输延迟当作完整“交易所→渲染”延迟。
    const stages = w.__FINPULSE_KLINE_STAGES__ ?? (w.__FINPULSE_KLINE_STAGES__ = {});
    const push = (name: string, value: number) => {
      if (!Number.isFinite(value) || value < 0 || value > 600_000) return;
      const list = stages[name] ?? (stages[name] = []);
      list.push(value);
      if (list.length > 500) list.shift();
    };
    push("exchange_to_local", recvTs - exchangeTs);
    push("local_to_broadcast", broadcastTs - recvTs);
    push("browser_to_zustand", now - broadcastTs);
    const latency = now - recvTs;
    if (!w.__FINPULSE_KLINE_LATENCY__) w.__FINPULSE_KLINE_LATENCY__ = [];
    w.__FINPULSE_KLINE_LATENCY__.push(latency);
    if (w.__FINPULSE_KLINE_LATENCY__.length > 500) w.__FINPULSE_KLINE_LATENCY__.shift();
    set({ liveKlines: next });
  },

  applySnapshot: (snap) => {
    pendingSnapshot = snap;
    // 冻结期（命令面板打开）：只留最新一帧，不排 rAF、不 setState，
    // 于是 ticks / quoteClock / turnover 全部不变，列表不会每秒跳动。
    if (get().snapshotPaused) return;
    scheduleFlush();
  },

  applySnapshotDelta: (delta) => {
    // 服务端每秒只发变化的 tick；没有基准帧（极少数握手竞态）时丢弃，
    // 下一帧 30 秒全量会补齐。
    const base = deltaBase(pendingSnapshot, lastSnapshot);
    if (!base) return;
    const ticks = { ...base.ticks };
    for (const [key, patch] of Object.entries(delta.ticks || {})) {
      const previous = ticks[key];
      if (!previous) {
        ticks[key] = patch as Tick;
        continue;
      }
      // 服务端只发变化字段；extra 递归合并，extra_removed 删除消失的键。
      const source = patch as unknown as Record<string, unknown> & {
        extra?: Record<string, unknown>;
        extra_removed?: string[];
      };
      const next: Record<string, unknown> = { ...previous, ...source };
      if (source.extra || source.extra_removed) {
        const extra: Record<string, unknown> = { ...(previous.extra || {}), ...(source.extra || {}) };
        for (const removedKey of source.extra_removed || []) delete extra[removedKey];
        next.extra = extra;
      }
      delete next.extra_removed;
      ticks[key] = next as unknown as Tick;
    }
    for (const key of delta.removed || []) delete ticks[key];
    const merged: Snapshot = {
      ...base,
      type: "snapshot",
      server_ts: delta.server_ts || base.server_ts,
      ticks,
      sources: { ...base.sources, ...(delta.sources || {}) },
      crypto_mode: delta.crypto_mode ?? base.crypto_mode,
    };
    pendingSnapshot = merged;
    lastSnapshot = merged;
    if (get().snapshotPaused) return;
    scheduleFlush();
  },

  setTab: (tab) => set({ tab }),
  setCategory: (category) => set({ category }),
  selectKey: (selectedKey) => set({ selectedKey }),
  setTheme: (theme) => {
    writeTheme(theme);
    document.documentElement.dataset.theme = theme;
    set({ theme });
  },
  setUpdown: (updown) => {
    writeUpdown(updown);
    document.documentElement.dataset.updown = updown;
    set({ updown });
  },
  setManualOrder: (order) => {
    writeJson(STORAGE_KEYS.watchOrder, order);
    set({ order, manual: true });
  },
  setSortEveryMs: (ms) => {
    const value = Math.max(1000, Math.min(60_000, Number(ms) || 4000));
    set({ sortEveryMs: value });
  },
  setSortFrozen: (sortFrozen) => set({ sortFrozen }),
  setSnapshotPaused: (snapshotPaused) => {
    set({ snapshotPaused });
    // 解冻：把冻结期间留下的最新一帧补上（一次 rAF 合并，不补放历史帧）。
    if (!snapshotPaused && pendingSnapshot) scheduleFlush();
  },
  refreshMarketSessions: async () => {
    try {
      const payload = await fetchMarketSessions();
      const items = Array.isArray(payload.items) ? payload.items : [];
      set({
        marketSessions: items,
        marketSessionsTs: Number(payload.server_ts) || Date.now(),
      });
    } catch {
      /* 后端不可用时保留上一次结果，不把时段清空成 unknown */
    }
  },
  setSettingsOpen: (settingsOpen) => set({ settingsOpen }),
  setAlertOpen: (alertOpen) => set({ alertOpen }),
  setAlertsOpen: (alertsOpen) => set({ alertsOpen }),
  setHealthOpen: (healthOpen) => set({ healthOpen }),
  setHealthPayload: (healthPayload) => set({ healthPayload }),
  setTradingDockOpen: (tradingDockOpen) => set({ tradingDockOpen }),
  setTradingVenue: (tradingVenue) => set({ tradingVenue }),
  openTradingDock: (symbol, side) => set({
    tradingDockOpen: true, tradingVenue: "oms",
    tradingDockSymbol: symbol ?? null, tradingDockSide: side ?? null,
  }),
  closeTradingDock: () => set({ tradingDockOpen: false, tradingDockSymbol: null, tradingDockSide: null }),
  loadPaper: async () => {
    try {
      const [account, positions, orders] = await Promise.all([
        fetchPaperAccount(),
        fetchPaperPositions(),
        fetchPaperOrders(),
      ]);
      set({ paperAccount: account, paperPositions: positions.positions || [], paperOrders: orders.orders || [] });
    } catch {
      /* keep previous state */
    }
  },
  placePaperOrder: async (side, symbol, qty, type, price) => {
    try {
      const data = await placePaperOrder(side, symbol, qty, type, price);
      if (data.ok) {
        await get().loadPaper();
      }
      return data.order;
    } catch {
      return null;
    }
  },
  cancelPaperOrder: async (id) => {
    try {
      await cancelPaperOrder(id);
      await get().loadPaper();
    } catch {
      /* keep state */
    }
  },
  closePaperPosition: async (symbol, qty) => {
    try {
      const data = await closePaperPosition(symbol, qty);
      if (data.ok) {
        await get().loadPaper();
      }
      return data.order;
    } catch {
      return null;
    }
  },
  setPaperLeverage: async (leverage) => {
    try {
      await setPaperLeverage(leverage);
      await get().loadPaper();
    } catch {
      /* keep state */
    }
  },
  resetPaperAccount: async (balance, leverage) => {
    try {
      await resetPaperAccount(balance, leverage);
      await get().loadPaper();
    } catch {
      /* keep state */
    }
  },

  setTradingMode: (tradingMode) => set({ tradingMode }),
  loadReal: async () => {
    try {
      const [status, account, positions, orders] = await Promise.all([
        fetchRealStatus(),
        fetchRealAccount(),
        fetchRealPositions(),
        fetchRealOrders(),
      ]);
      set({
        realStatus: status,
        realAccount: account.account,
        realPositions: positions.positions || [],
        realOrders: orders.orders || [],
      });
    } catch {
      /* keep state */
    }
  },
  placeRealOrder: async (side, symbol, qty, type, price) => {
    try {
      const data = await placeRealOrder(side, symbol, qty, type, price);
      if (data.ok) {
        await get().loadReal();
      }
      return data.order;
    } catch {
      return null;
    }
  },
  cancelRealOrder: async (symbol, orderId) => {
    try {
      await cancelRealOrder(symbol, orderId);
      await get().loadReal();
    } catch {
      /* keep state */
    }
  },
  closeRealPosition: async (symbol) => {
    try {
      const data = await closeRealPosition(symbol);
      if (data.ok) {
        await get().loadReal();
      }
      return data.order;
    } catch {
      return null;
    }
  },

  setAlertDraft: (alertDraft) => set({ alertDraft }),

  loadAlerts: async () => {
    try {
      let data = await fetchAlerts();
      // 兼容旧版：后端还没有提醒时，把浏览器里的旧提醒迁到后端。
      if (!data.alerts?.length) {
        const legacy = readAlerts();
        if (legacy.length) {
          for (const alert of legacy) await createAlert(alert);
          localStorage.removeItem(STORAGE_KEYS.alerts);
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
    const va = Number(state.turnover[a] ?? -1);
    const vb = Number(state.turnover[b] ?? -1);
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

export function fmtQty(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(Number(n))) return "—";
  return Math.abs(Number(n)).toLocaleString("en-US", { maximumFractionDigits: 6 });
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

export function useTickQuality(key: string): TickQuality | undefined {
  return useApp((s) => s.tickQuality[key]);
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
  extended_session?: "pre" | "post" | "overnight";
  extended_price?: number;
  extended_change_pct?: number;
  extended_regular_price?: number;
};

export function useWatchTick(key: string): WatchTick | undefined {
  return useApp(useShallow((s) => {
    const tick = s.ticks[key];
    const quality = s.tickQuality[key];
    if (!tick) return undefined;
    const dataStatus = quality?.data_status ?? tick.data_status;
    const stale = quality?.stale ?? tick.stale;
    const showAge = dataStatus === "delayed" || stale;
    const extended = tick.extra?.extended;
    return {
      price: tick.price,
      change_pct: tick.change_pct,
      data_status: dataStatus,
      stale,
      source: quality?.source ?? tick.source,
      stale_secs: showAge ? (quality?.stale_secs ?? tick.stale_secs) : undefined,
      age_ms: showAge ? (quality?.age_ms ?? tick.age_ms) : undefined,
      extended_session: extended?.session === "pre" || extended?.session === "post" || extended?.session === "overnight" ? extended.session : undefined,
      extended_price: typeof extended?.price === "number" ? extended.price : undefined,
      extended_change_pct: typeof extended?.change_pct === "number" ? extended.change_pct : undefined,
      extended_regular_price: typeof extended?.regular_price === "number" ? extended.regular_price : undefined,
    };
  }));
}


export function useLiveKline(symbol: string, interval: string): LiveKline | undefined {
  return useApp((s) => s.liveKlines[`${symbol}|${interval}`]);
}
