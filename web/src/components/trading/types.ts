/** OMS v1 (`/api/trading/v1/*`) 的前端类型定义。字段名与后端序列化保持一致。 */

export interface TradingAccountRef {
  account_id: string;
  exchange: string;
  mode: string;
  read_only: boolean;
  /** 生命周期状态：WAITING_CREDENTIALS / KEYRING_LOCKED / READY / ... */
  status?: string;
  credential_status?: string;
  connection_status?: string;
  sync_status?: string;
  trading_enabled?: boolean;
  capabilities?: Record<string, unknown>;
  last_error_code?: string | null;
  last_error?: string | null;
  last_success_at?: number | null;
  next_retry_at?: number | null;
  attempts?: number;
}

export interface TradingStatus {
  quality: string;
  enabled: boolean;
  emergency_stop?: boolean;
  accounts: TradingAccountRef[];
  risk_limits: Record<string, string | number>;
  reconciliation?: { runs: number; last_error: string } | null;
  /**
   * 交易库身份。`degraded` = 便携数据盘没挂上或库不可写：后端会拦住所有开仓
   * （平仓仍允许），前端必须把这个原因直白地显示出来，而不是只让按钮变灰。
   */
  storage?: {
    db_path?: string;
    data_dir?: string;
    portable_expected?: string | null;
    portable_active?: boolean;
    writable?: boolean;
    degraded?: boolean;
    reason?: string;
  } | null;
  streams?: Record<string, {
    connected?: boolean;
    orders?: number;
    position_updates?: number;
    errors?: number;
    reconnects?: number;
    last_error?: string;
  }>;
  repository?: { ok?: boolean; schema_version?: number; counts?: Record<string, number> };
  credentials?: { backend?: string; available?: boolean };
  recovery?: { started?: boolean; accounts?: Record<string, { running?: boolean }> };
}

export interface Position {
  symbol: string;
  qty: string;
  entry_price: string;
  mark_price: string | null;
  contract_size: string;
  position_side?: string;
  leverage: string;
  margin_mode: string;
  notional: string;
  margin: string;
  roe: string | null;
  unrealized_pnl: string | null;
  liquidation_price: string | null;
}

export interface Account {
  quality?: string;
  account_id?: string;
  exchange?: string;
  mode?: string;
  total_equity: string;
  available_balance: string;
  used_margin: string;
  maintenance_margin: string;
  margin_ratio: string | null;
  unrealized_pnl?: string;
  positions: Position[];
  /** 权益口径明细：写在界面上，用于解释"为什么和交易所 APP 不一样"。 */
  equity_detail?: {
    source?: string;
    totalEq?: string | null;
    adjEq?: string | null;
    availEq?: string | null;
    uTime?: string | number | null;
    usdt?: { eq?: string | null; cashBal?: string | null; availBal?: string | null; eqUsd?: string | null } | null;
  } | null;
  error?: string;
}

export interface OmsOrder {
  local_id: string;
  account_id: string;
  exchange?: string;
  symbol: string;
  side: string;
  type: string;
  status: string;
  qty: string;
  price: string | null;
  filled_qty: string;
  avg_price: string | null;
  leverage?: string;
  margin_mode?: string;
  reduce_only?: boolean;
  strategy_tag?: string;
  reason?: string;
  stop_loss: string | null;
  take_profit: string | null;
  created_at?: number;
  updated_at?: number;
}

export interface FillRow {
  exchange_fill_id: string;
  qty: string;
  price: string;
  fee: string;
  fee_currency: string;
  contract_size: string;
  notional: string;
  ts: number;
  symbol: string;
  side: string;
  order_type: string;
}

export interface ConditionalOrder {
  id: string;
  account_id?: string;
  symbol: string;
  side: string;
  qty: string;
  trigger_price: string;
  trigger_direction: string;
  order_type: string;
  status: string;
  linked_local_id: string | null;
  error: string;
  kind: string;
  native: number;
  limit_price?: string | null;
  reduce_only?: number | boolean;
  created_at?: number;
  triggered_at?: number | null;
}

export interface ExchangeCapability {
  exchange: string;
  mode: string;
  native_trigger?: boolean;
  native_trailing?: boolean;
  read_only?: boolean;
  supported?: boolean;
  reduce_only?: boolean;
  margin_modes?: string[];
}

export interface Depth {
  quality: string;
  contract_size?: string;
  bids: Array<[string, string]>;
  asks: Array<[string, string]>;
  trades: Array<{ price: string; amount: string; side: string; ts: number | null }>;
  ts?: number | null;
  error?: string;
}

export interface Portfolio {
  quality: string;
  accounts: Array<{ account_id: string; quality: string; total_equity: string }>;
  totals: { total_equity: string; available_balance: string; positions: number };
  error?: string;
}

export interface PreviewDecision {
  allowed: boolean;
  rule: string;
  detail: string;
  notional: string;
  margin_required: string;
  /** 非阻断提示：模拟盘触碰亏损上限等只提示不拦单。 */
  warnings?: string[];
}

export interface Preview {
  decision: PreviewDecision;
  /** 服务端按实时可用额算出的"最多能开几 张"，百分比按钮以此为准。 */
  max_qty?: number | null;
  quote_price: string | null;
  estimated_taker_fee: string;
  estimated_stop_loss: string | null;
  available_balance: string;
  used_margin: string;
  maintenance_margin: string;
  margin_ratio: string | null;
  liquidation_price: string | null;
  liquidation_method: string;
  maintenance_margin_rate: string | null;
  realized_pnl_today: string;
  max_daily_loss: string;
}

/** 提交/预览共用的下单参数。 */
export interface OrderPayload {
  account_id: string;
  symbol: string;
  side: "buy" | "sell";
  type: "limit" | "market";
  qty: string;
  price?: number;
  leverage: string;
  margin_mode: "cross" | "isolated";
  reduce_only: boolean;
  stop_loss?: number;
  take_profit?: number;
  client_order_id?: string;
  /** 限价单生效方式：GTC 挂单等待 / IOC 立即成交（未成交部分由交易所撤销）。 */
  time_in_force?: "GTC" | "IOC";
}

export type ToastKind = "success" | "error" | "warn" | "info" | "pending";

export interface Toast {
  id: number;
  kind: ToastKind;
  text: string;
  detail?: string;
  /** 状态未知时提供对账入口。 */
  action?: { label: string; run: () => void };
}
