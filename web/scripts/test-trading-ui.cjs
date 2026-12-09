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

test("OMS 主区：下单 | 自选看板 | K线，信息与持仓下移", () => {
  assert.match(workspace, /className="tw-left-col"/);
  assert.match(workspace, /className="tw-left-ticket"/);
  assert.match(workspace, /<WatchBoard/);
  assert.match(workspace, /className="tw-chart-col"/);
  assert.match(workspace, /className="tw-charts tw-charts-single"/);
  assert.match(workspace, /className="tw-bottom"/);
  assert.match(workspace, /className="tw-bottom-info"/);
  assert.match(workspace, /className="tw-bottom-tables"/);
  assert.doesNotMatch(workspace, /className="tw-right-col"/);
  assert.doesNotMatch(workspace, /className="tw-tables-top"/);
  assert.match(css, /\.tw-watchboard\s*\{/);
  assert.match(css, /\.tw-charts-single/);
});

test("下单 → 自选 → K线顺序固定，连接/风控在底部", () => {
  const ticket = idxOf(workspace, 'className="tw-left-ticket"');
  const watch = idxOf(workspace, '<WatchBoard');
  const chart = idxOf(workspace, 'className="tw-chart-col"');
  const bottom = idxOf(workspace, 'className="tw-bottom"');
  assert.ok(ticket < watch && watch < chart && chart < bottom);
  const bottomBody = workspace.slice(bottom);
  for (const needle of ["ConnectionSyncCard", "LiquidationRiskCard", "AccountFundsCard",
                         "RiskLimitsCard", "<OrderBook"]) {
    assert.notEqual(bottomBody.indexOf(needle), -1, `底部缺少 ${needle}`);
  }
});

test("持仓与委托在底部左右并列", () => {
  const bottom = workspace.slice(idxOf(workspace, 'className="tw-bottom"'));
  assert.match(bottom, /className="tw-bottom-tables"/);
  assert.match(bottom, /<PositionsTable/);
  assert.match(bottom, /<OrdersPanel/);
  assert.match(css, /\.tw-bottom-tables\s*\{/);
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
  assert.match(app, /<TradingAreaWrap oms=\{omsActive\} onClose=\{\(\) => setTradingDockOpen\(false\)\}>/);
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
