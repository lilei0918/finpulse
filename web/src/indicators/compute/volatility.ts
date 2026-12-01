/** 波动率类指标：ATR / ATR%。 */

import { Indicator } from "../base";
import type { Candle } from "../types";

export function trueRange(candle: Candle, prevClose: number | null): number {
  const highLow = candle.high - candle.low;
  if (prevClose === null) return highLow;
  return Math.max(highLow, Math.abs(candle.high - prevClose), Math.abs(candle.low - prevClose));
}

export type AtrState = [number, number | null, number, number, number, boolean];

/** 纯函数：ATR 状态机的一步。供 ATR 与 ATR% 共用，避免复制公式。 */
export function atrStep(period: number, state: AtrState, candle: Candle): [AtrState, number | null] {
  const [n0, prevClose, atr0, trSum0, count0, seeded0] = state;
  const n = n0 + 1;
  const tr = trueRange(candle, prevClose);

  if (!seeded0) {
    const trSum = trSum0 + tr;
    const count = count0 + 1;
    if (count >= period) {
      const atr = trSum / period;
      return [[n, candle.close, atr, trSum, count, true], atr];
    }
    return [[n, candle.close, atr0, trSum, count, false], null];
  }

  const atr = (atr0 * (period - 1) + tr) / period;
  return [[n, candle.close, atr, trSum0, count0, true], atr];
}

export function atrInitialState(): AtrState {
  return [0, null, 0, 0, 0, false];
}

export class ATR extends Indicator {
  readonly name = "atr";
  readonly version = 1;
  readonly period: number;

  constructor(period = 14, intervalMs?: number) {
    super({ period }, intervalMs);
    if (!Number.isInteger(period) || period < 1) throw new Error("ATR period 必须 >= 1");
    this.period = period;
  }

  get minBars(): number {
    return this.period;
  }

  protected initialState(): AtrState {
    return atrInitialState();
  }

  protected step(state: unknown, candle: Candle): [AtrState, number | null] {
    return atrStep(this.period, state as AtrState, candle);
  }
}

export class ATRPercent extends Indicator {
  readonly name = "atr_pct";
  readonly version = 1;
  readonly period: number;

  constructor(period = 14, intervalMs?: number) {
    super({ period }, intervalMs);
    if (!Number.isInteger(period) || period < 1) throw new Error("ATR period 必须 >= 1");
    this.period = period;
  }

  get minBars(): number {
    return this.period;
  }

  protected initialState(): AtrState {
    return atrInitialState();
  }

  protected step(state: unknown, candle: Candle): [AtrState, number | null] {
    const [nextState, atrValue] = atrStep(this.period, state as AtrState, candle);
    if (atrValue === null || candle.close === 0) return [nextState, null];
    return [nextState, (atrValue / candle.close) * 100];
  }
}
