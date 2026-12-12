import type { Alert, AlertEvent, HealthPayload, KlineHealthPayload, NewsItem, PaperAccount, PaperOrder, PaperPosition, RealAccount, RealOrder, RealPosition, RealStatus, SearchItem, Tick } from "./types";

async function json<T>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, init);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error((data as any).error || `HTTP ${r.status}`);
  return data as T;
}

export function fetchWatchlist() {
  return json<{ keys: string[]; entries: any }>("/api/watchlist", { cache: "no-store" });
}

export function fetchAlerts() {
  return json<{ alerts: Alert[]; events: AlertEvent[] }>("/api/alerts?limit=200");
}

export function createAlert(alert: Partial<Alert>) {
  return json<{ ok: boolean; alert: Alert }>("/api/alerts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(alert),
  });
}

export function patchAlert(id: string, patch: Partial<Alert>) {
  return json<{ ok: boolean; alert: Alert }>(`/api/alerts/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
}

export function deleteAlert(id: string) {
  return json<{ ok: boolean }>(`/api/alerts/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export function bulkAlerts(action: "enable" | "disable" | "delete", ids?: string[]) {
  return json<{ ok: boolean; count: number; alerts: Alert[]; events: AlertEvent[] }>("/api/alerts/bulk", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action, ids }),
  });
}

export function addWatchlist(payload: Record<string, unknown>) {
  return json<{ ok: boolean; key: string }>("/api/watchlist", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function addWatchRef(key: string) {
  return json<{ ok: boolean; key: string }>("/api/watchlist/ref", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key }),
  });
}

export function removeWatchlist(key: string) {
  return json<{ ok: boolean }>(`/api/watchlist?key=${encodeURIComponent(key)}`, {
    method: "DELETE",
  });
}

export function saveWatchOrder(order: string[]) {
  return json<{ ok: boolean }>("/api/watchlist/order", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ order }),
  });
}

export function searchSymbols(q: string, signal?: AbortSignal) {
  // notes：某个源降级（如币安 451 地区限制）时的说明，与 errors（全挂）区分
  return json<{ q: string; items: SearchItem[]; errors: string[]; notes?: string[] }>(
    `/api/search?q=${encodeURIComponent(q)}&limit=12`, { signal },
  );
}

export function fetchHealth() {
  return json<HealthPayload>("/api/health", { cache: "no-store" });
}

/**
 * 各市场交易时段（后端纯规则推算，无网络无 IO）。
 *
 * 30 秒轮询一次即可：时段边界最小粒度是分钟，且 `server_ts` 用于前端校正时钟偏移。
 */
export function fetchMarketSessions() {
  return json<import("./types").MarketSessionsPayload>("/api/market-sessions", { cache: "no-store" });
}

export interface IndexFuture {
  id: string;
  label: string;
  name?: string;
  price: number;
  prev_close: number;
  change_pct: number;
  quote_date?: string;
  quote_time?: string;
}

/** 道指/纳指/标普500 外盘期货涨跌幅（后端新浪 hf_ 源，5 秒缓存）。 */
export function fetchIndexFutures(signal?: AbortSignal) {
  return json<{ items: IndexFuture[] }>("/api/index-futures", { cache: "no-store", signal });
}

export function fetchNews(symbol: string, days = 200, limit = 80, offset = 0) {
  return json<{
    symbol: string;
    total: number;
    active_days: number;
    span_days: number;
    items: NewsItem[];
  }>(
    `/api/news?symbol=${encodeURIComponent(symbol)}&days=${days}&limit=${limit}&offset=${offset}`,
  );
}

export interface KlineResult {
  bars: number[][];
  source: string;
  cache: string | null;
  /** 客户端缓存命中时的快照时间；用于判断 WS 是否比历史快照更新。 */
  cachedAt?: number;
}

export async function fetchKlines(
  item: { source: string; symbol: string },
  interval: string,
  limit = 500,
  signal?: AbortSignal,
): Promise<KlineResult> {
  // futu 数据源已在后端配置层移除；保留类型兼容，但不再请求不存在的路由。
  const iv = interval === "3m" && item.source === "futu" ? "5m" : interval;
  // 请求必须有超时：后端卡死时不能靠 5 秒轮询无限堆积。
  const timeout = AbortSignal.timeout(15_000);
  const merged = signal ? AbortSignal.any([signal, timeout]) : timeout;
  const r = await fetch(
    `/api/klines?symbol=${encodeURIComponent(item.symbol)}&interval=${encodeURIComponent(iv)}&limit=${limit}&spot=${item.source === "binance_spot"}`,
    { signal: merged, cache: "no-store" },
  );
  const data = await r.json();
  if (!r.ok || !Array.isArray(data)) throw new Error(data?.error || `HTTP ${r.status}`);
  return {
    bars: data as number[][],
    source: r.headers.get("X-Tboard-Kline-Source") || "binance",
    cache: r.headers.get("X-Tboard-Kline-Cache"),
  };
}

