/**
 * Design System 静态门禁：锁定 DESIGN.md 的硬约束。
 * - 禁止装饰性渐变与玻璃拟态
 * - 禁止低于 9px 的字号
 * - 禁止大圆角
 * - 圆角 / 数字排版 / 焦点环必须走 token
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const styles = fs.readFileSync(path.join(root, "web/src/styles.css"), "utf8");
const tokens = fs.readFileSync(path.join(root, "web/src/theme/tokens.css"), "utf8");
const themes = fs.readFileSync(path.join(root, "web/src/theme/themes.css"), "utf8");

test("禁止装饰性渐变与玻璃拟态", () => {
  assert.doesNotMatch(styles, /backdrop-filter/i, "styles.css 不得使用 backdrop-filter");
  assert.doesNotMatch(styles, /(linear|radial|conic)-gradient\(/i, "styles.css 不得使用装饰性渐变");
});

test("字号不得低于 9px", () => {
  assert.doesNotMatch(styles, /font-size:\s*(?:[0-8](?:\.\d+)?)px/, "不得出现 8px 及以下字号");
  assert.doesNotMatch(styles, /font-size:\s*8\.5px/, "不得出现 8.5px 字号");
  assert.match(tokens, /--text-2xs:\s*calc\(10px \* var\(--font-scale\)\)/);
});

test("禁止大圆角，圆角层级由 token 提供", () => {
  assert.doesNotMatch(styles, /border-radius:\s*(?:10|11|12|14|16|18|20|24)px/);
  assert.match(tokens, /--radius-xs:\s*2px/);
  assert.match(tokens, /--radius-sm:\s*4px/);
  assert.match(tokens, /--radius-md:\s*6px/);
  assert.match(tokens, /--radius-lg:\s*8px/);
});

test("数字排版统一使用 tabular-nums 与 tnum 特性", () => {
  assert.match(tokens, /--numeric-features:\s*"tnum" 1, "lnum" 1/);
  assert.match(styles, /font-feature-settings:\s*var\(--numeric-features\)/);
});

test("焦点环统一 2px 且偏移 1px", () => {
  assert.match(styles, /:focus-visible \{ outline: 2px solid var\(--focus-ring\); outline-offset: 1px; \}/);
});

test("首屏兜底主题与默认 tradingview 一致", () => {
  assert.match(styles, /:root \{[^}]*--bg: #131722;/s);
  assert.match(styles, /:root \{[^}]*--panel: #1e222d;/s);
});

test("选中态统一使用 accent，不混用 blue", () => {
  assert.match(styles, /\.quote-list \.wl-row\.selected \{[^}]*var\(--accent\)/);
  assert.doesNotMatch(styles, /\.quote-list \.wl-row\.selected \{[^}]*var\(--blue\)/);
});

test("半透明色统一用 color-mix，不再维护 *-rgb 三元组", () => {
  assert.doesNotMatch(styles, /rgba\(\s*var\(--[\w-]+-rgb\)/, "styles.css 不得再用 rgba(var(--*-rgb)) 形式");
  assert.doesNotMatch(themes, /--[\w-]+-rgb:/, "themes.css 不再定义 *-rgb 三元组");
});

test("离线卡片不整体灰滤镜", () => {
  assert.doesNotMatch(styles, /filter:\s*grayscale\(/, "离线/休市状态不得用 grayscale 糊掉整卡");
  assert.match(styles, /\.card\.offline \{[^}]*opacity: \.82;/);
});
