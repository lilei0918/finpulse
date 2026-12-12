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
  for (const label of ["四图监控", "单图", "研究 / 分析", "热力总览", "恢复默认布局"]) {
    assert.match(app, new RegExp(label.replace("/", "\\/")));
  }
  assert.match(app, /const resetWorkspace = useCallback/);
});

test("Data Studio 按需加载 Table/ECharts", () => {
  const app = read("web/src/App.tsx");
  const studio = read("web/src/components/DataStudio.tsx");
  assert.match(app, /lazy\(\(\) => import\("\.\/components\/DataStudio"\)/);
  assert.doesNotMatch(app, /^import .*components\/DataStudio/m);
  assert.match(studio, /@tanstack\/react-table/);
  assert.match(studio, /from "echarts\/core"/);
  assert.match(studio, /new ResizeObserver/);
  assert.match(studio, /chart\.dispose\(\)/);
  assert.match(studio, /chart\.setOption/);
  assert.match(studio, /暂无自选行情/);
  assert.match(studio, /const COLUMNS/);
});

test("顶栏工具已收进共享 Menu", () => {
  const app = read("web/src/App.tsx");
  assert.match(app, /<Menu trigger=\{<Button size="xs">更多<\/Button>\}/);
  for (const label of ["扫描器", "Google 日历", "数据表", "设置"]) {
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
