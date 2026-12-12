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
  last_msg_ts?: number | null;
  error_count?: number;
  reconnects?: number;
  latency_ms?: number | null;
  msg_count?: number;
  bytes_received?: number;
}

export interface CryptoMode {
  /** 用户意图：auto = 币安优先并自动回退，binance/okx = 手动固定 */
  mode: "auto" | "binance" | "okx";
  /** 当前实际供数的源 */
  active: "binance" | "okx";
  reason: string;
  since: number;
}

export interface FailoverHistoryItem {
  ts: number;
  previous: string;
  current: string;
  reason: string;
}

export interface KlineCacheStats {
  entries: number;
  bars: number;
  hits: number;
  misses: number;
  hit_rate: number;
}

export interface HealthPayload {
  status: "ok" | "degraded";
  /** 后端聚合的问题清单：源不新鲜、补数反复失败、交易库降级、对账异常… */
  problems?: string[];
  server_ts: number;
  uptime_ms: number;
  sources: Record<string, SourceStatus>;
  tick_count: number;
  crypto_mode: CryptoMode;
  failover_history: FailoverHistoryItem[];
  kline_cache: KlineCacheStats;
  websocket_clients: number;
  market_data?: {
    engine: "v1" | "v2" | "shadow";
    quotes: string;
    realtime: string;
    scheduler?: {
      enabled: boolean;
      families: Record<string, { family: string; running: boolean; last_ok: boolean;
        last_error: string; runs: number; points: number }>;
    } | null;
    realtime_status?: {
      enabled: boolean; events: number; errors: number;
      authoritative: boolean;
      quote_compare?: { compared: number; mismatched: number; avg_bps: number | null } | null;
    } | null;
    history_guard?: { running: boolean; runs: number; gaps_found: number;
      queued: number; last_error: string; last_series: number } | null;
  };
}

export interface KlineIntegrityItem {
  symbol: string;
  interval: string;
  count: number;
  completeness: number;
  missing_count: number;
  complete: boolean;
  has_gap: boolean;
  quality: "ok" | "partial";
  source: string;
  ws_connected: boolean;
  quotes_ws_connected?: boolean;
  ws_reconnects: number;
  reconnect_backfills: number;
  coverage_start: number | null;
  coverage_end: number | null;
  detail: string;
}

export interface KlineHealthPayload {
  quality: "ok" | "partial";
  source: string;
  coverage_start: number | null;
  server_ts: number;
  items: KlineIntegrityItem[];
  rest: {
    banned: boolean;
    ban_until: number | null;
    weight_used: number;
    weight_limit: number;
    retry_after_ms: number | null;
    last_status: number;
  };
  repair: {
    pending: number;
    running: number;
    done: number;
    completed?: number;
    failed?: number;
    skipped_banned?: number;
  };
  pending_tasks: Array<{
    symbol: string;
    interval: string;
    start_ts: number;
    end_ts: number;
    reason: string;
    status: string;
    attempts: number;
  }>;
}

export interface Snapshot {
  type: "snapshot";
  server_ts: number;
  sources: Record<string, SourceStatus>;
  crypto_mode?: CryptoMode;
  ticks: Record<string, Tick>;
}

