/**
 * 其余界面静态校验：触控热区、删除语义、弹层复用、焦点可见、
 * 离线状态色、列表死规则清理与资讯栏窄屏可读性。
 * 防止本轮修复在后续改动中回退。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const css = fs.readFileSync(path.join(root, "web/src/styles.css"), "utf8");
const news = fs.readFileSync(path.join(root, "web/src/LiveNews.tsx"), "utf8");

test("触控热区伪元素 content 非空", () => {
  assert.doesNotMatch(css, /content:\s*;/);
  assert.match(css, /content:\s*"";\s*position: absolute; left: 50%; top: 50%;/);
  assert.match(css, /width: 24px; height: 24px; transform: translate\(-50%, -50%\);/);
});

test("删除类操作使用错误色而非成功色或涨跌色", () => {
  assert.match(css, /\.wl-remove:hover \{ color: var\(--status-error\);/);
  assert.match(css, /\.ind-chip-remove:hover \{ color: var\(--status-error\); \}/);
  assert.doesNotMatch(css, /\.wl-remove:hover[^\n]*status-ok/);
});

test("装饰性市场标签不随红涨绿涨翻转", () => {
  const rule = css.match(/\.tag\[data-tag="美股"\][^\n]*/)[0];
  assert.match(rule, /var\(--blue\)/);
  assert.doesNotMatch(rule, /--down|--up/);
});

test("输入控件聚焦时保留可见焦点环", () => {
  // 选择器成组时可能跨行，按「选择器 … { … }」整段匹配。
  for (const selector of [".search:focus", ".alert-form input:focus", ".td-form input:focus"]) {
    const esc = selector.replace(/[.*+?^$|()[\]\\]/g, "\\$&");
    const rule = css.match(new RegExp(`${esc}[^{]*\\{[^}]*\\}`));
    assert.ok(rule, `${selector} 缺少焦点样式`);
    assert.match(rule[0], /outline: 2px solid var\(--focus-ring\)/, `${selector} 必须补回焦点环`);
    assert.doesNotMatch(rule[0], /outline: none/, `${selector} 不得再取消轮廓`);
  }
});

test("三类弹层复用统一基础样式", () => {
  assert.match(css, /\.modal-panel, \.health-modal \{/);
  assert.doesNotMatch(css, /\n\.health-modal \{[^}]*box-shadow:/);
  assert.doesNotMatch(css, /\.trading-panel \{/, "已下线的旧交易弹层样式不得回归");
});

test("健康面板离线态使用错误色而非警告色", () => {
  assert.match(css, /\.health-error \{ color: var\(--status-error\); \}/);
  assert.match(css, /\.hs-dot\.down \{ background: var\(--status-error\); \}/);
  const sourceRule = css.match(/\.health-source\.down \{[^}]*\}/)[0];
  assert.match(sourceRule, /--status-error/);
  assert.doesNotMatch(sourceRule, /var\(--amber\)/);
});

test("报价列表旧 flex 列头规则已清理", () => {
  for (const legacy of ["c-sym", "c-name", "c-brief", "c-price", "c-pct", "c-act", "c-logo", "c-star"]) {
    assert.doesNotMatch(css, new RegExp(`\\.wl-cols \\.${legacy}\\b`), `残留旧列头规则 ${legacy}`);
  }
  assert.match(css, /\.quote-list \.wl-row\.selected \{[^}]*inset 2px 0 var\(--accent\)/);
});

test("资讯来源名可截断且提供完整提示", () => {
  assert.match(css, /\.ln-source \{ min-width: 0; margin-left: auto; overflow: hidden; text-overflow: ellipsis; \}/);
  assert.match(news, /className="ln-source" title=\{n\.source\?\.name \|\| undefined\}/);
  assert.match(css, /\.live-news-title \{[^}]*min-width: 0; overflow: hidden;/);
});

test("次要操作命中区不低于 24px", () => {
  assert.match(css, /\.tp-mini \{[\s\S]{0,80}min-height: 24px;/);
  assert.match(css, /\.ind-chips button \{[\s\S]{0,120}min-height: 24px;/);
  assert.match(css, /\.live-news-filter button \{[^}]*min-height: 20px;/);
});
