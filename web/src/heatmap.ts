export type HeatWindow = "5m" | "24h";
export type HeatMarket = "all" | "crypto" | "us" | "cn" | "hk" | "other";
export type HeatProduct = "all" | "stock" | "perp" | "spot";
export type HeatProductBasis = Exclude<HeatProduct, "all">;

export interface HeatInput {
  key: string;
  symbol: string;
  label: string;
  category: string;
  market: Exclude<HeatMarket, "all">;
  product: HeatProductBasis;
}

export interface HeatRow extends HeatInput {
  change: number | null;
  valid: boolean;
  /** 连接断开/等待新快照时保留的缓存值。 */
  cached: boolean;
  /** 股票 24h 使用上一交易日收盘口径时为 true。 */
  closed: boolean;
}

export interface HeatBasis {
  median: number | null;
  valid: number;
  total: number;
  closed: number;
}

export interface HeatCell {
  id: string;
  name: string;
  stock: HeatBasis;
  perp: HeatBasis;
  spot: HeatBasis;
  rows: HeatRow[];
}

export interface HeatTick {
  price?: number | null;
  stale?: boolean;
  data_status?: "live" | "delayed" | "source_offline" | "no_data" | "closed";
  session?: string | null;
  change_pct?: number | null;
  extra?: { change_5m?: number | null; change_5m_valid?: boolean } | null;
}

export interface HeatChange {
  value: number | null;
  closed: boolean;
}

export function median(values: number[]): number | null {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1
    ? sorted[middle]
    : (sorted[middle - 1] + sorted[middle]) / 2;
}

/**
 * 读取一个样本在指定口径下的涨跌。
 *
 * - 5m：只接受 data_status=live 的同窗样本；休市/断线/延迟都排除。
 * - 24h：股票可用 data_status=closed 的上一交易日收盘涨跌（closed=true），
 *   但 perp/spot 必须 live；source_offline/no_data 一律排除。
 */
export function heatChange(tick: HeatTick | undefined, window: HeatWindow, product: HeatProductBasis): HeatChange {
  if (!tick || tick.stale || tick.price == null) return { value: null, closed: false };
  const status = tick.data_status;
  const sessionClosed = tick.session === "closed";
  const closed = status === "closed" || (!status && sessionClosed);
  if (status === "source_offline" || status === "no_data") return { value: null, closed: false };
  if (window === "5m") {
    // 无 data_status 的旧格式若 session=closed，也不能把缓存 change_5m 当实时。
    if (closed || sessionClosed || (status && status !== "live")) return { value: null, closed: false };
    const value = tick.extra?.change_5m;
    const valid = tick.extra?.change_5m_valid === true;
    return {
      value: valid && typeof value === "number" && Number.isFinite(value) ? value : null,
      closed: false,
    };
  }
  if (closed && product !== "stock") return { value: null, closed: false };
  if (status && status !== "live" && status !== "closed") return { value: null, closed: false };
  const value = tick.change_pct;
  return {
    value: typeof value === "number" && Number.isFinite(value) ? value : null,
    closed,
  };
}

export function productOfSource(source: string, symbol: string): HeatProductBasis {
  const value = String(source || "");
  if (value === "binance_spot" || value === "binance-spot") return "spot";
  if (value.startsWith("binance")) return "perp";
  if (value === "cn_stock" || value === "global_stock" || value === "futu") return "stock";
  if (value.includes("spot")) return "spot";
  return symbol.toUpperCase().endsWith("USDT") ? "perp" : "stock";
}

function basis(rows: HeatRow[], product: HeatProductBasis): HeatBasis {
  const own = rows.filter((row) => row.product === product);
  const validRows = own.filter((row) => row.valid && row.change != null);
  return {
    median: median(validRows.flatMap((row) => row.change == null ? [] : [row.change])),
    valid: validRows.length,
    total: own.length,
    closed: validRows.filter((row) => row.closed).length,
  };
}

/**
 * 行业热力图聚合。只使用行情快照，不触发额外请求。
 * 每个产品类型分别计算中位数/颜色/覆盖分母，不把正股日和永续 24h 混算。
 */
export function buildHeatmap(
  inputs: HeatInput[],
  ticks: Record<string, HeatTick>,
  window: HeatWindow,
  market: HeatMarket,
  product: HeatProduct,
  categories: string[],
  live = true,
): HeatCell[] {
  const labels = [...categories];
  for (const item of inputs) {
    if (!labels.includes(item.category)) labels.push(item.category);
  }
  const filtered = inputs.filter((item) =>
    (market === "all" || item.market === market)
    && (product === "all" || item.product === product));
  return labels.map((name) => {
    const rows = filtered
      .filter((item) => item.category === name)
      .map((item) => {
        const change = heatChange(ticks[item.key], window, item.product);
        return {
          ...item,
          change: change.value,
          valid: live && change.value != null,
          cached: !live && change.value != null,
          closed: change.closed,
        };
      });
    return {
      id: name,
      name,
      stock: basis(rows, "stock"),
      perp: basis(rows, "perp"),
      spot: basis(rows, "spot"),
      rows,
    };
  });
}
