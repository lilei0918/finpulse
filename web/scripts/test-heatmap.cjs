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
  A: { price: 10, change_pct: 8, data_status: "live", extra: { change_5m: 1, change_5m_valid: true } },
  B: { price: 20, change_pct: 4, data_status: "live", extra: { change_5m: 2, change_5m_valid: true } },
  C: { price: 30, change_pct: -6, data_status: "live", extra: { change_5m: -1, change_5m_valid: true } },
  D: { price: null, change_pct: null, data_status: "no_data" },
  E: { price: 40, change_pct: 3, data_status: "live", extra: { change_5m: 0.5, change_5m_valid: true } },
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

  const closedStock = heatChange({ price: 10, change_pct: 8, data_status: "closed", extra: { change_5m: 1, change_5m_valid: true } }, "5m", "stock");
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

test("混合开市/收市时股票口径记录实际收盘数量", () => {
  const mixed = [
    { key: "S1", symbol: "S1", label: "S1", category: "半导体", market: "us", product: "stock" },
    { key: "S2", symbol: "S2", label: "S2", category: "半导体", market: "us", product: "stock" },
    { key: "S3", symbol: "S3", label: "S3", category: "半导体", market: "us", product: "stock" },
  ];
  const mixedTicks = {
    S1: { price: 10, change_pct: 1, data_status: "live" },
    S2: { price: 10, change_pct: 2, data_status: "closed" },
    S3: { price: 10, change_pct: 3, data_status: "closed" },
  };
  const cell = buildHeatmap(mixed, mixedTicks, "24h", "us", "all", []).find((c) => c.id === "半导体");
  assert.equal(cell.stock.valid, 3);
  assert.equal(cell.stock.total, 3);
  assert.equal(cell.stock.closed, 2);
  const five = buildHeatmap(mixed, mixedTicks, "5m", "us", "stock", []).find((c) => c.id === "半导体");
  assert.equal(five.stock.valid, 0);
  assert.equal(five.stock.total, 3);

  const allLive = buildHeatmap([mixed[0]], { S1: mixedTicks.S1 }, "24h", "us", "all", []).find((c) => c.id === "半导体");
  assert.equal(allLive.stock.closed, 0);
  const allClosed = buildHeatmap(mixed.slice(1), { S2: mixedTicks.S2, S3: mixedTicks.S3 }, "24h", "us", "all", []).find((c) => c.id === "半导体");
  assert.equal(allClosed.stock.closed, 2);
});

test("连接断开时缓存值不进入实时覆盖", () => {
  const cells = buildHeatmap(inputs, ticks, "24h", "all", "all", ["半导体"], false);
  const semi = cells.find((c) => c.id === "半导体");
  assert.equal(semi.stock.valid, 0);
  assert.equal(semi.perp.valid, 0);
  assert.equal(semi.stock.median, null);
  assert.equal(semi.rows.some((row) => row.cached), true);
});

test("主流板块映射、固定唯一顺序与图标配置", () => {
  const { HEAT_SECTORS, sectorFor } = require("../.tmp-heatmap-tests/heatSectors.js");
  assert.equal(HEAT_SECTORS.length, 34);
  assert.equal(new Set(HEAT_SECTORS.map((s) => s.id)).size, HEAT_SECTORS.length);
  assert.equal(new Set(HEAT_SECTORS.map((s) => s.name)).size, HEAT_SECTORS.length);
  assert.deepEqual(HEAT_SECTORS.slice(0, 5).map((s) => s.id), ["crypto", "web3", "crypto-ai", "stablecoin", "crypto-finance"]);
  assert.deepEqual(HEAT_SECTORS.slice(-3).map((s) => s.id), ["commodity", "forex", "other"]);
  for (const sector of HEAT_SECTORS) {
    assert.match(sector.color, /var\(--|color-mix\(/);
    assert.doesNotMatch(sector.color, /#[0-9a-f]{3,8}/i);
    assert.ok(sector.icon);
  }
  assert.equal(sectorFor("AI芯片与半导体", "存储芯片与HBM").name, "半导体");
  assert.equal(sectorFor("AI硬件与数据中心", "光通信与CPO").name, "光通信");
  assert.equal(sectorFor("加密货币与Web3", "核心加密资产").name, "加密");
  assert.equal(sectorFor("加密货币与Web3", "AI智能体与Agent生态").name, "加密AI");
  assert.equal(sectorFor("航天、国防与前沿科技", "量子计算").name, "量子");
  assert.equal(sectorFor("金融与加密金融", "稳定币与RWA").name, "稳定币");
  assert.equal(sectorFor("指数、ETF与杠杆产品", "单股杠杆ETF").name, "杠杆ETF");
  assert.equal(sectorFor("电力、能源与关键矿产", "工业制造与工程机械").name, "工业制造");
  assert.equal(sectorFor("未知", "未知").name, "其他");

  const cat = [{
    key: "CATUSDT.PERP", symbol: "CATUSDT", label: "Caterpillar",
    category: sectorFor("电力、能源与关键矿产", "工业制造与工程机械").id,
    market: "us", product: "perp",
  }];
  const cell = buildHeatmap(cat, { "CATUSDT.PERP": { price: 1, change_pct: 2, data_status: "live" } }, "24h", "us", "all", []);
  assert.equal(cell[0].perp.valid, 1);
  assert.equal(cell[0].perp.total, 1);
});
