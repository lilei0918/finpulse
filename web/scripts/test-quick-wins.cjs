/**
 * P0 快赢门禁：内联图例、区间预设、收盘倒计时、图表设置、周期补齐、旗标、详情卡。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const read = (p) => fs.readFileSync(path.join(root, p), "utf8");
const chart = read("web/src/Chart.tsx");
const css = read("web/src/styles.css");
const app = read("web/src/App.tsx");
const prefs = read("web/src/prefs.ts");

test("周期列表与后端能力一致", () => {
  for (const interval of ["30m", "2h", "6h", "12h", "3d"]) {
    assert.match(chart, new RegExp(`"${interval}"`), `Chart.tsx 缺少 ${interval}`);
    assert.match(prefs, new RegExp(`"${interval}"`), `prefs 兼容列表缺少 ${interval}`);
  }
  assert.match(chart, /const INTERVALS = \[[^\]]*"30m"/);
});

test("每张图独立的 9 个快捷周期", () => {
  assert.match(chart, /QUICK_INTERVALS = \["1m", "3m", "15m", "1h", "4h", "8h", "1d", "1w", "1M"\]/);
  assert.match(chart, /className="chart-periods"/);
  assert.match(app, /changeChartInterval/);
  assert.match(app, /onIntervalChange=/);
  assert.match(app, /toolbar-periods/);
  assert.match(app, /QUICK_INTERVALS\.map/);
  // 顶部选择四图联动：changeInterval 必须同时写 chartInterval 与四个 slot
  assert.match(app, /const changeInterval = \(value: string\) => \{\s*setSlotPeriods\(Array\(4\)\.fill\(value\)\);/);
  // 图内只改本图，不得调用整组 setSlotPeriods(Array(4)...)
  assert.match(app, /const changeChartInterval = \(index: number, value: string\) => \{\s*setSlotPeriods\(prev => prev\.map\(/);
  assert.doesNotMatch(app, /周期联动/);
  // 四图默认联动，不再留「图表布局」下拉；单图靠分析模式/双击切换。
  assert.doesNotMatch(app, /aria-label="图表布局"/);
  assert.match(css, /\.chart-periods \{/);
});

test("图上图例 / 收盘倒计时 / 区间预设", () => {
  assert.match(chart, /className="chart-legend"/);
  // 需求变更（2026-12-11）：倒计时不再放头部，改为贴在右侧现价虚线标签下方，
  // 且不再显示「收盘」二字。断言跟着改成新结构。
  assert.match(chart, /function countdownText/);
  // 倒计时是带涨跌色的模板字符串 className，这里只要求有这个类名
  // 2026-12-11 改版：倒计时不再跟随涨跌色（那样像第二个价格标签），
  // 改成中性附注；断言改为固定类名，并禁止回到 cd-up/cd-down。
  assert.match(chart, /className="chart-cd"/);
  assert.doesNotMatch(chart, /cd-up|cd-down/);
  assert.doesNotMatch(chart, /<i>收盘<\/i>/);
  // 2026-12-11：卡片底部的区间条（1D 5D 1M…）已移除。
  // 它与上方周期条功能重叠，四图时白占一行高度、把 K 线挤扁。
  assert.doesNotMatch(chart, /chart-ranges/);
  assert.match(chart, /RANGE_KEYS/);
  assert.match(css, /\.chart-legend \{/);
  assert.doesNotMatch(css, /\.chart-ranges \{/);
  assert.match(css, /\.qh-countdown/);
});

test("图表设置可持久化开关", () => {
  const prefsModule = read("web/src/chartPrefs.ts");
  assert.match(prefsModule, /legend: true/);
  assert.match(prefsModule, /countdown: true/);
  assert.match(prefsModule, /rangePresets: false/);
  assert.match(app, /useChartPrefs\(\)/);
  assert.match(app, /setChartPrefs\(\{ legend:/);
});

test("5 色旗标与过滤、标的详情卡", () => {
  const flags = read("web/src/flags.ts");
  assert.equal((flags.match(/id: "(red|blue|green|orange|purple)"/g) || []).length, 5);
  assert.match(app, /FlagButton/);
  assert.match(app, /flagFilter/);
  assert.match(app, /SymbolDetails/);
  assert.match(css, /\.flag-btn/);
  assert.match(css, /\.symbol-details/);
});
