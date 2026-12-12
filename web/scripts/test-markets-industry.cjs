/**
 * 行业归并门禁。
 *
 * 参考站的一级节点是行业（信息技术/宽基指数 ETF/杠杆与反向 ETF…），
 * 市场是顶部切换。归并规则错了会直接毁掉整张图的语义（比如把杠杆 ETF 混进行业里）。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { createRequire } = require("node:module");

const root = path.resolve(__dirname, "..");
const esbuild = createRequire(require.resolve("vite/package.json"))("esbuild");

let mod;
test.before(async () => {
  const out = await esbuild.build({
    entryPoints: [path.join(root, "src/marketsIndustry.ts")],
    bundle: true, write: false, format: "cjs", platform: "node",
  });
  mod = { exports: {} };
  new Function("module", "exports", out.outputFiles[0].text)(mod, mod.exports);
});

const at = (input) => mod.exports.industryOf(input);

test("细分板块归并到 Fiapp 行业", () => {
  assert.equal(at({ sectorId: "semiconductor", label: "NVDA" }), "tech");
  assert.equal(at({ sectorId: "ai-software", label: "PLTR" }), "tech");
  assert.equal(at({ sectorId: "banks", label: "JPM" }), "financial");
  assert.equal(at({ sectorId: "oil", label: "XOM" }), "energy");
  assert.equal(at({ sectorId: "power", label: "CEG" }), "utilities");
  assert.equal(at({ sectorId: "pharma", label: "LLY" }), "health");
  assert.equal(at({ sectorId: "internet", label: "META" }), "telecom");
  assert.equal(at({ sectorId: "consumer", label: "AMZN" }), "consumer-disc");
});

test("ETF 优先级高于所属板块（杠杆 ETF 不混进行业）", () => {
  // 「半导体3倍做多ETF」既在半导体板块，也属于杠杆 ETF —— 参考站归后者
  assert.equal(at({ sectorId: "semiconductor", label: "半导体3倍做多ETF" }), "leveraged-etf");
  assert.equal(at({ sectorId: "leveraged-etf", label: "SOXL" }), "leveraged-etf");
  // 宽基识别
  assert.equal(at({ sectorId: "broad-etf", label: "SPY" }), "broad-etf");
  assert.equal(at({ sectorId: "sector-etf", label: "标普500ETF" }), "broad-etf");
});

test("加密标的落在加密行业", () => {
  assert.equal(at({ sectorId: "crypto", label: "BTCUSDT", market: "crypto" }), "crypto");
  assert.equal(at({ market: "crypto", label: "ETHUSDT" }), "crypto");
});

test("未识别分类落到其他，不臆造行业", () => {
  assert.equal(at({ sectorId: "unknown-sector", label: "XYZ" }), "other");
  assert.equal(at({ label: "???" }), "other");
});

test("行业顺序稳定（信息技术在最前）", () => {
  assert.ok(mod.exports.industryOrder("tech") < mod.exports.industryOrder("financial"));
  assert.ok(mod.exports.industryOrder("financial") < mod.exports.industryOrder("leveraged-etf"));
  assert.equal(mod.exports.industryName("tech"), "信息技术");
});
