/** 动量类指标：RSI（Wilder）。 */

import { Indicator } from "../base";
import type { Candle } from "../types";

export function rsiFromAverages(avgGain: number, avgLoss: number, flatMode: string = "finpulse"): number {
  if (avgLoss === 0 && avgGain === 0) return flatMode === "talib" ? 0 : 50;
  if (avgLoss === 0) return 100;
  if (avgGain === 0) return 0;
  return 100 - 100 / (1 + avgGain / avgLoss);
}

type RsiState = [number, number | null, number, number, number, number, number, boolean];

export class RSI extends Indicator {
  readonly name = "rsi";
  readonly version = 2;
  readonly period: number;
  readonly flatMode: string;

  constructor(periodOrParams: number | Record<string, unknown> = 14, intervalMs?: number) {
    const params = typeof periodOrParams === "number" ? { period: periodOrParams } : periodOrParams;
    super(params, intervalMs);
    const period = Number(params.period ?? 14);
    if (!Number.isInteger(period) || period < 1) throw new Error("RSI period 必须 >= 1");
    const flatMode = String(params.flatMode ?? params.flat_mode ?? "finpulse");
    if (flatMode !== "finpulse" && flatMode !== "talib") throw new Error("flatMode 必须是 finpulse 或 talib");
    this.period = period;
    this.flatMode = flatMode;
  }

  get minBars(): number {
    return this.period + 1;
  }

  protected initialState(): RsiState {
    return [0, null, 0, 0, 0, 0, 0, false];
  }

  protected step(state: unknown, candle: Candle): [RsiState, number | null] {
    const [n0, prev, avgGain0, avgLoss0, accGain0, accLoss0, deltas0, seeded0] =
      state as RsiState;
    const n = n0 + 1;
    if (prev === null) return [[n, candle.close, 0, 0, 0, 0, 0, false], null];

    const delta = candle.close - prev;
    const gain = delta > 0 ? delta : 0;
    const loss = delta < 0 ? -delta : 0;

    if (!seeded0) {
      const accGain = accGain0 + gain;
      const accLoss = accLoss0 + loss;
      const deltas = deltas0 + 1;
      if (deltas >= this.period) {
        const avgGain = accGain / this.period;
        const avgLoss = accLoss / this.period;
        return [[n, candle.close, avgGain, avgLoss, accGain, accLoss, deltas, true],
          rsiFromAverages(avgGain, avgLoss, this.flatMode)];
      }
      return [[n, candle.close, avgGain0, avgLoss0, accGain, accLoss, deltas, false], null];
    }

    const avgGain = (avgGain0 * (this.period - 1) + gain) / this.period;
    const avgLoss = (avgLoss0 * (this.period - 1) + loss) / this.period;
    return [[n, candle.close, avgGain, avgLoss, accGain0, accLoss0, deltas0, true],
      rsiFromAverages(avgGain, avgLoss, this.flatMode)];
  }
}
