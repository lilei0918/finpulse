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
  createdAt: number;
  triggeredAt: number | null;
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
