/**
 * 交易模块纯计算层测试。
 *
 * 这些断言覆盖「钱」相关的换算：张数/保证金/名义、止盈止损价格、盈亏、距强平、盈亏比。
 * 任何一个算错都会让用户在真实下单时用错数量或把止损设在盈利方向，因此必须逐条锁住。
 */
const test = require("node:test");
const assert = require("node:assert/strict");

const calc = require("../.tmp-trading-tests/components/trading/calc.js");
const prefs = require("../.tmp-trading-tests/components/trading/prefs.js");

const SPEC = { price: 47000, contractSize: 0.01, leverage: 30 };

const close = (a, b, eps = 1e-6) => assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`);

test("保证金 → 张数：向下取整，不能超过可用张数", () => {
  assert.equal(calc.contractsFromMargin(100, SPEC), 6);
  // 100U × 30x = 3000U 名义，1 张 = 470U，最多 6 张
  close(calc.marginFromContracts(6, SPEC), 94);
  close(calc.notionalFromContracts(6, 47000, 0.01), 2820);
});

test("非法输入返回 null，绝不用 0 冒充", () => {
  assert.equal(calc.contractsFromMargin(0, SPEC), null);
  assert.equal(calc.contractsFromMargin(-5, SPEC), null);
  assert.equal(calc.contractsFromMargin(100, { ...SPEC, price: 0 }), null);
  assert.equal(calc.contractsFromMargin(100, { ...SPEC, contractSize: 0 }), null);
  assert.equal(calc.takerFee(null), null);
  assert.equal(calc.takerFee(0), null);
  assert.equal(calc.parseNumber("abc"), null);
  assert.equal(calc.parseNumber(""), null);
  assert.equal(calc.priceFromMovePct(0, 5), null);
});

test("最大可开张数含 2% 手续费缓冲", () => {
  const n = calc.maxContracts(4719.331637566, SPEC);
  assert.equal(n, Math.floor((4719.331637566 * 30 * calc.SIZE_BUFFER) / (47000 * 0.01)));
  assert.equal(calc.maxContracts(0, SPEC), 0);
});

test("四种输入单位互相换算后下单规模一致", () => {
  const contracts = 6;
  const notional = calc.contractsToAmount(contracts, "notional", SPEC);
  const margin = calc.contractsToAmount(contracts, "margin", SPEC);
  const base = calc.contractsToAmount(contracts, "base", SPEC);
  close(notional, 2820);
  close(margin, 94);
  close(base, 0.06);
  assert.equal(calc.amountToContracts(notional, "notional", SPEC), contracts);
  assert.equal(calc.amountToContracts(margin, "margin", SPEC), contracts);
  assert.equal(calc.amountToContracts(base, "base", SPEC), contracts);
  assert.equal(calc.amountToContracts(contracts, "contracts", SPEC), contracts);
  assert.equal(calc.convertAmount(100, "margin", "margin", SPEC), 100);
  assert.equal(calc.convertAmount(100, "margin", "contracts", SPEC), 6);
});

test("止盈止损：多头止盈在上、止损在下；空头相反", () => {
  const entry = 47000;
  close(calc.triggerPrice({ mode: "pct", value: 5, entry, side: "buy", leverage: 10,
    contracts: 1, contractSize: 0.01, favorable: true }), entry * 1.05);
  close(calc.triggerPrice({ mode: "pct", value: 5, entry, side: "buy", leverage: 10,
    contracts: 1, contractSize: 0.01, favorable: false }), entry * 0.95);
  close(calc.triggerPrice({ mode: "pct", value: 5, entry, side: "sell", leverage: 10,
    contracts: 1, contractSize: 0.01, favorable: true }), entry * 0.95);
  close(calc.triggerPrice({ mode: "pct", value: 5, entry, side: "sell", leverage: 10,
    contracts: 1, contractSize: 0.01, favorable: false }), entry * 1.05);
});

test("ROI 口径：10x 杠杆下 10% ROI 对应 1% 价格波动", () => {
  const entry = 100;
  close(calc.priceFromRoe(entry, "buy", 10, 10), 101);
  close(calc.priceFromRoe(entry, "buy", -10, 10), 99);
  close(calc.priceFromRoe(entry, "sell", 10, 10), 99);
  close(calc.triggerPrice({ mode: "roe", value: 10, entry, side: "buy", leverage: 10,
    contracts: 10, contractSize: 1, favorable: true }), 101);
});

test("金额口径：空头盈利 100U 对应价格下跌", () => {
  const entry = 2000;
  const p = calc.triggerPrice({ mode: "pnl", value: 100, entry, side: "sell", leverage: 5,
    contracts: 10, contractSize: 0.01, favorable: true });
  close(p, entry - 1000);
  const loss = calc.triggerPrice({ mode: "pnl", value: 50, entry, side: "sell", leverage: 5,
    contracts: 10, contractSize: 0.01, favorable: false });
  close(loss, entry + 500);
});

test("持仓盈亏与 ROI", () => {
  close(calc.pnlAtPrice(47000, 48000, "buy", 6, 0.01), 60);
  close(calc.pnlAtPrice(47000, 48000, "sell", 6, 0.01), -60);
  close(calc.roeFromPnl(60, 94), (60 / 94) * 100);
  assert.equal(calc.roeFromPnl(60, 0), null);
});

test("距强平：多头看下方、空头看上方，越过强平归零", () => {
  close(calc.liquidationDistancePct(100, 90, "buy"), 10);
  close(calc.liquidationDistancePct(100, 110, "sell"), 10);
  assert.equal(calc.liquidationDistancePct(100, 105, "buy"), 0);
  assert.equal(calc.liquidationDistancePct(100, null, "buy"), null);
});

test("盈亏比与方向校验", () => {
  close(calc.riskReward(200, -100), 2);
  assert.equal(calc.riskReward(200, 0), null);
  assert.equal(calc.riskReward(null, -100), null);
  assert.equal(calc.triggerMatchesDirection(95, 100, "below"), true);
  assert.equal(calc.triggerMatchesDirection(95, 100, "above"), false);
  assert.equal(calc.triggerMatchesDirection(0, 100, "below"), false);
});

test("品种归一化：OKX 与币安写法互转", () => {
  assert.equal(calc.normalizeSymbol("BTCUSDT", "okx"), "BTC/USDT:USDT");
  assert.equal(calc.normalizeSymbol("btc-usdt-swap", "okx"), "BTC/USDT:USDT");
  assert.equal(calc.normalizeSymbol("ETH/USDT", "okx"), "ETH/USDT:USDT");
  assert.equal(calc.normalizeSymbol("BTC/USDT:USDT", "binance"), "BTCUSDT");
  assert.equal(calc.normalizeSymbol("BTC-USDT-SWAP", "binance"), "BTCUSDT");
  assert.equal(calc.normalizeSymbol("BTCUSDT", "binance"), "BTCUSDT");
  assert.equal(calc.symbolBase("BTC/USDT:USDT"), "BTC");
  assert.equal(calc.symbolQuote("BTC/USDT:USDT"), "USDT");
  assert.equal(calc.normalizeSymbol("", "okx"), "");
});

test("平仓方向与触发方向", () => {
  assert.equal(calc.closingSide("0.01"), "sell");
  assert.equal(calc.closingSide("-0.01"), "buy");
  assert.equal(calc.triggerDirection("buy", true), "above");
  assert.equal(calc.triggerDirection("buy", false), "below");
  assert.equal(calc.triggerDirection("sell", true), "below");
  assert.equal(calc.triggerDirection("sell", false), "above");
});

test("布局偏好：旧版本迁移只重置尺寸，当前版本按上下限收敛", () => {
  // v1/v2 的像素宽度在新布局里没有意义，迁移时只重置尺寸与比例，
  // 列显隐、排序、折叠等用户偏好必须保留。
  const legacy = prefs.clampPrefs({
    ticketWidth: 9999,
    riskWidth: 10,
    bottomHeight: -20,
    showRisk: false,
    hiddenPositionColumns: ["roe", "not-a-column", 3],
    positionsSort: { key: "pnl", dir: "asc" },
    ordersSort: { key: "", dir: "desc" },
  });
  assert.equal(legacy.ticketWidth, 0, "旧版本尺寸回到自适应");
  assert.equal(legacy.analysisRatio, prefs.DEFAULT_TRADING_PREFS.analysisRatio);
  assert.equal(legacy.riskWidth, prefs.RISK_MIN);
  assert.equal(legacy.showRisk, false);
  assert.deepEqual(legacy.hiddenPositionColumns, ["roe"]);
  assert.deepEqual(legacy.positionsSort, { key: "pnl", dir: "asc" });
  assert.equal(legacy.ordersSort, null);
  assert.equal(legacy.version, 3);

  // 当前版本：越界值按 min/max 夹紧，非法列被丢弃
  const current = prefs.clampPrefs({
    version: 3, ticketWidth: 9999, favWidth: 10,
    analysisRatio: 9, tablesRatio: 0.01,
  });
  assert.equal(current.ticketWidth, prefs.TICKET_MAX);
  assert.equal(current.favWidth, prefs.FAV_MIN);
  assert.equal(current.analysisRatio, 0.85);
  assert.equal(current.tablesRatio, 0.30);
});

test("偏好缺省与排序切换", () => {
  const fallback = prefs.clampPrefs(null);
  assert.equal(fallback.ticketWidth, prefs.DEFAULT_TRADING_PREFS.ticketWidth);
  assert.equal(fallback.showRisk, true);
  assert.deepEqual(prefs.toggleSort(null, "pnl"), { key: "pnl", dir: "desc" });
  assert.deepEqual(prefs.toggleSort({ key: "pnl", dir: "desc" }, "pnl"), { key: "pnl", dir: "asc" });
  assert.deepEqual(prefs.toggleSort({ key: "pnl", dir: "asc" }, "roe"), { key: "roe", dir: "desc" });
});

test("ROI 以本金为基准：本金 1000、10 张、-10% 止损对应价格 90", () => {
  const p = calc.triggerPrice({ mode: "roe", value: -10, entry: 100, side: "buy",
    leverage: 10, contracts: 10, contractSize: 1, favorable: false, principal: 1000 });
  close(p, 90);
  const short = calc.triggerPrice({ mode: "roe", value: -10, entry: 100, side: "sell",
    leverage: 10, contracts: 10, contractSize: 1, favorable: false, principal: 1000 });
  close(short, 110);
});
