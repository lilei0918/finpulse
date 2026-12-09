/**
 * 交易工作区 UI 结构门禁。
 *
 * 锁住当前 OMS 布局约定，防止回退：
 * 1. 左右两大块：左栏 = 下单 → 连接与同步 → 强平风险 → 账户资金 → 风控限额 → 盘口（整列滚动）；
 * 2. 右栏上方：持仓 + 委托，宽度铺满右栏；
 * 3. 右栏下方：左为「收藏」面板（复用侧栏收藏的同一套 GroupedList/WatchRow），右为两张 K 线；
 * 4. 盘口不再渲染“最新成交”看板；
 * 5. 点击「交易」默认打开 OMS，且打开后 FP 自选面板收起。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");
const exists = (rel) => fs.existsSync(path.join(root, rel));

const workspace = read("web/src/components/trading/TradingWorkspace.tsx");
const book = read("web/src/components/trading/OrderBook.tsx");
const app = read("web/src/App.tsx");
const store = read("web/src/store.ts");
const header = read("web/src/components/Header.tsx");
const types = read("web/src/components/trading/types.ts");
const useData = read("web/src/components/trading/useTradingData.ts");
const prefs = read("web/src/components/trading/prefs.ts");
const css = read("web/src/styles.css");
const ticket = read("web/src/components/trading/OrderTicket.tsx");

const idxOf = (source, needle) => {
  const i = source.indexOf(needle);
  assert.notEqual(i, -1, `缺少 ${needle}`);
  return i;
};

test("OMS 主区：左侧一列（下单+风控+盘口）；右上持仓/委托；右下收藏+双图", () => {
  assert.match(workspace, /className="tw-left-col"/);
  assert.match(workspace, /className="tw-left-ticket"/);
  assert.match(workspace, /className="tw-tables-top"/);
  assert.match(workspace, /className="tw-pos-wrap"/);
  assert.match(workspace, /className="tw-fav-slot"/);
  assert.match(workspace, /className="tw-right-bottom"/);
  assert.match(workspace, /className="tw-charts"/);
  // 旧的「底部信息条」布局已撤回，四张卡片回到左栏
  assert.doesNotMatch(workspace, /tw-bottom/);
  assert.match(css, /\.tw-right-bottom\s*\{/);
  assert.match(css, /\.tw-right-bottom > \.tw-fav-slot\s*\{/);
});

test("左栏顺序：下单 → 连接与同步 → 强平风险 → 账户资金 → 风控限额 → 盘口，整列滚动", () => {
  const left = workspace.slice(
    idxOf(workspace, 'className="tw-left-col"'),
    idxOf(workspace, 'className="tw-splitter-v"'),
  );
  const order = ["tw-left-ticket", "ConnectionSyncCard", "LiquidationRiskCard",
    "AccountFundsCard", "RiskLimitsCard", "<OrderBook"];
  let prev = -1;
  for (const needle of order) {
    const i = left.indexOf(needle);
    assert.notEqual(i, -1, `左栏缺少 ${needle}`);
    assert.ok(i > prev, `${needle} 在左栏里的顺序不对`);
    prev = i;
  }
  // 整列滚动，下单面板不再套一层内滚动
  const leftCol = css.slice(idxOf(css, ".tw-left-col {"), idxOf(css, ".tw-left-ticket {"));
  assert.match(leftCol, /overflow-y: auto/);
  assert.match(leftCol, /flex-direction: column/);
});

test("右上持仓/委托，右下左收藏右双图", () => {
  const tables = idxOf(workspace, 'className="tw-tables-top"');
  const rightBottom = idxOf(workspace, 'className="tw-right-bottom"');
  const fav = idxOf(workspace, 'className="tw-fav-slot"');
  const charts = idxOf(workspace, 'className="tw-charts"');
  assert.ok(tables < rightBottom, "持仓/委托必须在右栏上方");
  assert.ok(rightBottom < fav && fav < charts, "收藏面板必须在两张 K 线左侧");
  const chartBlock = workspace.slice(charts, charts + 160);
  assert.match(chartBlock, /\{children\}/, "图表区仍由 App 作为 children 传入");
  // 表格区与下方之间的横向分隔条可拖动
  assert.match(workspace, /className="tw-splitter-h"/);
  assert.match(workspace, /onPointerDown=\{startDragTables\}/);
});

test("两张 K 线：固定并排，第 3、4 张不挂载也不占位", () => {
  assert.match(app, /chart-grid [^`]*\$\{omsActive \? "oms-two" : ""\}/);
  assert.match(app, /const slotHidden = omsActive \? idx > 1 : singleLayout && activeChart !== idx;/);
  assert.match(app, /slotHidden \? null :/);
  assert.match(css, /\.chart-grid\.oms-two \{[^}]*grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)/);
  assert.match(css, /\.chart-grid\.oms-two \.chart-slot:nth-child\(n\+3\) \{ display: none; \}/);
});

test("收藏面板与未打开交易时的收藏同一套渲染", () => {
  assert.equal(exists("web/src/components/trading/WatchBoard.tsx"), false,
    "自造的紧凑看板已删除，收藏必须复用侧栏同一套组件");
  assert.match(app, /favoritesPanel=\{renderFavoritesPanel\}/);
  assert.match(app, /className="watch-side om-fav-panel"/);
  const panel = app.slice(idxOf(app, "const renderFavoritesPanel ="), idxOf(app, "const persistResearchLayout"));
  assert.match(panel, /watch-scroll favorites/);
  assert.match(panel, /<GroupedList/);
  assert.match(panel, /sections=\{omsFavSections\}/);
  assert.match(panel, /favSet=\{favSet\}/);
  assert.match(panel, /usExtra=\{usExtra\}/);
  // 数据源固定为收藏集合 favKeys，与侧栏「收藏」页同源
  assert.match(app, /const omsFavKeys = useMemo[\s\S]{0,240}?favKeys/);
  assert.match(css, /\.watch-side\.om-fav-panel \{/);
});

test("点收藏：切换下单品种并载入当前 K 线", () => {
  assert.match(workspace, /const pickFavorite = \(key: string, rawSymbol: string\) => \{/);
  assert.match(workspace, /\{favoritesPanel \? favoritesPanel\(pickFavorite\) : null\}/);
  assert.match(app, /onOpen=\{\(key\) => \{[\s\S]{0,120}?onSelect\(key, item\.symbol\);/);
});

test("盘口不再渲染最新成交", () => {
  assert.doesNotMatch(book, /最新成交/);
  assert.doesNotMatch(book, /tw-trades-head/);
  assert.doesNotMatch(book, /tw-trade-row/);
  assert.doesNotMatch(book, /fills:\s*FillRow\[\]/);
});

test("票面买一/卖一走逐笔 WS，且新鲜度用本机接收时间判断", () => {
  const live = read("web/src/components/trading/useLiveBook.ts");
  const ticket = read("web/src/components/trading/OrderTicket.tsx");
  // 逐笔最优买卖价 + 标记价；books5 只作为回退
  assert.match(live, /subscribe\("bbo-tbt"\)/);
  assert.match(live, /subscribe\("mark-price"\)/);
  assert.match(live, /subscribe\("books5"\)/);
  assert.match(live, /BBO_FALLBACK_MS/);
  // 交易所 ts 与本机 recvAt 分开记录：age 用 recvAt，skew 用两者差值
  assert.match(live, /const recvAt = Date\.now\(\)/);
  assert.match(live, /export function bookAgeMs/);
  assert.match(live, /export function bookSkewMs/);
  assert.match(live, /latestRef/);
  // 不能用「交易所 ts - Date.now()」判新鲜度（会被本机时钟偏移污染）
  assert.doesNotMatch(ticket, /Date\.now\(\) - liveBook\.ts/);
  assert.match(ticket, /bookAgeMs\(liveBook\)/);
  assert.match(ticket, /bookAge > BOOK_STALE_MS/);
});

test("下单瞬间重取最新一帧，并用对手价/排队价区分成交方式", () => {
  const ticket = read("web/src/components/trading/OrderTicket.tsx");
  const types = read("web/src/components/trading/types.ts");
  // 价格模式：吃单 / 挂单 / 标记价 / 手动
  for (const label of ["对手价", "排队价", "标记价", "手动"]) {
    assert.match(ticket, new RegExp(label), `缺少 ${label}`);
  }
  assert.match(ticket, /side === "buy" \? bestAsk : bestBid/, "吃单方向必须是买用卖一、卖用买一");
  assert.match(ticket, /side === "buy" \? bestBid : bestAsk/, "排队方向必须是买用买一、卖用卖一");
  // 点击下单时从 ref 取最新一帧，不用上一帧渲染的价格
  assert.match(ticket, /const snapshot = liveBookRef\?\.current \?\? liveBook/);
  assert.match(ticket, /sendPrice = side === "buy" \? snapshot\.ask : snapshot\.bid/);
  // IOC 生效方式透传到后端
  assert.match(ticket, /time_in_force: orderType === "limit" \? tif : undefined/);
  assert.match(types, /time_in_force\?: "GTC" \| "IOC"/);
});

test("标记价用交易所 markPx，不用买卖中点冒充", () => {
  const ticket = read("web/src/components/trading/OrderTicket.tsx");
  assert.match(ticket, /const markPrice = liveBook\.mark \?\? midPrice \?\? livePrice/);
  assert.match(ticket, /markIsExchange/);
  assert.match(read("web/src/components/trading/useLiveBook.ts"), /markPx/);
});

test("盘口阶梯标为 REST 快照，点旧档位给出提醒", () => {
  const workspaceSrc = read("web/src/components/trading/TradingWorkspace.tsx");
  assert.match(book, /快照 \$\{fmtClock\(depthUpdate\)\}/);
  assert.match(workspaceSrc, /该档位来自 \$\{\(age \/ 1000\)\.toFixed\(1\)\}s 前的盘口快照/);
});

test("毫秒延迟数字不能挤动同行的价格模式按钮", () => {
  // 「本机 37ms 前收到」「WS 逐笔 37ms」每秒都在变；若宽度随数字变化，
  // 同一行的对手价/排队价/标记价/手动会左右抖动。
  assert.match(ticket, /className="tw-age-num"/);
  assert.ok((ticket.match(/tw-age-num/g) || []).length >= 2, "两处毫秒数都要包进定宽 span");
  assert.match(css, /\.tw-live-book \{[^}]*min-width/s);
  assert.match(css, /\.tw-live-book \{[^}]*tabular-nums/s);
  assert.match(css, /\.tw-age-num \{[^}]*min-width/s);
  assert.match(css, /\.tw-age-num \{[^}]*tabular-nums/s);
});

test("交易库降级时前端要说明原因，而不是只让按钮变灰", () => {
  assert.match(types, /storage\?: \{/);
  assert.match(workspace, /status\?\.storage\?\.degraded/);
  assert.match(workspace, /交易库不是预期的那个库，已禁止开仓/);
  assert.match(workspace, /平仓仍可执行/);
  assert.match(css, /\.tw-banner-storage \{/);
});
test("面板尺寸可拖动并持久化", () => {
  assert.match(prefs, /favWidth: number/);
  assert.match(prefs, /FAV_MIN = 300/);
  assert.match(prefs, /FAV_MAX = 560/);
  assert.match(workspace, /onPointerDown=\{startDragFav\}/);
  assert.match(workspace, /writeTradingPrefs/);
  // flex 容器里的分隔条必须显式给宽度，否则宽 0 拖不到
  assert.match(css, /\.tw-right-bottom > \.tw-splitter-v \{ flex: 0 0 6px;/);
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
