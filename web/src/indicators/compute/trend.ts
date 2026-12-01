/** 趋势类指标：SMA / EMA（与 Python 实现逐行对齐）。 */

import { Indicator } from "../base";
import type { Candle } from "../types";

type SmaState = [number, number[]];

export class SMA extends Indicator {
  readonly name = "sma";
  readonly version = 1;
  readonly period: number;

  constructor(period = 20, intervalMs?: number) {
    super({ period }, intervalMs);
    if (!Number.isInteger(period) || period < 1) throw new Error("SMA period 必须 >= 1");
    this.period = period;
  }

  get minBars(): number {
    return this.period;
  }

  protected initialState(): SmaState {
    return [0, []];
  }

  protected step(state: unknown, candle: Candle): [SmaState, number | null] {
    const [n0, closes] = state as SmaState;
    const next = closes.concat(candle.close).slice(-this.period);
    const n = n0 + 1;
    if (n < this.period) return [[n, next], null];
    let sum = 0;
    for (const v of next) sum += v;
    return [[n, next], sum / this.period];
  }
}

type EmaState = [number, number, number | null];

export class EMA extends Indicator {
  readonly name = "ema";
  readonly version = 1;
  readonly period: number;
  private readonly k: number;

  constructor(period = 21, intervalMs?: number) {
    super({ period }, intervalMs);
    if (!Number.isInteger(period) || period < 1) throw new Error("EMA period 必须 >= 1");
    this.period = period;
    this.k = 2 / (period + 1);
  }

  get minBars(): number {
    return this.period;
  }

  protected initialState(): EmaState {
    return [0, 0, null];
  }

  protected step(state: unknown, candle: Candle): [EmaState, number | null] {
    const [n0, seedSum, ema] = state as EmaState;
    const n = n0 + 1;
    if (n < this.period) return [[n, seedSum + candle.close, null], null];
    if (n === this.period) {
      const seed = (seedSum + candle.close) / this.period;
      return [[n, 0, seed], seed];
    }
    const next = candle.close * this.k + (ema as number) * (1 - this.k);
    return [[n, 0, next], next];
  }
}