export function toCandles(rows: number[][]): Tick[] {
  // helper kept for compatibility; chart converts directly
  return [];
}

export function fetchKlineHealth(symbol?: string, interval?: string, market = "futures") {
  const params = new URLSearchParams();
  if (symbol) params.set("symbol", symbol);
  if (interval) params.set("interval", interval);
  params.set("market", market);
  return json<KlineHealthPayload>(`/api/kline-health?${params.toString()}`, { cache: "no-store" });
}

export function fetchPaperAccount() {
  return json<PaperAccount>("/api/paper/account", { cache: "no-store" });
}

export function fetchPaperPositions() {
  return json<{ positions: PaperPosition[] }>("/api/paper/positions", { cache: "no-store" });
}

export function fetchPaperOrders(limit = 100) {
  return json<{ orders: PaperOrder[] }>(`/api/paper/orders?limit=${limit}`, { cache: "no-store" });
}

export function placePaperOrder(side: "buy" | "sell", symbol: string, qty: number, type: "market" | "limit" = "market", price?: number) {
  return json<{ ok: boolean; order: PaperOrder }>("/api/paper/order", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ side, symbol, qty, type, price }),
  });
}

export function cancelPaperOrder(id: string) {
  return json<{ ok: boolean; order: PaperOrder }>(`/api/paper/cancel/${encodeURIComponent(id)}`, {
    method: "POST",
  });
}

