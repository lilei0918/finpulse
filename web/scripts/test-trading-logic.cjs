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

test("按风险反算仓位：张数向下取整，风险不超预算", () => {
  // 入场 100、止损 90、每张 1 币 → 每张风险 10；预算 105 → 10 张（风险 100）
  const r = calc.sizeByRisk({
    entry: 100, stop: 90, takeProfit: 130, maxLoss: 105,
    leverage: 10, contractSize: 1, side: "buy", available: 1000,
  });
  assert.equal(r.contracts, 10);
  assert.equal(r.riskAmount, 100);
  assert.ok(r.riskAmount <= 105);
  assert.equal(r.notional, 1000);
  assert.equal(r.margin, 100);
  assert.equal(r.rewardAmount, 300);
  assert.equal(Number(r.rr.toFixed(2)), 3);
  assert.equal(r.riskPerContract, 10);
});

test("止损/止盈方向反了要明确拒绝，而不是给出一个错误仓位", () => {
  const wrongStop = calc.sizeByRisk({
    entry: 100, stop: 110, maxLoss: 50, leverage: 10, contractSize: 1, side: "buy",
  });
  assert.equal(wrongStop.contracts, 0);
  assert.match(wrongStop.reason, /止损价方向不对/);

  const wrongTp = calc.sizeByRisk({
    entry: 100, stop: 90, takeProfit: 95, maxLoss: 50, leverage: 10, contractSize: 1, side: "buy",
  });
  assert.equal(wrongTp.contracts, 0);
  assert.match(wrongTp.reason, /止盈价方向不对/);

  // 空头方向相反：止损必须高于入场
  const short = calc.sizeByRisk({
    entry: 100, stop: 110, takeProfit: 80, maxLoss: 100, leverage: 10, contractSize: 1, side: "sell",
  });
  assert.equal(short.contracts, 10);
  assert.equal(short.rewardAmount, 200);
});

test("预算开不出 1 张、保证金不足、盈亏比过低都要告警", () => {
  const tiny = calc.sizeByRisk({
    entry: 100, stop: 90, maxLoss: 5, leverage: 10, contractSize: 1, side: "buy",
  });
  assert.equal(tiny.contracts, 0);
  assert.ok(tiny.warnings.some((w) => w.includes("连 1 张都开不出")));

  const expensive = calc.sizeByRisk({
    entry: 100, stop: 90, maxLoss: 1000, leverage: 2, contractSize: 1, side: "buy", available: 100,
  });
  assert.ok(expensive.warnings.some((w) => w.includes("超过可用")));

  // 多头止盈必须高于入场；这里止损 10、止盈 5 → 盈亏比 0.5
  const poorRr = calc.sizeByRisk({
    entry: 100, stop: 90, takeProfit: 105, maxLoss: 100, leverage: 10, contractSize: 1, side: "buy",
  });
  assert.equal(poorRr.contracts, 10);
  assert.ok(poorRr.warnings.some((w) => w.includes("盈亏比")));
});

test("缺输入时给原因，不返回 0 张的假结果", () => {
  const r = calc.sizeByRisk({ entry: null, stop: 90, maxLoss: 100, leverage: 10, contractSize: 1, side: "buy" });
  assert.equal(r.contracts, 0);
  assert.match(r.reason, /请填写/);
});

test("下单缓冲按杠杆推算：低杠杆不吃掉 5%，高杠杆也不至于不够手续费", () => {
  // 30 倍：手续费约占保证金 3%，缓冲 4%（1-0.96）
  assert.equal(Number(calc.sizeBufferFor(30).toFixed(3)), 0.96);
  // 10 倍：0.01 + 0.01 = 2%
  assert.equal(Number(calc.sizeBufferFor(10).toFixed(3)), 0.98);
  // 1 倍：手续费只有 0.1%，缓冲压到下限 5%… 实际是 0.985 上限
  assert.equal(Number(calc.sizeBufferFor(1).toFixed(3)), 0.985);
  // 极端：非法杠杆退回默认
  assert.equal(calc.sizeBufferFor(0), calc.SIZE_BUFFER);
  assert.equal(calc.sizeBufferFor(-3), calc.SIZE_BUFFER);
  // 缓冲必须始终 < 1（否则会把可用全吃光，被交易所拒）
  for (const lev of [1, 3, 5, 10, 20, 30, 50]) {
    assert.ok(calc.sizeBufferFor(lev) < 1 && calc.sizeBufferFor(lev) > 0.9);
  }
});

test("缓冲后的最大张数：保证金不超过 可用 × 缓冲", () => {
  const spec = { price: 48000, contractSize: 0.01, leverage: 10 };
  const qty = calc.maxContracts(3038.81, spec, calc.sizeBufferFor(10));
  const margin = (qty * spec.contractSize * spec.price) / spec.leverage;
  assert.ok(margin <= 3038.81 * calc.sizeBufferFor(10) + 1e-6, "保证金必须落在缓冲内");
});

test("方向判定：持仓数量字符串按正负判断，否则多头会被当成空头", () => {
  const { isLongPosition, triggerDirection } = calc;
  // "3.000" 这类数量：正=多、负=空
  assert.equal(isLongPosition("3.000"), true);
  assert.equal(isLongPosition("-2"), false);
  assert.equal(isLongPosition(1), true);
  // 方向字符串仍然可用
  assert.equal(isLongPosition("buy"), true);
  assert.equal(isLongPosition("sell"), false);

  // 多头：止盈在上、止损在下
  assert.equal(triggerDirection("3.000", true), "above");
  assert.equal(triggerDirection("3.000", false), "below");
  // 空头：止盈在下、止损在上
  assert.equal(triggerDirection("-3.000", true), "below");
  assert.equal(triggerDirection("-3.000", false), "above");
});

test("手续费按 maker/taker 分别取，净盈亏要扣掉双边", () => {
  const { feeRateFor, FEE_RATES } = calc;
  assert.equal(feeRateFor("okx", "maker"), 0.0002);
  assert.equal(feeRateFor("okx", "taker"), 0.0005);
  assert.equal(feeRateFor("binanceusdm", "maker"), 0.0002);
  // 未知交易所按 taker 保守估
  assert.equal(feeRateFor("unknown-x", "maker"), 0.0005);

  // 限价开 + 市价平：0.02% + 0.05% = 0.07%
  const notional = 10000;
  const entryFee = notional * feeRateFor("okx", "maker");
  const exitFee = notional * feeRateFor("okx", "taker");
  close(entryFee, 2, 1e-9);
  close(exitFee, 5, 1e-9);

  // 毛利润 100 → 净 93
  const gross = 100;
  close(gross - entryFee - exitFee, 93, 1e-9);
  assert.ok(Object.keys(FEE_RATES).includes("okx"));
});

test("健康徽标取值：载荷形状不对时返回 null，绝不能让图表崩", () => {
  const src = require("fs").readFileSync(
    require("path").join(__dirname, "../src/klineHealth.ts"), "utf8");
  // 端点口径变过（单序列对象 vs 聚合 items）：必须用 Array.isArray 兜住
  assert.match(src, /!Array\.isArray\(payload\.items\)\) return null/,
    "pickIntegrity 必须先校验 items 是数组，否则 render 里 find of undefined 会白屏");
});