/** 增量快照：只带变化/删除的 tick 与变化的数据源。 */
export interface SnapshotDelta {
  type: "snapshot_delta";
  server_ts: number;
  sources: Record<string, SourceStatus>;
  crypto_mode?: CryptoMode;
  ticks: Record<string, Tick>;
  removed: string[];
  tick_count?: number;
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
  /** 有效期（毫秒时间戳）；null/缺省 = 永不。过期后后端自动停用。 */
  expiresAt?: number | null;
  /** 后端在到期时写入的时间戳，用于列表显示「已过期」。 */
  expiredAt?: number | null;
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

export interface PaperOrder {
  id: string;
  symbol: string;
  side: "buy" | "sell";
  order_type: "market" | "limit";
  qty: number;
  price: number | null;
  status: "pending" | "filled" | "cancelled" | "rejected";
  created_at: number;
  filled_at: number | null;
  filled_price: number | null;
  reason: string;
}

export interface PaperPosition {
  symbol: string;
  qty: number;
  side: "" | "buy" | "sell";
  avg_price: number;
  mark_price: number | null;
  market_value: number | null;
  unrealized_pnl: number | null;
  realized_pnl: number;
  margin: number;
  leverage: number;
}

export interface PaperAccount {
  balance: number;
  available: number;
  equity: number;
  locked_margin: number;
  market_value: number;
  unrealized_pnl: number;
  realized_pnl: number;
  total_pnl: number;
  initial_balance: number;
  leverage: number;
}

export interface RealStatus {
  ready: boolean;
  mode: "testnet" | "real" | "real-readonly";
  testnet: boolean;
  real_trading: boolean;
  base_url: string;
}

export interface RealAccount {
  mode: RealStatus["mode"];
  balance: number;
  equity: number;
  unrealized_pnl: number;
  realized_pnl: number;
  total_maint_margin: number;
  total_margin_balance: number;
  can_trade: boolean;
}

export interface RealOrder {
  id: string;
  symbol: string;
  side: "buy" | "sell";
  order_type: "market" | "limit" | string;
  qty: number;
  filled_qty: number;
  price: number | null;
  avg_price: number | null;
  status: string;
  created_at: number;
  reduce_only: boolean;
}

export interface RealPosition {
  symbol: string;
  qty: number;
  side: "buy" | "sell";
  avg_price: number;
  mark_price: number;
  liquidation_price: number | null;
  leverage: number;
  unrealized_pnl: number;
  notional: number;
}

export interface SearchItem {
  source: "binance" | "futu" | "stock";
  provider: string;
  market?: string;
  exchange?: string;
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
  unknown: "未知",
};

/**
 * 交易时段枚举。
 *
 * 与后端 `app/models.py` 的 `SESSION_*` 常量、`app/market_sessions.py` 的返回值
 * **逐字一致**——两处各写一份映射表迟早漂移，因此前端不再做值转换。
 */
export type SessionCode = "24x7" | "pre" | "regular" | "post" | "overnight" | "closed" | "unknown";

/** `GET /api/market-sessions` 的单行：一个市场的时段判定结果。 */
export interface MarketSessionRow {
  market: "crypto" | "us" | "cn" | "hk";
  label: string;
  session: SessionCode;
  /** 下一个时段边界的绝对 epoch ms；null = 无边界（24x7）或无法判定。 */
  next_change_ts: number | null;
  /** IANA 时区名，前端格式化时间用。 */
  timezone: string;
  /** 判定依据来源：binance / rules:us_equity / rules:a_share / rules:hk_equity。 */
  source: string;
  /** derived = 规则推算（不含节假日日历）；unknown = 无法判定。 */
  quality: "derived" | "unknown";
  /** 该行判定所依据规则的覆盖起点；24x7 市场没有规则表，为 null。 */
  coverage_start: number | null;
  detail: string | null;
}

/** `GET /api/market-sessions` 的响应体。 */
export interface MarketSessionsPayload {
  /** 服务端毫秒时间戳，前端用它校正时钟偏移。 */
  server_ts: number;
  coverage_start: number;
  items: MarketSessionRow[];
}

export type JudgeDirection = "long" | "short" | "neutral" | "info";

export interface JudgeSignal {
  id: string;
  label: string;
  direction: JudgeDirection;
  value: number | string | null;
  detail: string;
}

export interface JudgeFrame {
  interval: string;
  label: string;
  role: string;
  price?: number;
  quality?: string;
  signals: JudgeSignal[];
  long: number;
  short: number;
  neutral: number;
  bias: "long" | "short" | "neutral" | "mixed";
  error?: string | null;
}

export interface JudgeDerivatives {
  available: boolean;
  signals: JudgeSignal[];
}

export interface IndicatorJudge {
  symbol: string;
  generated_at: number;
  price: number | null;
  timeframes: JudgeFrame[];
  total: { long: number; short: number; neutral: number };
  bias: "long" | "short" | "neutral" | "mixed";
  derivatives: JudgeDerivatives;
  disclaimer: string;
  /** 数据质量：任一周期 K 线不完整即为 partial，判读结果不可当作可信结论。 */
  quality?: "ok" | "partial";
  errors?: { interval: string; detail: string }[];
}
