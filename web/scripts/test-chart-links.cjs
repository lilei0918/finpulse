const test = require("node:test");
const assert = require("node:assert/strict");
const { chartDetailUrl } = require("../.tmp-chart-links-tests/chartLinks.js");

test("币安现货详情走现货页，不再走合约页", () => {
  const spot = chartDetailUrl({ source: "binance_spot", symbol: "BTCUSDT", key: "BTCUSDT.BINANCE_SPOT", market: "crypto" });
  assert.ok(spot);
  assert.equal(spot.venue, "币安现货");
  assert.match(spot.url, /\/zh-CN\/trade\/BTCUSDT\?type=spot$/);
  assert.doesNotMatch(spot.url, /\/futures\//);
});

test("同名现货与永续的详情目标不同", () => {
  const spot = chartDetailUrl({ source: "binance_spot", symbol: "BTCUSDT", key: "BTCUSDT.BINANCE_SPOT", market: "crypto" });
  const perp = chartDetailUrl({ source: "binance_futures", symbol: "BTCUSDT", key: "BTCUSDT.BINANCE_FUTURES", market: "crypto" });
  assert.equal(perp.venue, "币安合约");
  assert.match(perp.url, /\/zh-CN\/futures\/BTCUSDT$/);
  assert.notEqual(spot.url, perp.url);
});

test("TradFi 永续仍走币安合约页", () => {
  const tradfi = chartDetailUrl({ source: "binance_tradifi", symbol: "NVDAUSDT", key: "NVDAUSDT.BINANCE_TRADFI", market: "us_perp" });
  assert.equal(tradfi.venue, "币安合约");
  assert.match(tradfi.url, /\/futures\/NVDAUSDT$/);
});

test("A股 / 港股 / 美股正股走雪球个股页", () => {
  assert.equal(chartDetailUrl({ source: "cn_stock", symbol: "600519", key: "600519.SH", market: "cn" }).url, "https://xueqiu.com/S/SH600519");
  assert.equal(chartDetailUrl({ source: "global_stock", symbol: "00700", key: "00700.HK", market: "hk" }).url, "https://xueqiu.com/S/00700");
  assert.equal(chartDetailUrl({ source: "global_stock", symbol: "AAPL", key: "AAPL.US", market: "us" }).url, "https://xueqiu.com/S/AAPL");
});

test("未知来源不生成详情链接", () => {
  assert.equal(chartDetailUrl({ source: "okx", symbol: "BTCUSDT", key: "BTCUSDT.OKX" }), null);
});
