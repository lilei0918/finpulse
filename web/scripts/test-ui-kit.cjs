/**
 * UI Kit 门禁：组件、第二入口、主题 token 与生产隔离。
 * 只做静态约定检查；交互/键盘/截图由 gallery 与 ui-harness 负责。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");

test("UI kit 组件与 gallery 第二入口存在", () => {
  const files = [
    "web/src/ui/Button.tsx", "web/src/ui/Controls.tsx", "web/src/ui/Dialog.tsx",
    "web/src/ui/Feedback.tsx", "web/src/ui/Finance.tsx", "web/src/ui/Menu.tsx",
    "web/src/ui/Panel.tsx", "web/src/ui/Select.tsx", "web/src/ui/Tabs.tsx",
    "web/src/ui/Toast.tsx", "web/src/ui/Tooltip.tsx", "web/src/ui/ui.css",
    "web/src/ui-gallery.tsx", "web/ui.html",
  ];
  for (const file of files) assert.ok(fs.existsSync(path.join(root, file)), `缺少 ${file}`);
});

test("gallery 不进入生产入口", () => {
  const main = read("web/src/main.tsx");
  const app = read("web/src/App.tsx");
  assert.doesNotMatch(main, /ui-gallery|ui\/Button|ui\/Finance/);
  assert.doesNotMatch(app, /ui-gallery/);
  assert.match(read("web/vite.config.ts"), /ui:\s*"ui\.html"/);
});

test("UI kit CSS 只用 semantic token，不写颜色字面量", () => {
  const css = read("web/src/ui/ui.css");
  const body = css.replace(/\/\*[\s\S]*?\*\//g, "");
  assert.doesNotMatch(body, /#[0-9a-fA-F]{3,8}\b/, "ui.css 出现十六进制颜色");
  assert.doesNotMatch(body, /\b(rgb|rgba|hsl|hsla)\(/, "ui.css 出现颜色函数");
  assert.match(body, /var\(--control-sm\)/);
  assert.match(body, /var\(--z-modal\)/);
});

test("纯函数格式化与金融缺失值约定", () => {
  const format = read("web/src/format.ts");
  assert.match(format, /—/);
  assert.match(format, /Number\.isFinite/);
  const finance = read("web/src/ui/Finance.tsx");
  assert.match(finance, /stale/);
  assert.match(finance, /MarketStatus/);
  assert.match(finance, /DataFreshness/);
});

test("gallery 复用生产字体基础并显式继承主题", () => {
  const gallery = read("web/src/ui-gallery.tsx");
  const html = read("web/ui.html");
  assert.match(gallery, /import "\.\/styles\.css"/, "Gallery 必须加载生产基础样式");
  assert.match(html, /finpulse_theme_v2/, "Gallery 首屏必须读取主题键");
  assert.match(gallery, /dataset\.theme === "light"/);
  const harness = read("web/scripts/ui-harness.cjs");
  assert.match(harness, /\/ui\.html/);
  assert.doesNotMatch(harness, /\/gallery\.html/);
  assert.match(harness, /\.gallery/);
  assert.match(harness, /buttonFontSize/);
  assert.match(harness, /dataset\.theme === expected/);
  assert.match(harness, /pageerror/);
});

test("设置页已接入共享 Dialog/Button/Segmented/Select", () => {
  const app = read("web/src/App.tsx");
  assert.match(app, /from "\.\/ui\/Dialog"/);
  assert.match(app, /from "\.\/ui\/Button"/);
  assert.match(app, /from "\.\/ui\/Tabs"/);
  assert.match(app, /from "\.\/ui\/Select"/);
  assert.match(app, /<Dialog open=\{open\}/);
  assert.match(app, /className="fp-settings"/);
  assert.match(read("web/src/ui/ui.css"), /\.fp-settings\s*\{/);
});

test("主工具栏已接入 Segmented", () => {
  const app = read("web/src/App.tsx");
  assert.match(app, /<Segmented aria-label="工作模式"/);
  assert.match(app, /<Segmented aria-label="多图布局"/);
  assert.match(app, /<Segmented aria-label="四图联动周期"/);
  assert.match(app, /className="workspace-mode"/);
  assert.match(app, /className="layout-presets"/);
  assert.match(app, /className="toolbar-periods"/);
});

test("主界面接入 Toast / Price / ChangePercent / Menu 与命名布局", () => {
  const main = read("web/src/main.tsx");
  const chart = read("web/src/Chart.tsx");
  const app = read("web/src/App.tsx");
  assert.match(main, /<UiProvider>/);
  assert.match(chart, /import \{ ChangePercent, Price \} from "\.\/ui\/Finance"/);
  assert.match(chart, /toast\(\{ title: "图表已导出"/);
  assert.match(chart, /<Price value=\{tick\?\.price\}/);
  assert.match(chart, /<ChangePercent value=\{tick\?\.change_pct\}/);
  assert.match(app, /import \{ Menu \} from "\.\/ui\/Menu"/);
  // 布局入口 2026-12-12：模式与预设用 Segmented；布局复位入口已按用户要求删除，
  // 这里只锁"存在布局与模式的入口"，不锁具体位置。
  assert.match(app, /aria-label="多图布局"/);
  assert.match(app, /aria-label="多图布局"/);
  assert.match(app, /aria-label="工作模式"/);
  // 「恢复默认布局」已按用户要求移除（2026-12-12），不再要求该函数存在。
  assert.doesNotMatch(app, /const resetWorkspace/);
});

test("数据表功能已移除（2026-12-12 用户要求）", () => {
  const app = read("web/src/App.tsx");
  // 组件、菜单项、状态与挂载点都要清干净，避免留死代码 / 残留依赖入口。
  assert.equal(fs.existsSync(path.join(root, "web/src/components/DataStudio.tsx")), false);
  assert.doesNotMatch(app, /DataStudio/);
  assert.doesNotMatch(app, /dataStudioOpen/);
  assert.doesNotMatch(app, /数据表/);
});

test("顶栏工具直接可见（不再收进「更多」菜单）", () => {
  // 2026-12-12 用户要求：把「更多」里的项摊平成顶栏按钮，并删掉「恢复默认布局」。
  const app = read("web/src/App.tsx");
  assert.doesNotMatch(app, /更多<\/Button>/, "不应再有「更多」菜单");
  assert.doesNotMatch(app, /重置布局|恢复默认布局|resetWorkspace/);
  for (const label of ["扫描器", "日历", "设置"]) {
    assert.match(app, new RegExp(label), `顶栏缺少 ${label} 按钮`);
  }
});

test("Chart 指标/OMS 菜单与其他页面 Select 接入", () => {
  const chart = read("web/src/Chart.tsx");
  const alert = read("web/src/AlertModal.tsx");
  const health = read("web/src/components/KlineHealthModal.tsx");
  assert.match(chart, /import \{ Menu \} from "\.\/ui\/Menu"/);
  assert.match(chart, /className="chart-oms-trigger"/);
  assert.doesNotMatch(chart, /chart-oms-menu/);
  assert.doesNotMatch(chart, /chart-indicators/);
  assert.match(alert, /import \{ Select \} from "\.\/ui\/Select"/);
  assert.doesNotMatch(alert, /<select/);
  assert.match(health, /import \{ Select \} from "\.\.\/ui\/Select"/);
  assert.doesNotMatch(health, /<select/);
});

test("Markets 页：自选 ∪ 全市场头部 20", () => {
  const page = read("web/src/components/MarketsPage.tsx");
  const app = read("web/src/App.tsx");
  // 口径（用户 2026-12-12 定）：自选 + 全市场头部 20，不是 5580 只全塞
  assert.match(page, /自选 \+ 全市场头部 20/);
  assert.match(page, /limit=20/);
  // 同一品种多来源必须归并（BTCUSDT / BTC-USD / BTC.PERP 视为一个）
  assert.match(page, /function baseCode/);
  assert.match(page, /baseCode\(row\.symbol\)/);
  // 分组与布局：行业/板块 + 自绘 squarify（不依赖图表库）
  assert.match(page, /groupForMarket\(/);
  assert.match(page, /from "\.\.\/marketsTreemap"/);
  assert.doesNotMatch(page, /echarts/, "热力图不得依赖 ECharts");
  assert.match(page, /fiaapColor/);
  assert.match(app, /mode === "markets"/);
});

test("点标的要同步下单品种（图表与交易不能错配）", () => {
  // 2026-12-12 实测：点自选行只切了图，下单面板还停在旧标的，容易下错单。
  const app = read("web/src/App.tsx");
  const dock = read("web/src/components/trading/TradingWorkspace.tsx");
  const store = read("web/src/store.ts");
  // 点击入口统一在 openCard：它必须把标的写进 store
  assert.match(app, /setTradingSymbol\(picked\.symbol\)/);
  // 面板订阅 store 变化（关闭「联动」时不跟随）
  assert.match(dock, /useApp\(\(st\) => st\.tradingDockSymbol\)/);
  assert.match(dock, /if \(!prefs\.linkChart \|\| !dockSymbol\) return;/);
  // 不可交易的品种绝不能塞进下单面板：同步前必须过可交易探测
  // 解析要按「代码 → 标的名」两个候选探盘口：FP 用币安 ticker(ANTUSDT)，
  // OKX 的 base 是全名(ANTHROPIC-USDT-SWAP)，只按代码永远匹配不上。
  assert.match(dock, /const resolveTradableSymbol = async/);
  assert.match(dock, /normalizeSymbol\(item\.label, exchange\)/);
  // 交易所模拟盘的市场表比实盘小，提示必须区分"沙箱没有"和"合约不存在"
  assert.match(dock, /模拟盘未提供该合约/);
  assert.match(dock, /切到模拟账户/);
  assert.match(dock, /下单品种保持不变/);
  // store 的 setter 要带自增序号，否则同标的二次点击订阅方收不到通知
  assert.match(store, /setTradingSymbol: \(tradingDockSymbol\) => set\(\(s\) => \(\{/);
  assert.match(store, /tradingSymbolSeq: \(s\.tradingSymbolSeq \|\| 0\) \+ 1/);
});
