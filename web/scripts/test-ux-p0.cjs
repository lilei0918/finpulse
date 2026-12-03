/**
 * UX P0 静态门禁：锁住 docs/UX_P0_IMPLEMENTATION.md §0/§6/§8 的结构性约定。
 *
 * 这些断言防止后续改动把三类回归带回来：
 * 1. 新组件误订阅 ticks / fiveMinute 导致行情更新触发整页重排；
 * 2. 命令面板冻结行情后忘记恢复、IME 选词误执行命令；
 * 3. 新样式丢失、动效开关失效、既有顶栏门禁被破坏。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");
const exists = (rel) => fs.existsSync(path.join(root, rel));

const ribbon = read("web/src/components/MarketRibbon.tsx");
const palette = read("web/src/components/CommandPalette.tsx");
const movers = read("web/src/components/MoversStrip.tsx");
const app = read("web/src/App.tsx");
const header = read("web/src/components/Header.tsx");
const css = read("web/src/styles.css");
const store = read("web/src/store.ts");
const storage = read("web/src/storage.ts");
const sessionsPy = read("app/market_sessions.py");
const pkg = JSON.parse(read("web/package.json"));

test("P0 文件齐全", () => {
  const required = [
    "app/market_sessions.py",
    "tests/test_market_sessions.py",
    "web/src/marketBuckets.ts",
    "web/src/uxPrefs.ts",
    "web/src/search/pinyin.ts",
    "web/src/search/fuzzy.ts",
    "web/src/search/movers.ts",
    "web/src/components/MarketRibbon.tsx",
    "web/src/components/CommandPalette.tsx",
    "web/src/components/MoversStrip.tsx",
    "web/tsconfig.search-tests.json",
    "web/scripts/test-search-logic.cjs",
    "web/scripts/test-ux-p0.cjs",
  ];
  for (const f of required) assert.equal(exists(f), true, `缺少 ${f}`);
});

test("新组件不订阅高频 ticks / fiveMinute", () => {
  const sources = [
    ["MarketRibbon", ribbon],
    ["CommandPalette", palette],
    ["MoversStrip", movers],
  ];
  for (const [name, source] of sources) {
    assert.doesNotMatch(source, /useApp\(\(s\)\s*=>\s*s\.ticks\)/, `${name} 不应订阅 s.ticks`);
    assert.doesNotMatch(source, /Object\.entries\(s\.ticks\)/, `${name} 不应遍历 s.ticks`);
    assert.doesNotMatch(source, /useApp\(\(s\)\s*=>\s*s\.fiveMinute\)/, `${name} 不应订阅 s.fiveMinute`);
  }
});

test("异动条只按低频时钟派生", () => {
  assert.match(movers, /useApp\(\(s\)\s*=>\s*s\.quoteClock\)/);
  assert.match(movers, /useApp\(\(s\)\s*=>\s*s\.turnover\)/);
  assert.match(movers, /\[quoteClock, turnover\]/, "useMemo 依赖只能是 [quoteClock, turnover]");
  assert.match(movers, /useApp\.getState\(\)/, "派生必须走 getState()");
});

test("市场胶囊只订阅时段数据，计时器不写 store", () => {
  assert.match(ribbon, /useApp\(\(s\)\s*=>\s*s\.marketSessions\)/);
  assert.doesNotMatch(ribbon, /useApp\.setState\(/, "计时器不得写 store");
});

test("命令面板冻结行情且解冻补帧", () => {
  assert.match(store, /snapshotPaused: boolean/);
  assert.match(store, /let pendingSnapshot: Snapshot \| null = null/);
  assert.match(store, /function flushPendingSnapshot/);
  assert.match(store, /if \(get\(\)\.snapshotPaused\) return/, "冻结时不 setState");
  assert.match(app, /setSnapshotPaused\(paletteOpen\)/, "App effect 负责冻结");
  assert.match(app, /setSnapshotPaused\(false\)/, "cleanup 必须恢复");
  assert.match(app, /\}, \[paletteOpen\]\)/, "effect 依赖 paletteOpen");
});

test("⌘K / Ctrl+K 在输入框内也生效，面板打开时其余快捷键退场", () => {
  assert.match(app, /\(event\.metaKey \|\| event\.ctrlKey\) && event\.key\.toLowerCase\(\) === "k"/);
  assert.match(app, /if \(paletteOpenRef\.current\) return/);
  assert.match(app, /paletteOpenRef\.current = paletteOpen/);
});

test("IME 选词时 Enter / Tab 不执行命令", () => {
  assert.match(palette, /native\.isComposing \|\| native\.keyCode === 229/, "面板需 IME 守卫");
});

test("市场过滤不污染持久化 tab", () => {
  assert.match(app, /writeMarketFocusPrefs\(next && next\.solo \? next : null\)/, "非 solo 不落盘");
  assert.doesNotMatch(app, /prefs\.tab/, "marketFocus 不写 prefs.tab");
});

test("市场时段端点为纯计算：无网络、无 IO、无 await", () => {
  assert.doesNotMatch(sessionsPy, /\bhttpx\b|\brequests\b/);
  // 文档字符串里会写「无 `await`」做说明，只匹配真正的 await 语句（`await <标识符>`）。
  assert.doesNotMatch(sessionsPy, /\bawait\s+[A-Za-z_]/);
  assert.doesNotMatch(sessionsPy, /\bopen\(|read_text|Path\(/);
  assert.match(sessionsPy, /def all_sessions\(/);
});

test("CSS 覆盖新组件并尊重动效开关", () => {
  for (const cls of [
    ".market-ribbon", ".ribbon-pill", ".cmdk-panel", ".cmdk-backdrop",
    ".movers-strip", ".ms-chip", ".market-focus-chip",
  ]) {
    assert.match(css, new RegExp(cls.replace(".", "\\.")), `缺少样式 ${cls}`);
  }
  assert.match(css, /html\[data-motion="off"\] \.cmdk-panel \{ transition: none; \}/);
  assert.match(css, /@media \(prefers-reduced-motion: reduce\)/);
  assert.match(css, /@media \(max-width: 1024px\)/);
});

test("顶栏既有门禁未被破坏", () => {
  assert.match(header, /<StatusHub \/>/, "StatusHub 必须保留");
  const actionCount = (header.match(/className=(?:"action-btn"|\{`action-btn)/g) || []).length;
  assert.equal(actionCount, 3, "操作按钮仍为 3 个");
  assert.match(header, /<MarketRibbon/, "状态条已插入 Header");
});

test("测试脚本与存储 key 已接线", () => {
  assert.match(pkg.scripts["test:static"], /test-ux-p0\.cjs/);
  assert.match(pkg.scripts["test:search"], /test-search-logic\.cjs/);
  assert.match(storage, /finpulse_movers_v1/);
  assert.match(storage, /finpulse_palette_v1/);
});
