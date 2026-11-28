import type { Alert, AlertEvent, NewsItem, SearchItem, Tick } from "./types";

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

export function searchSymbols(q: string) {
  return json<{ q: string; items: SearchItem[]; errors: string[] }>(
    `/api/search?q=${encodeURIComponent(q)}&limit=12`,
  );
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
}

export async function fetchKlines(
  item: { source: string; symbol: string },
  interval: string,
  limit = 500,
  signal?: AbortSignal,
): Promise<KlineResult> {
  const futu = item.source === "futu";
  const iv = futu && interval === "3m" ? "5m" : interval;
  const path = futu ? "/api/futu-klines" : "/api/klines";
  const r = await fetch(
    `${path}?symbol=${encodeURIComponent(item.symbol)}&interval=${encodeURIComponent(iv)}&limit=${limit}&spot=${item.source === "binance_spot"}`,
    { signal },
  );
  const data = await r.json();
  if (!r.ok || !Array.isArray(data)) throw new Error(data?.error || `HTTP ${r.status}`);
  return {
    bars: data as number[][],
    source: r.headers.get("X-Tboard-Kline-Source") || (futu ? "futu" : "binance"),
    cache: r.headers.get("X-Tboard-Kline-Cache"),
  };
}

export function toCandles(rows: number[][]): Tick[] {
  // helper kept for compatibility; chart converts directly
  return [];
}
