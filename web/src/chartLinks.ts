export interface ChartDetailItem {
  source?: string;
  symbol?: string;
  key?: string;
  market?: string;
}

export interface ChartDetailLink {
  url: string;
  venue: string;
}

/**
 * 图卡「详情」的外链目标。
 *
 * 现货和合约是不同产品：`binance_spot` 必须去现货交易页，不能走合约页；
 * 币安永续/TradFi 永续仍走合约页。港股/A股/美股正股走雪球个股页。
 */
export function chartDetailUrl(item: ChartDetailItem): ChartDetailLink | null {
  const source = String(item.source || "");
  const symbol = String(item.symbol || "");
  if (source === "binance_spot" || source === "binance-spot") {
    if (!symbol) return null;
    return {
      url: `https://www.binance.com/zh-CN/trade/${encodeURIComponent(symbol)}?type=spot`,
      venue: "币安现货",
    };
  }
  if (source.startsWith("binance")) {
    if (!symbol) return null;
    return {
      url: `https://www.binance.com/zh-CN/futures/${encodeURIComponent(symbol)}`,
      venue: "币安合约",
    };
  }
  if (source !== "cn_stock" && source !== "global_stock" && source !== "futu") return null;
  const digits = (value: string) => String(value || "").replace(/\D/g, "");
  const keySuffix = String(String(item.key || "").split(".").pop() || "").toUpperCase();
  if (source === "cn_stock" || item.market === "cn") {
    const code = digits(symbol || item.key || "");
    if (!code) return null;
    const exchange = ["SH", "SZ", "BJ"].includes(keySuffix)
      ? keySuffix
      : /^92|^[48]/.test(code)
        ? "BJ"
        : /^[569]/.test(code)
          ? "SH"
          : "SZ";
    return { url: `https://xueqiu.com/S/${exchange}${code}`, venue: "雪球" };
  }
  if (item.market === "hk") {
    const code = digits(symbol || item.key || "").padStart(5, "0");
    return { url: `https://xueqiu.com/S/${code}`, venue: "雪球" };
  }
  const ticker = String(symbol || String(item.key || "").split(".")[0] || "")
    .replace(/^US\./i, "")
    .toUpperCase();
  return ticker ? { url: `https://xueqiu.com/S/${ticker}`, venue: "雪球" } : null;
}
