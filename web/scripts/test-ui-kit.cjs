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
  // 布局入口 2026-12-12 合并：模式与预设用 Segmented，只留"恢复默认布局"在顶栏更多菜单，
  // 避免三处重复的「四图/单图/分析」入口。这里只锁能力可达，不锁位置。
  assert.match(app, /恢复默认布局/);
  assert.match(app, /aria-label="多图布局"/);
  assert.match(app, /aria-label="工作模式"/);
  assert.match(app, /const resetWorkspace = useCallback/);
});

test("数据表功能已移除（2026-12-12 用户要求）", () => {
  const app = read("web/src/App.tsx");
  // 组件、菜单项、状态与挂载点都要清干净，避免留死代码 / 残留依赖入口。
  assert.equal(fs.existsSync(path.join(root, "web/src/components/DataStudio.tsx")), false);
  assert.doesNotMatch(app, /DataStudio/);
  assert.doesNotMatch(app, /dataStudioOpen/);
  assert.doesNotMatch(app, /数据表/);
});

test("顶栏工具已收进共享 Menu", () => {
  const app = read("web/src/App.tsx");
  assert.match(app, /<Menu trigger=\{<Button size="xs">更多<\/Button>\}/);
  for (const label of ["扫描器", "Google 日历", "设置"]) {
    assert.match(app, new RegExp(label));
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

test("Markets 页：口径、行业分组、Fiapp 色阶", () => {
  const page = read("web/src/components/MarketsPage.tsx");
  const app = read("web/src/App.tsx");
  // 数据来自 FP 覆盖标的，不得包装成全市场
  assert.match(page, /非全市场/);
  // 分组必须是行业，不是市场（市场是顶部切换）
  assert.match(page, /industryOf\(/);
  assert.match(page, /MARKETS/);
  // 面积权重：sqrt(成交额)；布局：自绘 squarify（不依赖图表库）
  assert.match(page, /Math\.sqrt\(Math\.max\(r\.turnover, 1\)\)/);
  assert.match(page, /from "\.\.\/marketsTreemap"/);
  assert.doesNotMatch(page, /echarts/, "热力图不得再依赖 ECharts");
  // 色阶走 Fiapp 实测模型（oklab + ±3% 截断）
  assert.match(page, /fiaapColor/);
  assert.match(app, /mode === "markets"/);
});
