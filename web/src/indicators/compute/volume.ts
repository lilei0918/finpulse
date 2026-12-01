/** 成交量类指标：Volume MA / RVOL。 */

import { Indicator } from "../base";
import type { Candle } from "../types";

type VolState = [number, number[]];

export class VolumeMA extends Indicator {
  readonly name = "volume_ma";
  readonly version = 1;
  readonly period: number;

  constructor(period = 20, intervalMs?: number) {
    super({ period }, intervalMs);
    if (!Number.isInteger(period) || period < 1) throw new Error("VolumeMA period 必须 >= 1");
    this.period = period;
  }

  get minBars(): number {
    return this.period;
  }

  protected initialState(): VolState {
    return [0, []];
  }

  protected step(state: unknown, candle: Candle): [VolState, number | null] {
    const [n0, volumes] = state as VolState;
    const next = volumes.concat(candle.volume).slice(-this.period);
    const n = n0 + 1;
    if (n < this.period) return [[n, next], null];
    let sum = 0;
    for (const v of next) sum += v;
    return [[n, next], sum / this.period];
  }
}

export class RVOL extends Indicator {
  readonly name = "rvol";
  readonly version = 1;
  readonly period: number;

  constructor(period = 20, intervalMs?: number) {
    super({ period }, intervalMs);
    if (!Number.isInteger(period) || period < 1) throw new Error("RVOL period 必须 >= 1");
    this.period = period;
  }

  get minBars(): number {
    return this.period + 1;
  }

  protected initialState(): VolState {
    return [0, []];
  }

  protected step(state: unknown, candle: Candle): [VolState, number | null] {
    const [n0, volumes] = state as VolState;
    let value: number | null = null;
    if (volumes.length === this.period) {
      let sum = 0;
      for (const v of volumes) sum += v;
      const average = sum / this.period;
      if (average > 0) value = candle.volume / average;
    }
    const next = volumes.concat(candle.volume).slice(-this.period);
    return [[n0 + 1, next], value];
  }
}
