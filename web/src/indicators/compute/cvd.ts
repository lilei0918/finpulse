/**
 * CVD（累计主动成交量差）。
 *
 * 口径：Delta = 2 × Taker Buy Volume − Total Volume，等价于主动买 − 主动卖。
 * 数据来自 Binance K 线第 9/10 列；OKX 补 0、股票无此字段时必须返回 null，
 * 不能用 0 或涨跌颜色伪造。
 *
 * 状态设计（纯函数式）：唯一状态是累计值（0 起步），step 返回新累计值且不写实例
 * 字段；未收盘更新只从已确认状态派生。否则每个 tick 的 update(..., true) 会与
 * provisional 更新重复累加，导致图表 CVD 持续漂移。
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
  readonly version = 2;
  private readonly basis: CvdBasis;

  constructor(params: Record<string, unknown> = {}, intervalMs?: number) {
    super(params, intervalMs);
    this.basis = (params.basis as CvdBasis) || "base";
    if (this.basis !== "base" && this.basis !== "quote") {
      throw new Error("basis must be base or quote");
    }
  }

  protected initialState(): number {
    return 0;
  }

  protected step(state: unknown, candle: Candle): [unknown, number | null] {
    const delta = deltaOf(candle, this.basis);
    // 缺失 taker 数据的 K 线返回 null，但累计状态保持不变（不按 0 计入）。
    if (delta === null) return [state, null];
    const cumulative = (state as number) + delta;
    return [cumulative, cumulative];
  }

  applyCorrection(candles: Candle[], _index: number): (number | null)[] {
    // CVD 状态只是累计值：任意修正都整段重放，并同步基类的 confirmed 状态。
    let state: number = this.initialState();
    let prevState: number = state;
    const values: (number | null)[] = [];
    for (const candle of candles) {
      prevState = state;
      const [next, value] = this.step(state, candle);
      state = next as number;
      values.push(value);
    }

    // 访问基类私有字段以完成整段重建（与 Python apply_correction 语义一致）。
    const self = this as unknown as {
      series: (number | null)[];
      times: number[];
      state: unknown;
      statePrev: unknown;
      confirmedTs: number | null;
      confirmedCandle: Candle | null;
      provisionalTs: number | null;
      provisionalValue: number | null;
      revisionCount: number;
    };
    self.series = values.slice();
    self.times = candles.map((candle) => candle.ts);
    self.state = state;
    self.statePrev = prevState;
    self.confirmedTs = candles.length ? candles[candles.length - 1].ts : null;
    self.confirmedCandle = candles.length ? candles[candles.length - 1] : null;
    self.provisionalTs = null;
    self.provisionalValue = null;
    self.revisionCount += 1;
    return values;
  }
}
