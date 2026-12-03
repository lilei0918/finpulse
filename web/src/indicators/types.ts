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

/**
 * 收盘幂等判断：同一根 K 线的最终 OHLCV 与成交量口径字段是否一致。
 * `quoteVolume / takerBuyBase / takerBuyQuote` 必须参与比较：CVD 等指标依赖
 * taker 主动买量，OHLCV 相同但 taker 变化时必须走修正路径。
 */
export function sameBar(a: Candle, b: Candle): boolean {
  return (
    a.open === b.open &&
    a.high === b.high &&
    a.low === b.low &&
    a.close === b.close &&
    a.volume === b.volume &&
    (a.quoteVolume ?? null) === (b.quoteVolume ?? null) &&
    (a.takerBuyBase ?? null) === (b.takerBuyBase ?? null) &&
    (a.takerBuyQuote ?? null) === (b.takerBuyQuote ?? null)
  );
}

export class OutOfOrderCandle extends Error {}
