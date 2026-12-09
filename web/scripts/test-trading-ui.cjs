/**
 * 交易工作区 UI 结构门禁。
 *
 * 锁住当前 OMS 布局约定，防止回退：
 * 1. 左栏：下单 → 连接与同步 → 强平风险 → 账户资金 → 风控限额 → 盘口；
 * 2. 右栏上方：持仓 + 委托，各占当前委托高度的一半，宽度铺满右栏；
 * 3. 右栏下方：4 个 K 线窗口（由 App 作为 children 传入）；
 * 4. 盘口不再渲染“最新成交”看板；
 * 5. 点击「交易」默认打开 OMS，且打开后 FP 自选面板收起。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");

const workspace = read("web/src/components/trading/TradingWorkspace.tsx");
const book = read("web/src/components/trading/OrderBook.tsx");
const app = read("web/src/App.tsx");
const store = read("web/src/store.ts");
const header = read("web/src/components/Header.tsx");
const types = read("web/src/components/trading/types.ts");
const useData = read("web/src/components/trading/useTradingData.ts");
const css = read("web/src/styles.css");

const idxOf = (source, needle) => {
  const i = source.indexOf(needle);
  assert.notEqual(i, -1, `缺少 ${needle}`);
  return i;
};

test("OMS 主区：左侧下单；右上持仓/委托；右下自选与单图 K线", () => {
  assert.match(workspace, /className="tw-left-col"/);
  assert.match(workspace, /className="tw-left-ticket"/);
  assert.match(workspace, /className="tw-tables-top"/);
  assert.match(workspace, /className="tw-pos-wrap"/);
  assert.match(workspace, /className="tw-right-bottom"/);
  assert.match(workspace, /<WatchBoard/);
  assert.match(workspace, /className="tw-charts tw-charts-single"/);
  assert.match(workspace, /className="tw-bottom-info"/);
  assert.doesNotMatch(workspace, /className="tw-bottom-tables"/);
  assert.match(css, /\.tw-right-bottom\s*\{/);
  assert.match(css, /\.tw-watchboard\s*\{/);
  assert.match(css, /\.tw-charts-single/);
});

test("订单面板在左，持仓/委托在右上，自选/图表在右下，信息在底部", () => {
  const ticket = idxOf(workspace, 'className="tw-left-ticket"');
  const tables = idxOf(workspace, 'className="tw-tables-top"');
  const rightBottom = idxOf(workspace, 'className="tw-right-bottom"');
  const watch = idxOf(workspace, '<WatchBoard');
  const chart = idxOf(workspace, 'className="tw-charts tw-charts-single"');
  const info = idxOf(workspace, 'className="tw-bottom-info"');
  assert.ok(ticket < tables && tables < rightBottom);
  assert.ok(rightBottom < watch && watch < chart && chart < info);
  const infoBody = workspace.slice(info);
  for (const needle of ["ConnectionSyncCard", "LiquidationRiskCard", "AccountFundsCard",
                         "RiskLimitsCard", "<OrderBook"]) {
    assert.notEqual(infoBody.indexOf(needle), -1, `底部缺少 ${needle}`);
  }
});

test("自选看板读取 FP 收藏与全部列表", () => {
  assert.match(workspace, /watchKeys=\{watchKeys\}/);
  assert.match(workspace, /favKeys=\{favKeys\}/);
  assert.match(read("web/src/components/trading/WatchBoard.tsx"), /收藏/);
  assert.match(read("web/src/components/trading/WatchBoard.tsx"), /全部/);
  assert.match(css, /\.tw-watch-tabs/);
});

test("只渲染当前一张 K 线", () => {
  assert.match(workspace, /tw-charts-single/);
  assert.match(css, /\.tw-charts-single > \.chart-grid\s*\{/);
  const chart = workspace.slice(idxOf(workspace, 'className="tw-charts tw-charts-single"'));
  assert.match(chart.slice(0, 200), /\{children\}/);
});

test("盘口不再渲染最新成交", () => {
  assert.doesNotMatch(book, /最新成交/);
  assert.doesNotMatch(book, /tw-trades-head/);
  assert.doesNotMatch(book, /tw-trade-row/);
  assert.doesNotMatch(book, /fills:\s*FillRow\[\]/);
});

test("点击交易默认打开 OMS，并收起 FP 自选面板", () => {
  assert.match(header, /const openTradingDock = useApp\(\(s\) => s\.openTradingDock\)/);
  assert.match(header, /if \(omsOpen\) setTradingDockOpen\(false\);\s*else openTradingDock\(\);/);
  assert.match(app, /const omsActive = tradingDockOpen && tradingVenue === "oms"/);
  assert.match(app, /<TradingAreaWrap oms=\{omsActive\} onClose=\{\(\) => setTradingDockOpen\(false\)\}/);
  assert.match(app, /className="oms-workspace"/);
  assert.match(app, /\{!omsActive && \(/);
  const watchBranch = app.slice(idxOf(app, "{!omsActive && ("));
  assert.match(watchBranch.slice(0, 400), /className="watch-side"/);
  assert.match(css, /\.terminal-layout > \.oms-workspace/);
  // OMS 工作区铺满主区，不再有 OMS / K 线左右分隔条。
  assert.doesNotMatch(app, /oms-resizer/);
  assert.doesNotMatch(css, /\.oms-resizer/);
});

test("交易面板默认不自动打开", () => {
  assert.match(store, /tradingDockOpen: false,/);
  assert.match(store, /openTradingDock: \(symbol, side\) => set\(\{\s*tradingDockOpen: true, tradingVenue: "oms"/);
});

test("账户生命周期状态与手动重连接线", () => {
  assert.match(types, /status\?: string/);
  assert.match(types, /credential_status\?: string/);
  assert.match(types, /trading_enabled\?: boolean/);
  assert.match(workspace, /ACCOUNT_STATUS_LABEL/);
  assert.match(workspace, /const accountReady =/);
  assert.match(workspace, /accounts\/\$\{encodeURIComponent\(accountId\)\}\/reconnect/);
  assert.match(workspace, /enabled=\{tradingEnabled\}/);
  assert.match(useData, /msg\.type\?\.startsWith\("account\."\)/);
});
