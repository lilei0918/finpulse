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
  "var(--radius-xl)",
  "var(--radius-xl)",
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
  assert.match(tokens, /--text-2xs:\s*calc\(10px \* var\(--font-scale\)\)/);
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
  assert.match(styles, /\.quote-list \.wl-row \{ height: var\(--density-row\); \}/);
  assert.match(styles, /\.quote-list \.wl-cols \{ height: 25px; \}/);
  // 密度变量：默认行 34px、紧凑行 28px
  assert.match(density, /--density-row: 36px;/);
  assert.match(density, /--density-row-standard: 32px;/);
  assert.match(density, /--density-row-compact: 26px;/);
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

test("列表 24h 单元格两行（数值 + 扩展时段 chip），列宽固定不漂移", () => {
  // 历史实现：扩展时段曾在 24h 单元格用 minmax(84px, auto) 被撑开 → 列位置漂移；
  // 也曾在符号列第二行。现在回到 24h 单元格第二行，但轨道是固定 px，内容长不出来。
  assert.doesNotMatch(styles, /\.wl-ext/, "wl-ext 已移除，扩展时段统一用 .ext-chip");
  assert.doesNotMatch(styles, /\.quote-list \.quote-ext \{/, "列表不再把扩展时段塞进符号列");
  assert.match(styles, /\.quote-sub \{/, "符号列第二行仍应保留 .quote-sub");

  const cell = app.match(/className=\{`wl-pct wl-pct-24h[\s\S]*?<\/div>/);
  assert.ok(cell, "应能定位 24h 单元格代码块");
  assert.match(cell[0], /wl-pct-value/, "24h 数值必须单独包一层 .wl-pct-value");
  assert.match(cell[0], /ext-chip/, "24h 单元格第二行必须是 .ext-chip（灰底 chip）");
  assert.match(cell[0], /fmtPct\(pct\)/, "24h 单元格仍应显示 24h 涨跌幅");
  assert.doesNotMatch(cell[0], /ext-rel/, "合约溢价改用 .up/.down，不再用固定 amber 的 ext-rel");

  const symbol = app.match(/<div className="quote-symbol">[\s\S]*?<\/div>\s*<span ref=\{priceRef\}/);
  assert.ok(symbol, "应能定位符号列代码块");
  assert.doesNotMatch(symbol[0], /ext-chip|quote-ext/, "扩展时段不得再放在符号列");
});

test("三个数值列固定 px + 右对齐，表头共用同一套轨道", () => {
  assert.match(styles, /\.quote-list \{ --col-price: 84px; --col-5m: 54px; --col-24h: 112px; \}/,
    "三个数值列宽必须由同一处变量声明");
  const track = styles.match(/\.quote-list \.wl-row, \.quote-list \.wl-cols \{[^}]*grid-template-columns:([^;]+);/);
  assert.ok(track, "表头与行必须共用一条 grid-template-columns");
  assert.match(track[1], /var\(--col-price\)\s+var\(--col-5m\)\s+var\(--col-24h\)/,
    "数值轨道必须是固定 px 变量，顺序 price/5m/24h");
  assert.doesNotMatch(track[1], /auto\)|\d+ch\)/, "数值轨道不得再出现 auto/ch 这类会被内容撑开的写法");

  assert.match(styles, /\.quote-list \.wl-price \{ flex: 0 0 var\(--col-price\); width: var\(--col-price\); max-width: var\(--col-price\); \}/);
  assert.match(styles, /\.quote-list \.wl-pct-5m \{ flex: 0 0 var\(--col-5m\); width: var\(--col-5m\); max-width: var\(--col-5m\); \}/);
  assert.match(styles, /\.quote-list \.wl-pct-24h \{[^}]*flex: 0 0 var\(--col-24h\)[^}]*overflow: hidden[^}]*text-align: right/);
  assert.match(styles, /\.quote-list .wl-cols button \{ justify-self: end; \}/, "数值列表头必须右对齐");
  assert.match(styles, /\.quote-list :is\(\.wl-price, \.wl-pct\) \{[^}]*text-align: right;/, "数值单元格必须右对齐");

  // 删除按钮左移后仍需占位，否则按钮不渲染时后续列会左移一格。
  assert.match(app, /className="wl-remove-slot"/, "删除按钮必须有常驻占位槽");
  assert.match(styles, /\.quote-list \.wl-remove-slot \{ display: inline-grid/);
});

test("卡片扩展信息并入 .quote-right，紧凑卡片隐藏 chip", () => {
  assert.doesNotMatch(styles, /\.card-ext/, "card-ext 已下线");
  assert.doesNotMatch(app, /card-ext/, "App.tsx 不再渲染 card-ext");
  assert.doesNotMatch(app, /ext-rel/, "合约溢价改用 .up/.down 跟随红绿偏好");
  assert.match(styles, /\.quote-right \{[^}]*flex-direction: column;[^}]*align-items: flex-end;/,
    "quote-right 必须右对齐纵向堆叠");
  assert.match(styles, /\.card\.compact \.ext-chip \{ display: none; \}/, "紧凑卡片必须隐藏扩展 chip");
  assert.match(styles, /\.ext-chip \{[^}]*background: var\(--panel-3\)/, "chip 必须有灰底");
  assert.match(styles, /\.ext-chip \{[^}]*max-width: 100%/, "chip 宽度受父容器约束");

  const quote = app.match(/<div className="quote">[\s\S]*?<\/div>\s*<div className="sub">/);
  assert.ok(quote, "应能定位卡片 .quote 代码块");
  assert.match(quote[0], /className="quote-right"/, "24h 与扩展信息必须包进 .quote-right");
  assert.match(quote[0], /ext-chip/, "卡片扩展信息渲染为 .ext-chip");
});
