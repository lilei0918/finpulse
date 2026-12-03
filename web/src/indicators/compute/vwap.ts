/** VWAP：HLC3 近似口径，与 Python 实现一致。 */

import { Indicator } from "../base";
import type { Candle } from "../types";

export const DAY_MS = 86_400_000;
export type VwapMode = "day_utc" | "day_local" | "week_utc" | "anchored" | "session";
export type VwapOutput = "vwap" | "upper_1" | "lower_1" | "upper_2" | "lower_2" | "upper_3" | "lower_3";
export type VwapMarket = "crypto" | "us" | "hk" | "cn" | "jp" | "tw" | "kr";

export const MODES: string[] = ["day_utc", "day_local", "week_utc", "anchored", "session"];
export const OUTPUTS: string[] = [
  "vwap",
  "upper_1",
  "lower_1",
  "upper_2",
  "lower_2",
  "upper_3",
  "lower_3",
];
export const MARKETS: string[] = ["crypto", "us", "hk", "cn", "jp", "tw", "kr"];

export interface VwapOptions {
  mode?: VwapMode;
  tzOffsetMinutes?: number;
  anchorTs?: number | null;
  sessions?: [number, number][] | null;
  market?: VwapMarket | null;
  output?: VwapOutput;
}

const MARKET_OFFSET_MINUTES: Record<VwapMarket, number> = {
  crypto: 0,
  us: -300,
  hk: 480,
  cn: 480,
  jp: 540,
  tw: 480,
  kr: 540,
};

const MARKET_RANGES_MINUTES: Record<VwapMarket, [number, number][]> = {
  crypto: [[0, 24 * 60]],
  us: [[9 * 60 + 30, 16 * 60]],
  hk: [[9 * 60 + 30, 12 * 60], [13 * 60, 16 * 60]],
  cn: [[9 * 60 + 30, 11 * 60 + 30], [13 * 60, 15 * 60]],
  jp: [[9 * 60, 11 * 60 + 30], [12 * 60 + 30, 15 * 60]],
  tw: [[9 * 60, 13 * 60 + 30]],
  kr: [[9 * 60, 15 * 60 + 30]],
};

function dayStartLocal(tsMs: number, tzOffsetMinutes: number): number {
  const shift = tzOffsetMinutes * 60_000;
  const local = tsMs + shift;
  return local - (local % DAY_MS) - shift;
}

function weekStartUtc(tsMs: number): number {
  const day = tsMs - (tsMs % DAY_MS);
  const weekday = (Math.floor(day / DAY_MS) + 3) % 7;
  return day - weekday * DAY_MS;
}

export function sessionStartMs(
  tsMs: number,
  mode: VwapMode,
  tzOffsetMinutes = 0,
  anchorTs: number | null = null,
  sessions: [number, number][] | null = null,
  market: VwapMarket | null = null,
): number | null {
  switch (mode) {
    case "day_utc":
      return tsMs - (tsMs % DAY_MS);
    case "day_local":
      return dayStartLocal(tsMs, tzOffsetMinutes);
    case "week_utc": {
      return weekStartUtc(tsMs);
    }
    case "anchored":
      if (anchorTs === null || tsMs < anchorTs) return null;
      return anchorTs;
    case "session": {
      const ranges = sessions && sessions.length ? sessions : (market ? MARKET_RANGES_MINUTES[market] : null);
      if (ranges && ranges.length) {
        const tz = tzOffsetMinutes || (market ? MARKET_OFFSET_MINUTES[market] : 0);
        const dayStart = dayStartLocal(tsMs, tz);
        const weekday = (Math.floor(dayStart / DAY_MS) + 3) % 7;
        if (market && market !== "crypto" && (weekday === 5 || weekday === 6)) return null;
        const localMinutes = Math.floor((tsMs - dayStart) / 60_000);
        for (const [start, end] of ranges) {
          if (localMinutes >= start && localMinutes < end) return dayStart + start * 60_000;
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
  readonly version = 2;
  readonly mode: VwapMode;
  readonly tzOffsetMinutes: number;
  readonly anchorTs: number | null;
  readonly sessions: [number, number][] | null;
  readonly market: VwapMarket | null;
  readonly output: VwapOutput;
  readonly sessionFallback: boolean;

  constructor(options: VwapOptions = {}, intervalMs?: number) {
    const mode = options.mode ?? "day_utc";
    const output = options.output ?? "vwap";
    if (!MODES.includes(mode)) throw new Error(`VWAP mode 必须是 ${MODES.join("/")}`);
    if (!OUTPUTS.includes(output)) throw new Error(`VWAP output 必须是 ${OUTPUTS.join("/")}`);
    const market = options.market ?? null;
    if (market !== null && !MARKETS.includes(market)) {
      throw new Error(`VWAP market 必须是 ${MARKETS.join("/")}`);
    }
    let anchorTs: number | null = options.anchorTs ?? null;
    if (anchorTs !== null) {
      anchorTs = Number(anchorTs);
      if (!Number.isInteger(anchorTs) || anchorTs < 0) {
        throw new Error("VWAP anchorTs 必须 >= 0（整数毫秒 UTC 时间戳）");
      }
    }
    super({ mode, output, market }, intervalMs);
    this.mode = mode;
    this.tzOffsetMinutes = options.tzOffsetMinutes ?? 0;
    this.anchorTs = anchorTs;
    this.sessions = options.sessions ?? null;
    this.market = market;
    this.output = output;
    // session 模式缺少时段表和市场日历时回退 day_utc；registry 的 qualityHint
    // 会把该结果降级为 partial 并透出 session_fallback。
    this.sessionFallback =
      mode === "session" && !(options.sessions && options.sessions.length) && !this.market;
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
      this.market,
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
    const vwap = cumV > 0 ? cumPv / cumV : null;
    let value: number | null = null;
    if (vwap !== null) {
      if (this.output === "vwap") {
        value = vwap;
      } else {
        const variance = cumPv2 / cumV - vwap * vwap;
        const std = Math.sqrt(Math.max(0, variance));
        const multiplier = Number(this.output.split("_")[1]);
        value = this.output.startsWith("upper") ? vwap + std * multiplier : vwap - std * multiplier;
      }
    }
    return [[session, cumPv, cumV, cumPv2], value];
  }
}
