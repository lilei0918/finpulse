const test = require("node:test");
const assert = require("node:assert/strict");
const { buildHeatmap, median, heatChange, productOfSource } = require("../.tmp-heatmap-tests/heatmap.js");

const inputs = [
  { key: "A", symbol: "A", label: "A", category: "半导体", market: "us", product: "stock" },
  { key: "B", symbol: "B", label: "B", category: "半导体", market: "us", product: "stock" },
  { key: "C", symbol: "C", label: "C", category: "半导体", market: "us", product: "perp" },
  { key: "D", symbol: "D", label: "D", category: "量子", market: "us", product: "stock" },
];
const ticks = {
  A: { price: 10, change_pct: 2, extra: { change_5m: 0.5 } },
  B: { price: 20, change_pct: 4, extra: { change_5m: 1.5 } },
  C: { price: 30, change_pct: -2, extra: { change_5m: -0.5 } },
  D: { price: null, change_pct: null },
};

test("中位数与覆盖数排除无报价/过期样本", () => {
  const cells = buildHeatmap(inputs, ticks, "24h", "all", "all", ["半导体", "量子"]);
  const semi = cells.find((c) => c.id === "半导体");
  assert.equal(semi.median, 2); // (2 + 4 + (-2)) / 3
  assert.equal(semi.valid, 3);
  assert.equal(semi.total, 3);
  assert.equal(semi.stockMedian, 3);
  assert.equal(semi.perpMedian, -2);
  const quantum = cells.find((c) => c.id === "量子");
  assert.equal(quantum.median, null);
  assert.equal(quantum.valid, 0);
  assert.equal(quantum.total, 1);
});

test("市场/产品/窗口筛选独立生效", () => {
  const stock = buildHeatmap(inputs, ticks, "5m", "us", "stock", ["半导体", "量子"]);
  const semi = stock.find((c) => c.id === "半导体");
  assert.equal(semi.valid, 2);
  assert.equal(semi.median, 1); // 0.5 和 1.5
  assert.equal(semi.total, 2);
  const crypto = buildHeatmap(inputs, ticks, "24h", "crypto", "all", []);
  assert.equal(crypto.find((c) => c.id === "半导体").valid, 0);
});

test("median / heatChange / productOfSource 基础行为", () => {
  assert.equal(median([]), null);
  assert.equal(median([1, 2, 3, 4]), 2.5);
  assert.equal(heatChange({ price: 1, stale: true, change_pct: 5 }, "24h"), null);
  assert.equal(heatChange({ price: 1, change_pct: 5 }, "24h"), 5);
  assert.equal(heatChange({ price: 1, extra: { change_5m: -1 } }, "5m"), -1);
  assert.equal(productOfSource("binance_spot", "BTCUSDT"), "spot");
  assert.equal(productOfSource("binance_futures", "BTCUSDT"), "perp");
  assert.equal(productOfSource("global_stock", "AAPL"), "stock");
});
