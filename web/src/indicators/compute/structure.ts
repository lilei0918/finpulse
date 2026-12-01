/** SMC 市场结构：Swing / BOS / CHoCH / FVG（与 Python 同构）。 */

import { Indicator } from "../base";
import type { Candle } from "../types";

function confirmSwing(
  window: number[],
  left: number,
  right: number,
  wantHigh: boolean,
): number | null {
  if (window.length !== left + right + 1) return null;
  const candidate = window[left];
  for (let i = 0; i < window.length; i += 1) {
    if (i === left) continue;
    if (wantHigh ? window[i] > candidate : window[i] < candidate) return null;
  }
  return candidate;
}

type SwingState = [number[], number | null];

class SwingIndicator extends Indicator {
  readonly version = 1;
  readonly left: number;
  readonly right: number;
  readonly wantHigh: boolean;
  readonly name: string;

  constructor(name: string, wantHigh: boolean, left = 5, right = 5, intervalMs?: number) {
    super({ left, right }, intervalMs);
    if (left < 1 || right < 1) throw new Error("swing 的 left/right 必须 >= 1");
    this.name = name;
    this.wantHigh = wantHigh;
    this.left = left;
    this.right = right;
  }

  get minBars(): number {
    return this.left + this.right + 1;
  }

  protected initialState(): SwingState {
    return [[], null];
  }

  protected step(state: unknown, candle: Candle): [SwingState, number | null] {
    const [window, last] = state as SwingState;
    const value = this.wantHigh ? candle.high : candle.low;
    const size = this.left + this.right + 1;
    const next = window.concat(value).slice(-size);
    const confirmed = confirmSwing(next, this.left, this.right, this.wantHigh);
    const lastValue = confirmed === null ? last : confirmed;
    return [[next, lastValue], lastValue];
  }
}

export class SwingHigh extends SwingIndicator {
  constructor(left = 5, right = 5, intervalMs?: number) {
    super("swing_high", true, left, right, intervalMs);
  }
}

export class SwingLow extends SwingIndicator {
  constructor(left = 5, right = 5, intervalMs?: number) {
    super("swing_low", false, left, right, intervalMs);
  }
}

type StructureState = [number[], number[], number | null, number | null, number];

export function structureStep(
  state: StructureState,
  candle: Candle,
  left: number,
  right: number,
): [StructureState, number] {
  let [highs, lows, lastHigh, lastLow, trend] = state;
  const size = left + right + 1;
  highs = highs.concat(candle.high).slice(-size);
  lows = lows.concat(candle.low).slice(-size);

  const confirmedHigh = confirmSwing(highs, left, right, true);
  if (confirmedHigh !== null) lastHigh = confirmedHigh;
  const confirmedLow = confirmSwing(lows, left, right, false);
  if (confirmedLow !== null) lastLow = confirmedLow;

  let event = 0;
  if (lastHigh !== null && candle.close > lastHigh) {
    event = 1;
    trend = 1;
    lastHigh = null;
  } else if (lastLow !== null && candle.close < lastLow) {
    event = -1;
    trend = -1;
    lastLow = null;
  }
  return [[highs, lows, lastHigh, lastLow, trend], event];
}

class StructureIndicator extends Indicator {
  readonly version = 1;
  readonly left: number;
  readonly right: number;
  readonly name: string;
  readonly mode: "bos" | "choch";

  constructor(mode: "bos" | "choch", left = 5, right = 5, intervalMs?: number) {
    super({ left, right }, intervalMs);
    this.mode = mode;
    this.name = mode;
    this.left = left;
    this.right = right;
  }

  get minBars(): number {
    return this.left + this.right + 2;
  }

  protected initialState(): StructureState {
    return [[], [], null, null, 0];
  }

  protected step(state: unknown, candle: Candle): [StructureState, number | null] {
    const previousTrend = (state as StructureState)[4];
    const [next, event] = structureStep(state as StructureState, candle, this.left, this.right);
    if (event === 0) return [next, null];
    if (this.mode === "bos") {
      if (previousTrend === 0 || event === previousTrend) return [next, event];
      return [next, null];
    }
    if (previousTrend === 0 || event === previousTrend) return [next, null];
    return [next, event];
  }
}

export class BOS extends StructureIndicator {
  constructor(left = 5, right = 5, intervalMs?: number) {
    super("bos", left, right, intervalMs);
  }
}

export class CHoCH extends StructureIndicator {
  constructor(left = 5, right = 5, intervalMs?: number) {
    super("choch", left, right, intervalMs);
  }
}

type FvgState = [Candle | null, Candle | null];

export class FVG extends Indicator {
  readonly name = "fvg";
  readonly version = 1;

  constructor(intervalMs?: number) {
    super({}, intervalMs);
  }

  get minBars(): number {
    return 3;
  }

  protected initialState(): FvgState {
    return [null, null];
  }

  protected step(state: unknown, candle: Candle): [FvgState, number | null] {
    const [prev2, prev1] = state as FvgState;
    let value: number | null = null;
    if (prev2 !== null && prev1 !== null) {
      if (candle.low > prev2.high) value = candle.low - prev2.high;
      else if (candle.high < prev2.low) value = candle.high - prev2.low;
    }
    return [[prev1, candle], value];
  }
}

export interface FvgEvent {
  index: number;
  ts: number;
  kind: "bullish" | "bearish";
  top: number;
  bottom: number;
  size: number;
  fillRatio: number;
  filled: boolean;
}

export function fvgEvents(candles: Candle[]): FvgEvent[] {
  const events: FvgEvent[] = [];
  for (let i = 2; i < candles.length; i += 1) {
    const a = candles[i - 2];
    const c = candles[i];
    let top: number;
    let bottom: number;
    let kind: "bullish" | "bearish";
    if (c.low > a.high) {
      top = c.low;
      bottom = a.high;
      kind = "bullish";
    } else if (c.high < a.low) {
      top = a.low;
      bottom = c.high;
      kind = "bearish";
    } else {
      continue;
    }
    const size = top - bottom;
    let filled = 0;
    for (let j = i + 1; j < candles.length; j += 1) {
      const later = candles[j];
      const penetrated = kind === "bullish"
        ? Math.min(Math.max(later.low, bottom), top) - bottom
        : top - Math.max(Math.min(later.high, top), bottom);
      filled = Math.max(filled, penetrated);
      if (filled >= size) break;
    }
    const ratio = size > 0 ? Math.min(1, filled / size) : 0;
    events.push({
      index: i,
      ts: c.ts,
      kind,
      top,
      bottom,
      size,
      fillRatio: Math.round(ratio * 10000) / 10000,
      filled: ratio >= 0.999,
    });
  }
  return events;
}
