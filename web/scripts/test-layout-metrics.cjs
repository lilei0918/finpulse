/**
 * 布局度量门禁：把 DESIGN.md 里「不能随手改」的数字与取值集合钉住。
 * 没有浏览器截图的环境下，这是防止视觉悄悄漂移的最低成本手段。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const styles = fs.readFileSync(path.join(root, "web/src/styles.css"), "utf8");
const tokens = fs.readFileSync(path.join(root, "web/src/theme/tokens.css"), "utf8");
const density = fs.readFileSync(path.join(root, "web/src/theme/density.css"), "utf8");
const app = fs.readFileSync(path.join(root, "web/src/App.tsx"), "utf8");

const RADIUS_ALLOWED = new Set([
  "var(--radius-xs)",
  "var(--radius-sm)",
  "var(--radius-md)",
  "var(--radius-lg)",
  "50%",
  "999px",
  "0",
]);

test("圆角只允许四档 token 与圆形/胶囊语义值", () => {
  const values = [...styles.matchAll(/border(?:-(?:top|right|bottom|left))?-radius:\s*([^;]+);/g)]
    .map((m) => m[1].trim());
  assert.ok(values.length > 100, "样式表应有足量圆角声明");
  for (const value of values) {
    assert.ok(RADIUS_ALLOWED.has(value), `圆角 ${value} 不在允许集合内，应改用 --radius-* token`);
  }
  // --radius 兼容别名不得复活
  assert.doesNotMatch(styles, /var\(--radius\)[^-\w]/, "--radius 别名已收敛到 --radius-md");
});

test("字号只来自 type scale", () => {
  const values = [...styles.matchAll(/font-size:\s*([^;]+);/g)].map((m) => m[1].trim());
  assert.ok(values.length > 150, "样式表应有足量字号声明");
  for (const value of values) {
    assert.match(value, /^(var\(--text-[a-z0-9]+\)|inherit)$/, `字号 ${value} 不在 type scale 内`);
  }
  assert.match(tokens, /--text-2xs:\s*calc\(9px \* var\(--font-scale\)\)/);
});

test("断点集合固定，不随手新增", () => {
  const breakpoints = [...new Set(
    [...styles.matchAll(/@media \(max-width:\s*(\d+)px\)/g)].map((m) => Number(m[1])),
  )].sort((a, b) => a - b);
  const expected = [560, 640, 720, 760, 850, 900, 960, 1024, 1100, 1399];
  assert.deepEqual(breakpoints, expected, "断点集合变化必须在 DESIGN.md §6.2 同步登记");
});

test("行高与面板留白锁在 DESIGN.md 的数值上", () => {
  // 行情列表
  assert.match(styles, /\.quote-list \.wl-row \{ height: 34px; \}/);
  assert.match(styles, /\.quote-list \.wl-cols \{ height: 25px; \}/);
  // 密度变量：默认行 34px、紧凑行 28px
  assert.match(density, /--density-row: 34px;/);
  assert.match(density, /--density-row-compact: 28px;/);
  // 卡片
  assert.match(styles, /\.card \{[^}]*min-height: 82px;/);
  assert.match(styles, /\.card \{[^}]*padding: 7px 8px;/);
  // 图头
  assert.match(styles, /\.quote-head \{[^}]*padding: 4px 8px 2px;/);
  // 顶栏：默认 38px，窄屏两行 60px
  assert.match(styles, /\.topbar \{[^}]*height: 38px;/);
  assert.match(styles, /\.topbar \{[^}]*height: 60px;/);
});

test("弹层与卡片的圆角层级固定", () => {
  assert.match(styles, /\.modal-panel, \.health-modal \{[^}]*border-radius: var\(--radius-lg\);/);
  assert.match(styles, /\.card \{[^}]*border-radius: var\(--radius-md\);/);
});

test("阴影只给浮层", () => {
  const shadowDecls = [...styles.matchAll(/box-shadow:\s*([^;]+);/g)].map((m) => m[1].trim());
  for (const value of shadowDecls) {
    // 允许：浮层阴影 token、inset 描边、0 0 Npx 状态点光晕；不允许面板级投影。
    assert.ok(
      value === "none" || /var\(--shadow-(popover|modal)\)/.test(value) || /^inset /.test(value) || /^0 0 /.test(value),
      `静态面板不得用投影：${value}`,
    );
  }
});

test("列表 24h 列只放数值，扩展时段不得再撑宽固定列", () => {
  // 旧实现把「盘后 133.63 -3.73% · 12-04」塞进 24h 单元格，靠 max-content 把
  // minmax(84px, auto) 轨道逐行撑到不同宽度，行与表头列位置漂移。
  assert.doesNotMatch(styles, /\.wl-ext/, "wl-ext 已移除，扩展时段改用 .quote-ext 放在符号列");
  assert.match(styles, /\.quote-list \.quote-ext \{/, "应有列表专用 .quote-ext 样式");
  assert.match(styles, /\.quote-sub \{/, "符号列第二行应有 .quote-sub 容器");

  const cell = app.match(/className=\{`wl-pct wl-pct-24h[\s\S]*?<\/div>/);
  assert.ok(cell, "应能定位 24h 单元格代码块");
  assert.doesNotMatch(cell[0], /wl-ext|quote-ext/, "24h 单元格只允许一个数值，不得包含扩展时段节点");
  assert.match(cell[0], /fmtPct\(pct\)/, "24h 单元格仍应显示 24h 涨跌幅");

  const symbol = app.match(/<div className="quote-symbol">[\s\S]*?<\/div>\s*<span ref=\{priceRef\}/);
  assert.ok(symbol, "应能定位符号列代码块");
  assert.match(symbol[0], /className="quote-sub"/, "扩展时段应位于符号列第二行的 .quote-sub 内");
  assert.match(symbol[0], /quote-ext/, "符号列第二行应渲染 .quote-ext");
});

test("卡片扩展行不撑宽，紧凑卡片隐藏", () => {
  assert.match(styles, /\.card-ext \{[^}]*min-width: 0;/, "card-ext 必须允许收缩");
  assert.match(styles, /\.card-ext \.ext-line \{[^}]*min-width: 0;/, "ext-line 必须可截断");
  assert.match(styles, /\.card-ext \.ext-rel \{[^}]*flex: none;/, "ext-rel 不得被压缩");
  assert.match(styles, /\.card\.compact \.card-ext \{ display: none; \}/, "紧凑卡片必须隐藏扩展行");
});
