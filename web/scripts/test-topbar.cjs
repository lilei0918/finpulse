/**
 * 顶栏结构静态校验：38px 紧凑布局、单一状态入口、操作标签与可达性、响应式收起策略。
 * 约束重构后的信息架构不再回退到多组重复状态指示与 hover-only 图标。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const headerSource = fs.readFileSync(path.join(root, "web/src/components/Header.tsx"), "utf8");
const cssSource = fs.readFileSync(path.join(root, "web/src/styles.css"), "utf8");
const densitySource = fs.readFileSync(path.join(root, "web/src/theme/density.css"), "utf8");

test("顶栏固定 38px 且密度令牌同步", () => {
  assert.match(cssSource, /\.topbar \{[^}]*height: 38px; flex: 0 0 38px;/);
  assert.match(densitySource, /--density-topbar: 38px;/);
});

test("四组状态指示合并为单一状态入口", () => {
  assert.match(headerSource, /<StatusHub \/>/);
  assert.match(headerSource, /className=\{`status-hub-btn \$\{level\}`\}/);
  assert.match(headerSource, /aria-controls="status-hub-panel"/);
  for (const legacy of ["binance-links", "source-switch", "health-badge", "bl-item", "hb-dot"]) {
    assert.doesNotMatch(headerSource, new RegExp(legacy), `不应再使用 ${legacy}`);
  }
});

test("状态面板适配 V2 引擎、实时链路与健康入口", () => {
  assert.match(headerSource, /CORE_SOURCES/);
  assert.match(headerSource, /marketData/);
  assert.match(headerSource, /V2 指标同步/);
  assert.match(headerSource, /Cryptofeed 实时/);
  assert.match(headerSource, /历史巡检/);
  assert.match(headerSource, /status-engine/);
  assert.doesNotMatch(headerSource, /OKX 备用/);
  assert.doesNotMatch(headerSource, /<ModeRow \/>/);
  assert.match(headerSource, /setHealthOpen\(true\)/);
  assert.match(headerSource, /status-health-link/);
});

test("时钟收敛为主时钟，其他时区在浮层中展示", () => {
  assert.match(headerSource, /<div className="clock-row">/);
  assert.equal((headerSource.match(/className="clock"/g) || []).length, 0, "不应再有多个独立时钟");
  assert.match(headerSource, /CLOCKS\.map/);
  assert.match(cssSource, /\.clock-row:hover \.clock-panel, \.clock-row:focus-within \.clock-panel/);
});

test("交易/提醒带文字标签，主题只保留太阳/月亮图标", () => {
  const actionCount = (headerSource.match(/className=(?:"action-btn"|\{`action-btn)/g) || []).length;
  assert.equal(actionCount, 3);
  assert.match(headerSource, /<span>交易<\/span>/);
  assert.match(headerSource, /<span>提醒<\/span>/);
  assert.doesNotMatch(headerSource, /<span>主题<\/span>/, "右上角主题按钮只保留图标，不再显示文字");
  assert.match(headerSource, /theme === "light" \? <Moon size=\{14\} \/> : <Sun size=\{14\} \/>/, "主题按钮保留太阳/月亮图标");
  assert.equal((headerSource.match(/aria-label=/g) || []).length >= 6, true);
  assert.match(cssSource, /\.action-btn \{[^}]*min-width: 26px; height: 26px;/);
});

test("响应式只收起次要文字，状态点与图标常驻", () => {
  assert.match(cssSource, /@media \(max-width: 1024px\) \{\s*\.action-btn > span \{ display: none; \}/);
  assert.match(cssSource, /@media \(max-width: 760px\) \{\s*\.topbar \{[^}]*\}\s*\.brand-name, \.sh-label \{ display: none; \}/);
  assert.doesNotMatch(cssSource, /\.clock-row \{ display: none; \}/);
  assert.match(cssSource, /\.focus-mode \.live-news, \.focus-mode \.clock-row, \.focus-mode \.spot-ticker \{ display: none; \}/);
});

test("浮层可通过点击外部与 Esc 关闭，且尊重动效开关", () => {
  assert.match(headerSource, /function useDismiss/);
  assert.match(headerSource, /event\.key === "Escape"/);
  assert.match(headerSource, /!ref\.current\.contains\(event\.target as Node\)/);
  assert.match(cssSource, /html\[data-motion="off"\] \.sh-chevron \{ transition: none; \}/);
  assert.match(cssSource, /html\[data-motion="off"\] \.clock-panel \{ transition: none; \}/);
});
