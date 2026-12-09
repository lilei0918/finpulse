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

test("OMS 主区是左/右两栏，右栏再拆表格与图表", () => {
  assert.match(workspace, /className="tw-left-col"/);
  assert.match(workspace, /className="tw-right-col"/);
  assert.match(workspace, /className="tw-tables-top"/);
  assert.match(workspace, /className="tw-pos-wrap"/);
  assert.match(workspace, /className="tw-charts"/);
  assert.doesNotMatch(workspace, /className="tw-center"/);
  assert.doesNotMatch(workspace, /<RiskPanel/);
  assert.match(css, /\.tw-left-col\s*\{/);
  assert.match(css, /\.tw-right-col\s*\{/);
  assert.match(css, /\.tw-tables-top\s*\{/);
  assert.match(css, /\.tw-charts\s*\{/);
});

test("左栏自上而下顺序固定", () => {
  // 从 JSX 左栏起点开始找，避免命中文件顶部的 import 语句。
  const body = workspace.slice(idxOf(workspace, 'className="tw-left-ticket"'));
  const order = [
    "tw-left-ticket",
    "ConnectionSyncCard",
    "LiquidationRiskCard",
    "AccountFundsCard",
    "RiskLimitsCard",
    "<OrderBook",
  ];
  let prev = -1;
  for (const needle of order) {
    const i = body.indexOf(needle);
    assert.notEqual(i, -1, `左栏缺少 ${needle}`);
    assert.ok(i > prev, `${needle} 位置应在上一项之后`);
    prev = i;
  }
});

test("持仓与委托各占表格区高度的一半", () => {
  assert.match(workspace, /const tablesHeight = Math\.max\(TABLES_MIN, Math\.min\(TABLES_MAX, prefs\.bottomHeight\)\)/);
  assert.match(workspace, /Math\.round\(tablesHeight \/ 2\)/);
  assert.match(workspace, /className="tw-pos-wrap" style=\{\{ height: tableHeight \}\}/);
  assert.match(workspace, /className="tw-orders-wrap" style=\{\{ height: tableHeight \}\}/);
});

test("表格区与 4 图之间可拖动调整高度", () => {
  assert.match(workspace, /const startDragTables = \(event: React\.PointerEvent\)/);
  assert.match(workspace, /className="tw-splitter-h"/);
  assert.match(workspace, /onPointerDown=\{startDragTables\}/);
  assert.match(css, /\.tw-splitter-h\s*\{/);
  assert.match(css, /cursor: row-resize/);
});

test("右栏下方渲染 App 传入的 4 图图表区", () => {
  const right = workspace.slice(idxOf(workspace, 'className="tw-charts"'));
  assert.match(right.slice(0, 200), /\{children\}/);
  assert.match(workspace, /children\?: ReactNode/);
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
