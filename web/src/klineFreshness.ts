/**
 * 合并 REST 末根与 WS 末根的唯一规则：同一根 K 线，WS 在 REST 请求开始后
 * 到达则 WS 更新；否则使用 REST。避免 5 秒轮询的旧响应覆盖更新后的 WS。
 */
export interface CandleLike {
  raw?: number[];
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  quoteVolume?: number | null;
  takerBuyBase?: number | null;
  takerBuyQuote?: number | null;
}

export function preferLiveOverRest<T extends CandleLike>(
  rest: T,
  live: T | null,
  liveReceivedAt: number,
  requestStartedAt: number,
): T {
  if (!live) return rest;
  if (live.time !== rest.time) return rest;
  return liveReceivedAt >= requestStartedAt ? live : rest;
}

export const BINANCE_LIVE_SOURCE = "binance-contract";

/** REST 来源是否允许合并币安合约 WS。OKX/股票等来源必须继续用自己的 REST。 */
export function restSupportsBinanceWs(source: string | null | undefined): boolean {
  return !source || source.startsWith("binance");
}

/** 当前图表标的对应的 WS 来源；现货没有合约 WS，不能串用。 */
export function liveSourceForItem(source: string): string | null {
  return source === "binance_futures" || source === "binance_tradifi"
    ? BINANCE_LIVE_SOURCE
    : null;
}

/** 把修正后的 OHLCV 写回供应商原始行；未修正列（收盘时间/笔数/尾列）不得清零。 */
export function candleToBar(d: CandleLike): number[] {
  const missing = null as unknown as number;
  const base: unknown[] = d.raw
    ? [...d.raw]
    : [0, 0, 0, 0, 0, 0, missing, missing, missing, missing, missing, missing];
  base[0] = d.time * 1000;
  base[1] = d.open; base[2] = d.high; base[3] = d.low; base[4] = d.close; base[5] = d.volume;
  return base as number[];
}

import { klineSourceFamily } from "./klineCache";

/**
 * 迟到响应守卫：请求开始时所属来源、响应来源、当前图表来源三者必须同一家族。
 * 用于“全部”这类跨换源时刻才返回的请求，避免旧交易所响应覆盖新来源。
 */
export function sourceStillValid(
  requestedSource: string | null | undefined,
  responseSource: string,
  currentSource: string | null | undefined,
): boolean {
  const responseFamily = klineSourceFamily(responseSource);
  if (currentSource) {
    // 请求期间没有换源：接受响应（包括后端在单次请求内切到 OKX 兜底）。
    if (requestedSource && klineSourceFamily(currentSource) === klineSourceFamily(requestedSource)) {
      return true;
    }
    // 请求来源未知或期间已换源：只接受当前来源家族的迟到响应。
    return klineSourceFamily(currentSource) === responseFamily;
  }
  return true;
}
