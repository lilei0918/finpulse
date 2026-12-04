const test = require("node:test");
const assert = require("node:assert/strict");
const {
  buildHeatmap, median, heatChange, productOfSource,
} = require("../.tmp-heatmap-tests/heatmap.js");

const inputs = [
  { key: "A", symbol: "A", label: "A", category: "半导体", market: "us", product: "stock" },
  { key: "B", symbol: "B", label: "B", category: "半导体", market: "us", product: "stock" },
  { key: "C", symbol: "C", label: "C", category: "半导体", market: "us", product: "perp" },
  { key: "D", symbol: "D", label: "D", category: "半导体", market: "us", product: "stock" },
  { key: "E", symbol: "E", label: "E", category: "量子", market: "crypto", product: "perp" },
];
const ticks = {
  A: { price: 10, change_pct: 8, data_status: "live", extra: { change_5m: 1 } },
  B: { price: 20, change_pct: 4, data_status: "live", extra: { change_5m: 2 } },
  C: { price: 30, change_pct: -6, data_status: "live", extra: { change_5m: -1 } },
  D: { price: null, change_pct: null, data_status: "no_data" },
  E: { price: 40, change_pct: 3, data_status: "live", extra: { change_5m: 0.5 } },
};

test("正股日涨跌与永续 24h 分开计算，不混成主值", () => {
  const cells = buildHeatmap(inputs, ticks, "24h", "all", "all", ["半导体", "量子"]);
  const semi = cells.find((c) => c.id === "半导体");
  assert.equal(semi.stock.median, 6); // (8 + 4) / 2
  assert.equal(semi.stock.valid, 2);
  assert.equal(semi.stock.total, 3);
  assert.equal(semi.perp.median, -6);
  assert.equal(semi.perp.valid, 1);
  assert.equal(semi.perp.total, 1);
});

test("5m 使用同窗样本，且休市/断线样本不进入覆盖", () => {
  const stock = buildHeatmap(inputs, ticks, "5m", "us", "stock", []);
  const semi = stock.find((c) => c.id === "半导体");
  assert.equal(semi.stock.median, 1.5); // 1 和 2
  assert.equal(semi.perp.total, 0);

  const closedStock = heatChange({ price: 10, change_pct: 8, data_status: "closed", extra: { change_5m: 1 } }, "5m", "stock");
  assert.equal(closedStock.value, null);
  const closed24h = heatChange({ price: 10, change_pct: 8, data_status: "closed" }, "24h", "stock");
  assert.deepEqual(closed24h, { value: 8, closed: true });
  assert.equal(heatChange({ price: 10, change_pct: 8, data_status: "closed" }, "24h", "perp").value, null);
});

test("source_offline / no_data / stale 一律排除", () => {
  assert.equal(heatChange({ price: 10, change_pct: 5, data_status: "source_offline" }, "24h", "stock").value, null);
  assert.equal(heatChange({ price: 10, change_pct: 5, data_status: "no_data" }, "24h", "stock").value, null);
  assert.equal(heatChange({ price: 10, change_pct: 5, stale: true, data_status: "live" }, "24h", "stock").value, null);
});

test("市场/产品筛选和分类表外样本", () => {
  const crypto = buildHeatmap(inputs, ticks, "24h", "crypto", "all", []);
  assert.equal(crypto.find((c) => c.id === "半导体").stock.total, 0);
  assert.equal(crypto.find((c) => c.id === "量子").perp.valid, 1);
  const perp = buildHeatmap(inputs, ticks, "24h", "all", "perp", []);
  assert.equal(perp.find((c) => c.id === "半导体").stock.total, 0);
  assert.equal(perp.find((c) => c.id === "半导体").perp.total, 1);
});

test("median / productOfSource 基础行为", () => {
  assert.equal(median([]), null);
  assert.equal(median([1, 2, 3, 4]), 2.5);
  assert.equal(productOfSource("binance_spot", "BTCUSDT"), "spot");
  assert.equal(productOfSource("binance_futures", "BTCUSDT"), "perp");
  assert.equal(productOfSource("binance_tradifi", "NVDAUSDT"), "perp");
  assert.equal(productOfSource("global_stock", "AAPL"), "stock");
});

test("市场归属复用 bucketOf，覆盖分类表外 crypto / us_perp / 交易所后缀", () => {
  const { bucketOf } = require("../.tmp-heatmap-tests/marketBuckets.js");
  assert.equal(bucketOf({ key: "BTCUSDT.WATCH", symbol: "BTCUSDT", market: "crypto", source: "binance_futures", tag: "加密" }), "crypto");
  assert.equal(bucketOf({ key: "NAORISUSDT.WATCH", symbol: "NAORISUSDT", market: "crypto", source: "binance_futures", tag: "" }), "crypto");
  assert.equal(bucketOf({ key: "NVDAUSDT.PERP", symbol: "NVDAUSDT", market: "us_perp", source: "binance_tradifi", tag: "" }), "us");
  assert.equal(bucketOf({ key: "0700.HK", symbol: "0700.HK", market: "hk", source: "global_stock", tag: "" }), "hk");
});

test("行业用标准化代码查表，分类表外样本仍进入市场分母", () => {
  const { primaryOf } = require("../.tmp-heatmap-tests/classification.js");
  const { classificationSymbol } = require("../.tmp-heatmap-tests/marketBuckets.js");
  assert.match(primaryOf(classificationSymbol("NVDAUSDT.PERP")), /AI芯片/);
  assert.match(primaryOf(classificationSymbol("0700.HK")), /互联网/);
  assert.equal(primaryOf(classificationSymbol("NAORISUSDT")), "其他");

  const outside = [{
    key: "NAORISUSDT.WATCH", symbol: "NAORISUSDT", label: "NAORIS",
    category: "其他", market: "crypto", product: "perp",
  }];
  const cells = buildHeatmap(outside, { "NAORISUSDT.WATCH": { price: 1, change_pct: 2, data_status: "live" } }, "24h", "crypto", "all", []);
  const other = cells.find((c) => c.id === "其他");
  assert.equal(other.perp.valid, 1);
  assert.equal(other.perp.total, 1);
});
