/** VWAP：HLC3 近似口径，与 Python 实现一致。 */

import { Indicator } from "../base";
import type { Candle } from "../types";

export const DAY_MS = 86_400_000;
export type VwapMode = "day_utc" | "day_local" | "week_utc" | "anchored" | "session";

export interface VwapOptions {
  mode?: VwapMode;
  tzOffsetMinutes?: number;
  anchorTs?: number | null;
  sessions?: [number, number][] | null;
}

export function sessionStartMs(
  tsMs: number,
  mode: VwapMode,
  tzOffsetMinutes = 0,
  anchorTs: number | null = null,
  sessions: [number, number][] | null = null,
): number | null {
  switch (mode) {
    case "day_utc":
      return tsMs - (tsMs % DAY_MS);
    case "day_local": {
      const shift = tzOffsetMinutes * 60_000;
      const local = tsMs + shift;
      return local - (local % DAY_MS) - shift;
    }
    case "week_utc": {
      const day = tsMs - (tsMs % DAY_MS);
      const weekday = (Math.floor(day / DAY_MS) + 3) % 7;
      return day - weekday * DAY_MS;
    }
    case "anchored":
      if (anchorTs === null || tsMs < anchorTs) return null;
      return anchorTs;
    case "session": {
      if (sessions && sessions.length) {
        for (const [start, end] of sessions) {
          if (tsMs >= start && tsMs < end) return start;
        }
        return null;
      }
      return tsMs - (tsMs % DAY_MS);
    }
    default:
      return tsMs - (tsMs % DAY_MS);
  }
}

type VwapState = [number | null, number, number, number];

export class VWAP extends Indicator {
  readonly name = "vwap";
  readonly version = 1;
  readonly mode: VwapMode;
  readonly tzOffsetMinutes: number;
  readonly anchorTs: number | null;
  readonly sessions: [number, number][] | null;
  readonly sessionFallback: boolean;

  constructor(options: VwapOptions = {}, intervalMs?: number) {
    const mode = options.mode ?? "day_utc";
    super({ mode }, intervalMs);
    this.mode = mode;
    this.tzOffsetMinutes = options.tzOffsetMinutes ?? 0;
    this.anchorTs = options.anchorTs ?? null;
    this.sessions = options.sessions ?? null;
    this.sessionFallback = mode === "session" && !(options.sessions && options.sessions.length);
  }

  get minBars(): number {
    return 1;
  }

  protected initialState(): VwapState {
    return [null, 0, 0, 0];
  }

  protected step(state: unknown, candle: Candle): [VwapState, number | null] {
    const start = sessionStartMs(
      candle.ts,
      this.mode,
      this.tzOffsetMinutes,
      this.anchorTs,
      this.sessions,
    );
    if (start === null) return [[null, 0, 0, 0], null];

    let [session, cumPv, cumV, cumPv2] = state as VwapState;
    if (session !== start) {
      session = start;
      cumPv = 0;
      cumV = 0;
      cumPv2 = 0;
    }

    const hlc3 = (candle.high + candle.low + candle.close) / 3;
    const volume = candle.volume > 0 ? candle.volume : 0;
    cumPv += hlc3 * volume;
    cumV += volume;
    cumPv2 += hlc3 * hlc3 * volume;
    const value = cumV > 0 ? cumPv / cumV : null;
    return [[session, cumPv, cumV, cumPv2], value];
  }
}
