/**
 * 指标基类：与 Python 侧完全同构的状态机。
 *
 * - Confirmed State 只由收盘事件推进。
 * - Provisional 值每次从 Confirmed State 派生，不累积。
 * - 每 CHECKPOINT_EVERY 根保存 checkpoint，历史修正从有效起点重放。
 */

import type { Candle, UpdateResult } from "./types";
import { OutOfOrderCandle, sameBar } from "./types";

export const CHECKPOINT_EVERY = 256;

export abstract class Indicator {
  abstract readonly name: string;
  abstract readonly version: number;

  readonly params: Record<string, unknown>;
  protected readonly intervalMs?: number;

  private state!: unknown;
  private statePrev: unknown = null;
  private series: (number | null)[] = [];
  private times: number[] = [];
  private checkpoints: [number, unknown][] = [];
  private confirmedTs: number | null = null;
  private confirmedCandle: Candle | null = null;
  private provisionalTs: number | null = null;
  private provisionalValue: number | null = null;
  private revisionCount = 0;

  protected constructor(params: Record<string, unknown>, intervalMs?: number) {
    this.params = { ...params };
    this.intervalMs = intervalMs;
    this.reset();
  }

  protected abstract initialState(): unknown;
  protected abstract step(state: unknown, candle: Candle): [unknown, number | null];

  get minBars(): number {
    return 1;
  }

  reset(): void {
    this.state = this.initialState();
    this.statePrev = null;
    this.series = [];
    this.times = [];
    this.checkpoints = [];
    this.confirmedTs = null;
    this.confirmedCandle = null;
    this.provisionalTs = null;
    this.provisionalValue = null;
    this.revisionCount = 0;
  }

  warmup(candles: Candle[]): (number | null)[] {
    this.reset();
    for (const candle of candles) this.commit(candle);
    return this.getSeries();
  }

  update(candle: Candle, closed = true): UpdateResult {
    if (this.confirmedTs !== null && candle.ts < this.confirmedTs) {
      throw new OutOfOrderCandle(
        `${this.name}: candle ${candle.ts} < confirmed ${this.confirmedTs}`,
      );
    }

    if (candle.ts === this.confirmedTs) {
      if (this.confirmedCandle && sameBar(this.confirmedCandle, candle)) {
        return {
          ts: candle.ts,
          value: this.series.length ? this.series[this.series.length - 1] : null,
          committed: false,
          provisional: false,
          corrected: false,
          needsBackfill: false,
          unconfirmedGap: false,
          revision: this.revisionCount,
        };
      }
      this.correctLast(candle);
      return {
        ts: candle.ts,
        value: this.series.length ? this.series[this.series.length - 1] : null,
        committed: true,
        provisional: false,
        corrected: true,
        needsBackfill: false,
        unconfirmedGap: false,
        revision: this.revisionCount,
      };
    }

    if (!closed) {
      const unconfirmedGap =
        this.provisionalTs !== null && candle.ts > this.provisionalTs;
      const [state, value] = this.step(this.state, candle);
      void state; // 临时值不推进正式状态
      this.provisionalTs = candle.ts;
      this.provisionalValue = value;
      return {
        ts: candle.ts,
        value,
        committed: false,
        provisional: true,
        corrected: false,
        needsBackfill: false,
        unconfirmedGap,
        revision: this.revisionCount,
      };
    }

    let needsBackfill = false;
    if (this.intervalMs && this.confirmedTs !== null) {
      if (candle.ts > this.confirmedTs + this.intervalMs) needsBackfill = true;
    }
    this.commit(candle);
    return {
      ts: candle.ts,
      value: this.series[this.series.length - 1],
      committed: true,
      provisional: false,
      corrected: false,
      needsBackfill,
      unconfirmedGap: false,
      revision: this.revisionCount,
    };
  }

  applyCorrection(candles: Candle[], index: number): (number | null)[] {
    if (index <= 0) return this.warmup(candles);

    let startIndex = -1;
    let state: unknown = this.initialState();
    let kept: [number, unknown][] = [];
    for (const [cpIndex, cpState] of this.checkpoints) {
      if (cpIndex <= index - 1) {
        startIndex = cpIndex;
        state = cpState;
        kept.push([cpIndex, cpState]);
      } else break;
    }

    let series: (number | null)[];
    let times: number[];
    let replayFrom: number;
    if (startIndex < 0) {
      series = [];
      times = [];
      replayFrom = 0;
      state = this.initialState();
      kept = [];
    } else {
      series = this.series.slice(0, startIndex + 1);
      times = this.times.slice(0, startIndex + 1);
      replayFrom = startIndex + 1;
    }

    const checkpoints = kept;
    let prevState: unknown = null;
    for (let offset = replayFrom; offset < candles.length; offset += 1) {
      prevState = state;
      const [nextState, value] = this.step(state, candles[offset]);
      state = nextState;
      series.push(value);
      times.push(candles[offset].ts);
      if ((offset + 1) % CHECKPOINT_EVERY === 0) checkpoints.push([offset, state]);
    }

    this.series = series;
    this.times = times;
    this.checkpoints = checkpoints;
    this.state = state;
    this.statePrev = prevState;
    this.confirmedTs = times.length ? times[times.length - 1] : null;
    this.confirmedCandle = times.length ? candles[times.length - 1] : null;
    this.provisionalTs = null;
    this.provisionalValue = null;
    this.revisionCount += 1;
    return this.getSeries();
  }

  getSeries(): (number | null)[] {
    return this.series.slice();
  }

  getTimes(): number[] {
    return this.times.slice();
  }

  getLatest(): number | null {
    if (this.provisionalTs !== null) return this.provisionalValue;
    return this.series.length ? this.series[this.series.length - 1] : null;
  }

  get confirmedTimestamp(): number | null {
    return this.confirmedTs;
  }

  get checkpointCount(): number {
    return this.checkpoints.length;
  }

  private commit(candle: Candle): void {
    this.statePrev = this.state;
    const [state, value] = this.step(this.state, candle);
    this.state = state;
    this.series.push(value);
    this.times.push(candle.ts);
    this.confirmedTs = candle.ts;
    this.confirmedCandle = candle;
    if (this.provisionalTs === candle.ts) {
      this.provisionalTs = null;
      this.provisionalValue = null;
    }
    if (this.series.length % CHECKPOINT_EVERY === 0) {
      this.checkpoints.push([this.series.length - 1, state]);
    }
  }

  private correctLast(candle: Candle): void {
    const base = this.statePrev ?? this.initialState();
    const [state, value] = this.step(base, candle);
    this.state = state;
    this.series[this.series.length - 1] = value;
    this.times[this.times.length - 1] = candle.ts;
    this.confirmedTs = candle.ts;
    this.confirmedCandle = candle;
    this.revisionCount += 1;
  }
}
