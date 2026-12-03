/**
 * 图卡顶部静态校验：报价头分组、四图/单图行策略、状态行不折行、次要指标分档展示。
 * 防止九类元素重新平铺回一个 flex-wrap 行导致 K 线图顶部拥挤。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const chartSource = fs.readFileSync(path.join(root, "web/src/Chart.tsx"), "utf8");
const cssSource = fs.readFileSync(path.join(root, "web/src/styles.css"), "utf8");

test("报价头拆分为主信息 / 状态 / 操作三组", () => {
  for (const cls of ["qh-main", "qh-id", "qh-price", "qh-actions", "qh-sub"]) {
    assert.match(chartSource, new RegExp(`className="${cls}"`), `Chart.tsx 应包含 ${cls}`);
    assert.match(cssSource, new RegExp(`\\.${cls}[ {]`), `CSS 应定义 .${cls}`);
  }
  assert.doesNotMatch(chartSource, /className="quote-head"[\s\S]{0,120}<strong className="chart-sym"/, "不能再把报价元素直接平铺在 quote-head 下");
});

test("四图与单图统一两行，状态行不折行", () => {
  assert.match(cssSource, /\.qh-main \{ order: 1;/);
  assert.match(cssSource, /\.qh-actions \{ order: 2;/);
  assert.match(cssSource, /\.qh-sub \{ order: 3; flex: 1 0 100%;/);
  assert.match(cssSource, /\.qh-sub \{[^}]*display: flex;[^}]*white-space: nowrap;/);
  // 单图不再单独把状态行折成第三行：两种布局都是两行封顶。
  assert.doesNotMatch(cssSource, /\.single-chart \.quote-head \.qh-meta/);
});

test("状态行承载上下文，次要指标按布局分档展示", () => {
  assert.match(cssSource, /\.chart-grid:not\(\.single-chart\) \.chart-metric/);
  assert.equal((chartSource.match(/chart-metric/g) || []).length, 4, "RVOL/ATR/Funding/Premium 四项应标记 chart-metric");
  assert.match(cssSource, /\.chart-note \{[^}]*max-width: min\(360px, 45vw\);/);
  assert.doesNotMatch(cssSource, /\.chart-status \{/, "旧的三行状态栏样式应已删除");
});

test("报价头与雷达条已收紧，为 K 线让出空间", () => {
  assert.match(cssSource, /\.quote-head \{[^}]*padding: 4px 8px 2px;/);
  assert.match(cssSource, /\.radar-cell \{[^}]*padding: 5px 9px;/);
  assert.match(cssSource, /\.chart-controls \{ padding: 2px;/);
  assert.match(cssSource, /grid-template-rows: minmax\(0, 1fr\) minmax\(0, 1fr\); gap: 6px;/);
});

test("原有交互入口全部保留", () => {
  for (const token of ["chart-trade-btns", "chart-menu-buttons", "judge-btn", "quote-premium", "market-state", "quote-source"]) {
    assert.match(chartSource, new RegExp(token), `不应丢失 ${token}`);
  }
  assert.match(chartSource, /aria-label="买入"/);
  assert.match(chartSource, /aria-label="卖出"/);
});
