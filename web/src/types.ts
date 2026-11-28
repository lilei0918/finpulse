export interface MetaItem {
  key: string;
  label: string;
  market: string;
  symbol: string;
  source: string;
  tag?: string;
  suffix?: string;
  hidden?: boolean;
  quality?: string;
}

export interface MetaGroup {
  id: string;
  title: string;
  market: string;
  keys: string[];
}

export interface Meta {
  type: "meta";
  groups: MetaGroup[];
  items: Record<string, MetaItem>;
}

export type DataStatus = "live" | "delayed" | "source_offline" | "no_data" | "closed";

export interface Tick {
  key: string;
  source?: string;
  symbol: string;
  market: string;
  price: number | null;
  change_pct: number | null;
  session: string | null;
  quality: string | null;
  stale: boolean;
  data_status?: DataStatus;
  stale_secs?: number;
  age_ms?: number | null;
  ts_exchange?: number | null;
  ts_recv: number | null;
  extra: Record<string, any>;
}

export interface SourceStatus {
  name: string;
  connected: boolean;
  detail?: string;
}

export interface Snapshot {
  type: "snapshot";
  server_ts: number;
  sources: Record<string, SourceStatus>;
  ticks: Record<string, Tick>;
}

export interface LiveNewsItem {
  provider?: "1ms" | "eqn" | string;
  id: number | string;
  ts: number;
  time: string;
  title: string;
  summary: string;
  sentiment: "up" | "down" | "neutral";
  importance: number | null;
  symbols: string[];
  source: { id?: string; name?: string; type?: string };
  url: string;
  event?: { id?: number | string | null; sources?: number | null; messages?: number | null };
}

export interface NewsItem {
  id: string;
  title: string;
  summary: string;
  url: string;
  source: string;
  published_at: number;
  tier: string;
  in_title?: number;
}

export interface AlertHistoryItem {
  ts: number;
  value: number;
}

export interface Alert {
  id: string;
  key: string;
  symbol: string;
  label: string;
  kind: "price" | "change";
  dir: "above" | "below";
  threshold: number;
  windowMin: number;
  enabled: boolean;
  repeat?: boolean;
  cooldownSec?: number;
  createdAt: number;
  triggeredAt: number | null;
  lastTriggeredAt?: number | null;
  triggerCount?: number;
  history?: AlertHistoryItem[];
}

export interface AlertEvent {
  id: string;
  alertId: string;
  key: string;
  symbol: string;
  label: string;
  kind: "price" | "change";
  dir: "above" | "below";
  threshold: number;
  value: number;
  ts: number;
}

export interface AlertDraft {
  key: string;
  threshold: number;
  dir: "above" | "below";
}

export interface SearchItem {
  source: "binance" | "futu";
  provider: string;
  ticker?: string;
  code?: string;
  symbol: string;
  name: string;
  label: string;
  tag?: string;
  sec_type?: string;
  in_dashboard: boolean;
  in_watchlist: boolean;
  key: string | null;
}

export const SESSION_LABEL: Record<string, string> = {
  pre: "盘前",
  regular: "盘中",
  post: "盘后",
  overnight: "夜盘",
  closed: "休市",
  "24x7": "24h",
};
