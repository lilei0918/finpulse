/**
 * CI 门禁：所有主题的语义文本色在面板背景上必须满足 WCAG AA（>=4.5:1）。
 * 防止主题色调整时把 dim / muted / 状态色调回不可读的灰阶。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const themesCss = fs.readFileSync(path.join(root, "web/src/theme/themes.css"), "utf8");
const tokensCss = fs.readFileSync(path.join(root, "web/src/theme/tokens.css"), "utf8");

function relativeLuminance(hex) {
  const h = hex.replace("#", "");
  const channels = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
  const linear = channels.map((c) =>
    c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4),
  );
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

function contrastRatio(a, b) {
  const [hi, lo] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

function parseBlocks(css) {
  const blocks = {};
  const re = /html\[data-theme="([^"]+)"\]\s*\{([^}]+)\}/g;
  let match;
  while ((match = re.exec(css)) !== null) {
    const vars = {};
    for (const [, key, value] of match[2].matchAll(/(--[a-z0-9-]+):\s*([^;]+);/g)) {
      vars[key] = value.trim();
    }
    blocks[match[1]] = { ...(blocks[match[1]] || {}), ...vars };
  }
  return blocks;
}

const tokens = {};
{
  const rootMatch = tokensCss.match(/:root\s*\{([^}]+)\}/);
  const vars = {};
  if (rootMatch) {
    for (const [, key, value] of rootMatch[1].matchAll(/(--[a-z0-9-]+):\s*([^;]+);/g)) {
      vars[key] = value.trim();
    }
  }
  tokens[":root"] = vars;
}
const themes = parseBlocks(themesCss);
const AA = 4.5;

function resolve(token, vars) {
  const value = vars[token];
  if (!value) return null;
  const ref = value.match(/^var\((--[a-z0-9-]+)\)$/);
  if (!ref) return value;
  return resolve(ref[1], vars) || resolve(ref[1], tokens[":root"] || {});
}

test("主题集合固定（新增需同步文档）", () => {
  // 2026-12-12：新增 fiapp-dark 作为默认主题（参考站实测色），旧的 dark/light 保留可切。
  assert.deepEqual(Object.keys(themes).sort(), ["dark", "fiapp-dark", "fiapp-light", "light"]);
});

for (const [name, vars] of Object.entries(themes)) {
  test(`主题 ${name} 的语义文本色满足 WCAG AA`, () => {
    const panel = resolve("--panel", vars);
    assert.ok(panel && /^#[0-9a-f]{6}$/i.test(panel), `${name}: 面板色无效`);
    const checks = ["--dim", "--muted", "--text-2", "--status-ok", "--status-error"];
    for (const token of checks) {
      const value = resolve(token, vars);
      assert.ok(value && /^#[0-9a-f]{6}$/i.test(value), `${name}: ${token} 未解析到有效色值 (${value})`);
      const ratio = contrastRatio(value, panel);
      assert.ok(
        ratio >= AA,
        `${name}: ${token} (${value}) 对比度 ${ratio.toFixed(2)}:1 低于 AA 门槛 ${AA}:1`,
      );
    }
  });
}

test("买卖按钮文字令牌 --on-price 与主题涨跌色对比度达标", () => {
  // --on-price 必须**按主题解析**：不存在一个颜色同时压得住明暗两套涨跌底
  // （近黑字在浅色红底只有 4.25:1，白字在暗色绿底只有 2.54:1）。
  assert.ok(resolve("--on-price", tokens[":root"] || {}), "--on-price 必须有 :root 兜底");
  for (const [name, vars] of Object.entries(themes)) {
    const onPrice = resolve("--on-price", vars) || resolve("--on-price", tokens[":root"] || {});
    assert.ok(onPrice, `${name}: --on-price 必须可解析`);
    for (const token of ["--price-up", "--price-down"]) {
      const value = resolve(token, vars);
      const ratio = contrastRatio(onPrice, value);
      assert.ok(
        ratio >= AA,
        `${name}: ${token} 背景上的按钮文字对比度 ${ratio.toFixed(2)}:1 低于 ${AA}:1`,
      );
    }
  }
});
