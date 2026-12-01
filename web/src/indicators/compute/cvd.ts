/**
 * CVD（累计主动成交量差）。
 *
 * 口径：Delta = 2 × Taker Buy Volume − Total Volume，等价于主动买 − 主动卖。
 * 数据来自 Binance K 线第 9/10 列；OKX 补 0、股票无此字段时必须返回 null，
 * 不能用 0 或涨跌颜色伪造。
 */

import { Indicator } from "../base";
import type { Candle } from "../types";

export type CvdBasis = "base" | "quote";

export function deltaOf(candle: Candle, basis: CvdBasis = "base"): number | null {
  const taker = basis === "quote" ? candle.takerBuyQuote : candle.takerBuyBase;
  const total = basis === "quote" ? candle.quoteVolume : candle.volume;
  if (taker == null || total == null) return null;
  return 2 * taker - total;
}

export function cvdSeries(candles: Candle[], basis: CvdBasis = "base"): (number | null)[] {
  let cumulative = 0;
  return candles.map((candle) => {
    const delta = deltaOf(candle, basis);
    if (delta === null) return null;
    cumulative += delta;
    return cumulative;
  });
}

export class CVD extends Indicator {
  readonly name = "cvd";
  readonly version = 1;
  private basis: CvdBasis;
  private cumulative = 0;

  constructor(params: Record<string, unknown> = {}, intervalMs?: number) {
    super(params, intervalMs);
    this.basis = (params.basis as CvdBasis) || "base";
    if (this.basis !== "base" && this.basis !== "quote") {
      throw new Error("basis must be base or quote");
    }
  }

  protected initialState(): unknown {
    return null;
  }

  protected step(_state: unknown, candle: Candle): [unknown, number | null] {
    const delta = deltaOf(candle, this.basis);
    if (delta === null) return [null, null];
    this.cumulative += delta;
    return [null, this.cumulative];
  }

  reset(): void {
    super.reset();
    this.cumulative = 0;
  }

  applyCorrection(candles: Candle[]): (number | null)[] {
    const values = cvdSeries(candles, this.basis);
    // @ts-expect-error 访问私有字段以重建状态
    this.series = values.slice();
    // @ts-expect-error
    this.times = candles.map((c) => c.ts);
    this.cumulative = values.reduceRight((acc, v) => (v != null ? v : acc), 0) ?? 0;
    // @ts-expect-error
    this.confirmedTs = this.times.length ? this.times[this.times.length - 1] : null;
    // @ts-expect-error
    this.confirmedCandle = this.times.length ? candles[candles.length - 1] : null;
    // @ts-expect-error
    this.provisionalTs = null;
    // @ts-expect-error
    this.provisionalValue = null;
    // @ts-expect-error
    this.revisionCount += 1;
    return values;
  }
}
