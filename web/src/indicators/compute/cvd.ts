/**
 * CVD（累计主动成交量差）。
 *
 * 口径：Delta = 2 × Taker Buy Volume − Total Volume，等价于主动买 − 主动卖。
 * 数据来自 Binance K 线第 9/10 列；OKX 补 0、股票无此字段时必须返回 null，
 * 不能用 0 或涨跌颜色伪造。
 */

export interface CvdInput {
  volume: number;
  quoteVolume?: number | null;
  takerBuyBase?: number | null;
  takerBuyQuote?: number | null;
}

export type CvdBasis = "base" | "quote";

export function deltaOf(candle: CvdInput, basis: CvdBasis = "base"): number | null {
  const taker = basis === "quote" ? candle.takerBuyQuote : candle.takerBuyBase;
  const total = basis === "quote" ? candle.quoteVolume : candle.volume;
  if (taker == null || total == null) return null;
  return 2 * taker - total;
}

export function cvdSeries(candles: CvdInput[], basis: CvdBasis = "base"): (number | null)[] {
  let cumulative = 0;
  return candles.map((candle) => {
    const delta = deltaOf(candle, basis);
    // 数据缺失：该根不参与累计，输出 null（不是 0，也不是沿用旧值）
    if (delta === null) return null;
    cumulative += delta;
    return cumulative;
  });
}
