export type HeatWindow = "5m" | "24h";
export type HeatMarket = "all" | "us" | "cn" | "hk" | "crypto" | "other";
export type HeatProduct = "all" | "stock" | "perp" | "spot";

export interface HeatInput {
  key: string;
  symbol: string;
  label: string;
  category: string;
  market: string;
  product: Exclude<HeatProduct, "all">;
}

export interface HeatRow extends HeatInput {
  change: number | null;
  valid: boolean;
}

export interface HeatCell {
  id: string;
  name: string;
  median: number | null;
  stockMedian: number | null;
  perpMedian: number | null;
  valid: number;
  total: number;
  rows: HeatRow[];
}

export interface HeatTick {
  price?: number | null;
  stale?: boolean;
  change_pct?: number | null;
  extra?: { change_5m?: number | null } | null;
}

export function median(values: number[]): number | null {
  if (values.length === 0) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1
    ? sorted[middle]
    : (sorted[middle - 1] + sorted[middle]) / 2;
}

export function heatChange(tick: HeatTick | undefined, window: HeatWindow): number | null {
  if (!tick || tick.stale || tick.price == null) return null;
  const value = window === "5m" ? tick.extra?.change_5m : tick.change_pct;
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  return value;
}

export function productOfSource(source: string, symbol: string): Exclude<HeatProduct, "all"> {
  const value = String(source || "");
  if (value === "binance_spot" || value === "binance-spot") return "spot";
  if (value.startsWith("binance")) return "perp";
  if (value === "cn_stock" || value === "global_stock" || value === "futu") return "stock";
  if (value.includes("spot")) return "spot";
  return symbol.toUpperCase().endsWith("USDT") ? "perp" : "stock";
}

/**
 * 行业热力图聚合。只使用行情快照，不触发额外请求。
 * 无效报价（缺失/过期/窗口涨跌为空）从覆盖分子中排除，但仍计入分母。
 */
export function buildHeatmap(
  inputs: HeatInput[],
  ticks: Record<string, HeatTick>,
  window: HeatWindow,
  market: HeatMarket,
  product: HeatProduct,
  categories: string[],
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
        const change = heatChange(ticks[item.key], window);
        return { ...item, change, valid: change != null };
      });
    const values = rows.flatMap((row) => row.valid && row.change != null ? [row.change] : []);
    const stockValues = rows.flatMap((row) =>
      row.valid && row.change != null && row.product === "stock" ? [row.change] : []);
    const perpValues = rows.flatMap((row) =>
      row.valid && row.change != null && row.product === "perp" ? [row.change] : []);
    return {
      id: name,
      name,
      median: median(values),
      stockMedian: median(stockValues),
      perpMedian: median(perpValues),
      valid: values.length,
      total: rows.length,
      rows,
    };
  });
}
