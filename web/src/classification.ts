import raw from "./classification.generated.json";

export interface SymbolClassification {
  primary_category: string;
  sub_category: string;
  asset_type: string;
  instrument_type: string;
  exchange: string;
  underlying_market: string;
  underlying_id: string;
  issuer_id: string;
  settlement_currency: string;
  listing_status: string;
  theme_tags: string[];
  leverage_factor: number | null;
  is_inverse: boolean;
  is_watchlist: boolean | null;
  description: string;
  related_symbols: string[];
  metadata_status: string;
}

interface ClassificationData {
  generated_at: string;
  primary_order: { name: string; subs: string[] }[];
  concept_order: string[];
  market_order: string[];
  market_labels: Record<string, string>;
  symbols: Record<string, SymbolClassification>;
}

const data = raw as ClassificationData;

export const PRIMARY_ORDER = data.primary_order;
export const CONCEPT_ORDER = data.concept_order;
export const MARKET_ORDER = data.market_order;
export const MARKET_LABELS = data.market_labels;
export const CLASSIFICATION_GENERATED_AT = data.generated_at;

export function baseOfSymbol(symbol: string): string {
  const upper = String(symbol || "").toUpperCase();
  return upper.endsWith("USDT") ? upper.slice(0, -4) : upper;
}

export function classificationFor(symbol: string): SymbolClassification | undefined {
  const base = baseOfSymbol(symbol);
  const direct = data.symbols[base];
  if (direct) return direct;
  // 港股行情用 00700，分类表用 0700/9988 这类四位代码。
  if (/^\d{5}$/.test(base)) return data.symbols[base.slice(1)];
  return undefined;
}

export function primaryOf(symbol: string): string {
  return classificationFor(symbol)?.primary_category || "其他";
}

export function subOf(symbol: string): string {
  return classificationFor(symbol)?.sub_category || "其他";
}

export function tagsOf(symbol: string): string[] {
  return classificationFor(symbol)?.theme_tags || [];
}

export function marketOf(symbol: string): string {
  return classificationFor(symbol)?.underlying_market || "OTHER";
}

export function listingStatusOf(symbol: string): string {
  return classificationFor(symbol)?.listing_status || "listed";
}

export function marketLabel(market: string): string {
  return MARKET_LABELS[market] || market;
}