export function closePaperPosition(symbol: string, qty?: number) {
  return json<{ ok: boolean; order: PaperOrder }>(`/api/paper/close/${encodeURIComponent(symbol)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(qty != null ? { qty } : {}),
  });
}

export function setPaperLeverage(leverage: number) {
  return json<{ ok: boolean; account: PaperAccount }>("/api/paper/leverage", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ leverage }),
  });
}

export function resetPaperAccount(balance?: number, leverage?: number) {
  const payload: Record<string, number> = {};
  if (balance != null) payload.balance = balance;
  if (leverage != null) payload.leverage = leverage;
  return json<{ ok: boolean; account: PaperAccount }>("/api/paper/reset", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

// ---------------------------------------------------------------------------
// 真实币安 USD-M 合约交易
// ---------------------------------------------------------------------------

export function fetchRealStatus() {
  return json<RealStatus>("/api/real/status", { cache: "no-store" });
}

export function fetchRealAccount() {
  return json<{ account: RealAccount }>("/api/real/account", { cache: "no-store" });
}

export function fetchRealPositions() {
  return json<{ positions: RealPosition[] }>("/api/real/positions", { cache: "no-store" });
}

export function fetchRealOrders(symbol?: string) {
  const q = symbol ? `?symbol=${encodeURIComponent(symbol)}` : "";
  return json<{ orders: RealOrder[] }>(`/api/real/orders${q}`, { cache: "no-store" });
}

export function placeRealOrder(side: "buy" | "sell", symbol: string, qty: number, type: "market" | "limit" = "market", price?: number) {
  return json<{ ok: boolean; order: RealOrder }>("/api/real/order", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ side, symbol, qty, type, price }),
  });
}

export function cancelRealOrder(symbol: string, orderId: string) {
  return json<{ ok: boolean; order: RealOrder }>("/api/real/cancel", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol, order_id: orderId }),
  });
}

export function closeRealPosition(symbol: string) {
  return json<{ ok: boolean; order: RealOrder }>(`/api/real/close/${encodeURIComponent(symbol)}`, {
    method: "POST",
  });
}

export function fetchIndicatorJudge(symbol: string, limit = 400) {
  return json<import("./types").IndicatorJudge>(
    `/api/indicators/judge?symbol=${encodeURIComponent(symbol)}&limit=${limit}`,
    { cache: "no-store" },
  );
}

export function fetchUiGroups() {
  return json<{ config: unknown | null }>("/api/ui/groups", { cache: "no-store" });
}

export function saveUiGroups(config: unknown) {
  return json<{ ok: boolean; config: unknown }>("/api/ui/groups", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ config }),
  });
}

export interface ExtendedQuoteResult {
  available: boolean;
  session?: "pre" | "post";
  price?: number;
  change_pct?: number;
  regular_price?: number;
  ts?: number;
  reason?: string;
}

export async function fetchExtended(symbol: string): Promise<ExtendedQuoteResult> {
  try {
    const r = await fetch(`/api/extended?symbol=${encodeURIComponent(symbol)}`, { cache: "no-store" });
    if (!r.ok) return { available: false };
    return await r.json();
  } catch {
    return { available: false };
  }
}

export interface StockProfile {
  available: boolean;
  source?: string;
  name?: string;
  brief?: string;
  industry?: string;
  concepts?: string[];
  listing_date?: string;
  employees?: number | string;
  website?: string;
  region?: string;
  reason?: string;
}

export async function fetchStockProfile(symbol: string, market: string): Promise<StockProfile> {
  try {
    const r = await fetch(`/api/stock-profile?symbol=${encodeURIComponent(symbol)}&market=${encodeURIComponent(market)}`, { cache: "no-store" });
    if (!r.ok) return { available: false };
    return await r.json();
  } catch {
    return { available: false };
  }
}

export interface CalendarEvent {
  id: string;
  title: string;
  start: number;
  end: number;
  start_date?: string | null;
  end_date?: string | null;
  all_day: boolean;
  location?: string;
  description?: string;
  recurring?: boolean;
}

export interface CalendarConfig {
  configured: boolean;
}

export async function fetchCalendarConfig(): Promise<CalendarConfig> {
  try {
    const r = await fetch("/api/calendar/config", { cache: "no-store" });
    if (!r.ok) return { configured: false };
    return await r.json();
  } catch {
    return { configured: false };
  }
}

export async function saveCalendarConfig(icalUrl: string): Promise<CalendarConfig & { ok?: boolean; error?: string }> {
  try {
    const r = await fetch("/api/calendar/config", {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ical_url: icalUrl }),
    });
    const data = await r.json();
    if (!r.ok) return { configured: false, ok: false, error: data?.error || "保存失败" };
    return { ...data, ok: true };
  } catch {
    return { configured: false, ok: false, error: "网络错误" };
  }
}

export async function fetchCalendarEvents(): Promise<{ available: boolean; events?: CalendarEvent[]; reason?: string; cached?: boolean }> {
  try {
    const r = await fetch("/api/calendar/events?days=45", { cache: "no-store" });
    const data = await r.json();
    if (!r.ok) return { available: false, events: [], reason: data?.reason || `HTTP ${r.status}` };
    return data;
  } catch {
    return { available: false, events: [], reason: "日历读取失败" };
  }
}

export interface HistoryNewsItem {
  id: string;
  title: string;
  summary: string;
  url: string;
  source: string;
  source_url?: string;
  lang: string;
  region: string;
  published_at: number;
  fetched_at: number;
  relevance: string;
}

export interface HistoryNewsResult {
  symbol: string;
  days: number;
  total: number;
  en_count: number;
  zh_count: number;
  offset: number;
  limit: number;
  last_published_at: number | null;
  last_sync_at: number;
  coverage_start: number | null;
  last_error?: string;
  refreshing?: boolean;
  status?: string;
  items: HistoryNewsItem[];
}

export async function fetchHistoryNews(
  symbol: string,
  params: { days: number; limit: number; offset: number; lang: string; q: string; direct: boolean; hideSimilar: boolean; name?: string; market?: string },
): Promise<HistoryNewsResult> {
  const query = new URLSearchParams({
    symbol, days: String(params.days), limit: String(params.limit),
    offset: String(params.offset), lang: params.lang,
    direct: String(params.direct), hide_similar: String(params.hideSimilar),
  });
  if (params.q.trim()) query.set("q", params.q.trim());
  if (params.name) query.set("name", params.name);
  if (params.market) query.set("market", params.market);
  const r = await fetch(`/api/news/history?${query}`, { cache: "no-store" });
  const data = await r.json();
  if (!r.ok) throw new Error(data?.error || `HTTP ${r.status}`);
  return data;
}

export async function refreshHistoryNews(symbol: string, name = "", market = ""): Promise<void> {
  const r = await fetch("/api/news/history/refresh", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ symbol, name, market }),
  });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
}

export type KlineHealthRow = {
  symbol: string; interval: string; bars: number; coverage: number;
  missing_bars: number; coverage_start: number; coverage_end: number;
  tail_delay_ms: number; stale: boolean; gapped: boolean;
  source: string; session_based: boolean;
};

export function fetchKlineHealthSummary(params: { intervals?: string; days?: number }) {
  const q = new URLSearchParams();
  if (params.intervals) q.set("intervals", params.intervals);
  if (params.days) q.set("days", String(params.days));
  return json<{ summary: { series: number; ok: number; gapped: number; stale: number; missing_bars: number };
    rows: KlineHealthRow[] }>(`/api/kline-health/summary?${q.toString()}`, { cache: "no-store" });
}

export function repairKlineSeries(body: { symbol: string; interval: string; days?: number }) {
  return json<{ queued: number; gaps?: number; detail?: string }>("/api/kline-repair", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export type KlineConsistency = {
  symbol: string; interval: string; base: string;
  buckets: number; checked: number; consistent: number;
  consistency: number | null; missing_in_agg: number; base_incomplete: number;
  mismatch: number; worst_price_dev: number; worst_volume_dev: number;
  source_incomplete: boolean;
};

export function checkKlineConsistency(symbol: string, interval: string, days = 2) {
  const q = new URLSearchParams({ symbol, interval, days: String(days) });
  return json<KlineConsistency>(`/api/kline-consistency?${q.toString()}`, { cache: "no-store" });
}
