/** 静态校验：动效关闭开关、闪烁时长与 CSS 伪元素动画载体保持一致。 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const app = fs.readFileSync(path.join(root, "web/src/App.tsx"), "utf8");
const css = fs.readFileSync(path.join(root, "web/src/styles.css"), "utf8");
const design = fs.readFileSync(path.join(root, "docs/UI_DESIGN.md"), "utf8");

const effects = app.match(/useEffect\(\(\) => \{[\s\S]*?\}, \[[^\]]+\]\);/g) || [];
const flashEffects = effects.filter((effect) => effect.includes("flash-up"));

test("三处价格闪烁 effect 都响应 motion 开关", () => {
  assert.equal(flashEffects.length, 3, "应保留三处价格闪烁 effect（卡片、列表行、现货胶囊）");
  for (const effect of flashEffects) {
    assert.match(
      effect,
      /\}, \[(?:price|tick\?\.price), (?:offline|stale), motion\]\);/,
      "effect 依赖数组必须包含 motion",
    );
    assert.match(
      effect,
      /if \(!motion\) \{\s*el\.classList\.remove\("flash-up", "flash-down"\);\s*return;\s*\}/,
      "关闭动效时必须立即移除正在播放的 flash class",
    );
  }
});

test("关闭动效的选择器覆盖动画载体 ::before", () => {
  assert.match(
    css,
    /html\[data-motion="off"\] \.wl-price::before, html\[data-motion="off"\] \.price::before, html\[data-motion="off"\] \.spot-pill \.spot-price::before \{ animation: none !important; \}/,
  );
  assert.match(css, /@media \(prefers-reduced-motion: reduce\)/, "系统级降级规则必须保留");
});

test("JS 与 CSS 闪烁时长一致且落在规范 180–250ms", () => {
  for (const effect of flashEffects) {
    const match = effect.match(/setTimeout\([^,]+,\s*(\d+)\)/);
    assert.ok(match, "闪烁 effect 必须有明确的定时器时长");
    const ms = Number(match[1]);
    assert.ok(ms >= 180 && ms <= 250, `闪烁时长 ${ms}ms 超出 UI_DESIGN 规范`);
  }
  const durations = [...css.matchAll(/animation:\s*tickFlash(?:Up|Down)\s+(\d*\.?\d+)s/g)]
    .map((match) => Number(match[1]) * 1000);
  assert.equal(durations.length, 4, "CSS 应有四条闪烁动画（卡片/列表/现货各 up/down）");
  for (const ms of durations) {
    assert.ok(ms >= 180 && ms <= 250, `CSS 闪烁时长 ${ms}ms 超出 UI_DESIGN 规范`);
  }
  assert.match(design, /180[–-]250ms/, "UI_DESIGN.md 规范应保留");
});
