/** 指标引擎公共类型（与 app/indicators/types.py 对齐）。 */

export interface Candle {
  /** 开盘时间，毫秒，UTC */
  ts: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  quoteVolume?: number | null;
  takerBuyBase?: number | null;
  takerBuyQuote?: number | null;
}

export interface UpdateResult {
  ts: number;
  value: number | null;
  committed: boolean;
  provisional: boolean;
  corrected: boolean;
  needsBackfill: boolean;
  unconfirmedGap: boolean;
  revision: number;
}

export interface SeriesIdentity {
  exchange: string;
  marketType: string;
  instrumentId: string;
  timeframe: string;
  dataSource: string;
  sessionConfig?: string;
}

export interface IndicatorResult {
  name: string;
  params: Record<string, unknown>;
  version: number;
  times: number[];
  values: (number | null)[];
  quality: "ok" | "insufficient" | "unsupported" | "partial" | "stale" | "error";
  detail: string;
}

export function sameBar(a: Candle, b: Candle): boolean {
  return (
    a.open === b.open &&
    a.high === b.high &&
    a.low === b.low &&
    a.close === b.close &&
    a.volume === b.volume
  );
}

export class OutOfOrderCandle extends Error {}
