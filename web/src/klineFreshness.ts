/**
 * 合并 REST 末根与 WS 末根的唯一规则：同一根 K 线，WS 在 REST 请求开始后
 * 到达则 WS 更新；否则使用 REST。避免 5 秒轮询的旧响应覆盖更新后的 WS。
 */
export interface CandleLike {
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
