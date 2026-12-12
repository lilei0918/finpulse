/**
 * 布局收敛静态校验：工作区持久化字段、布尔容错、专注文案与布局控件契约。
 *
 * workspace.ts 是 TS 模块，这里用 TypeScript 的 transpileModule 转成 CommonJS，
 * 并将 ./storage 替换为内存实现，直接在 node:test 里跑真实的读写逻辑。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

const root = path.resolve(__dirname, "../..");
const workspaceSource = fs.readFileSync(path.join(root, "web/src/workspace.ts"), "utf8");
const appSource = fs.readFileSync(path.join(root, "web/src/App.tsx"), "utf8");
const cssSource = fs.readFileSync(path.join(root, "web/src/styles.css"), "utf8");
const KEY = "finpulse_workspace_v1";

/** 加载 workspace.ts 的真实逻辑，localStorage 用内存 Map 模拟。 */
function loadWorkspaceModule(initial = {}) {
  const store = new Map(Object.entries(initial));
  const localStorage = {
    getItem: (key) => (store.has(key) ? store.get(key) : null),
    setItem: (key, value) => { store.set(key, String(value)); },
    removeItem: (key) => { store.delete(key); },
    clear: () => { store.clear(); },
  };
  const storageStub = `
function readJson(key, fallback) {
  try { const raw = localStorage.getItem(key); return raw ? JSON.parse(raw) : fallback; } catch { return fallback; }
}
function writeJson(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* ignore */ }
}
`;
  const source = workspaceSource.replace(/import\s+\{[^}]*\}\s+from\s+"\.\/storage";/, storageStub);
  assert.notEqual(source, workspaceSource, "workspace.ts 的 storage 导入应能被内存桩替换");
  const js = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const exports = {};
  vm.runInNewContext(js, { exports, module: { exports }, localStorage });
  return { api: exports, store };
}

/** 构造一份只包含指定布局字段的工作区存档。 */
function seed(extra) {
  return { [KEY]: JSON.stringify({ version: 1, ...extra }) };
}

test("存储键保持不变，缺省值包含两个布局布尔字段", () => {
  const { api } = loadWorkspaceModule();
  assert.equal(api.WORKSPACE_KEY, KEY, "不能更换 KEY，否则老用户布局丢失");
  // 跨 vm 上下文的对象原型不同，序列化后比较结构。
  assert.deepEqual(JSON.parse(JSON.stringify(api.readWorkspace())), {
    version: 1,
    mode: "monitor",
    sidebarWidth: 440,
    newsHeight: 260,
    dockHeight: 480,
    heatWidth: 240,
    singleChart: false,
    chartLayout: "4",
    crosshairLink: false,
    focusMode: false,
  });
  assert.equal(api.readWorkspace().singleChart, false);
  assert.equal(api.readWorkspace().focusMode, false);
});

test("旧工作区（无新字段）与损坏 JSON 均按 false 兼容", () => {
  const legacy = loadWorkspaceModule(seed({ mode: "analysis", sidebarWidth: 420, newsHeight: 300, dockHeight: 240 })).api.readWorkspace();
  assert.equal(legacy.mode, "analysis", "旧 mode 值必须继续识别");
  assert.equal(legacy.sidebarWidth, 420);
  assert.equal(legacy.newsHeight, 300);
  assert.equal(legacy.dockHeight, 240);
  assert.equal(legacy.heatWidth, 240);
  assert.equal(legacy.singleChart, false);
  assert.equal(legacy.focusMode, false);

  const broken = loadWorkspaceModule({ [KEY]: "{not-json" }).api.readWorkspace();
  assert.equal(broken.singleChart, false);
  assert.equal(broken.focusMode, false);
  assert.equal(broken.mode, "monitor");
});

test("单图/专注字段对字符串、数字等历史写法做布尔容错", () => {
  const truthy = [true, 1, "true", "TRUE", "1", "yes", "on"];
  const falsy = [false, 0, "false", "0", "no", "off", "", null, undefined, "maybe", {}, []];
  for (const value of truthy) {
    const ws = loadWorkspaceModule(seed({ singleChart: value, focusMode: value })).api.readWorkspace();
    assert.equal(ws.singleChart, true, `singleChart=${String(value)} 应识别为 true`);
    assert.equal(ws.focusMode, true, `focusMode=${String(value)} 应识别为 true`);
  }
  for (const value of falsy) {
    const ws = loadWorkspaceModule(seed({ singleChart: value, focusMode: value })).api.readWorkspace();
    assert.equal(ws.singleChart, false, `singleChart=${String(value)} 应识别为 false`);
    assert.equal(ws.focusMode, false, `focusMode=${String(value)} 应识别为 false`);
  }
});

test("writeWorkspace 写入并回读 singleChart / focusMode", () => {
  const { api, store } = loadWorkspaceModule();
  const saved = {
    version: 1, mode: "analysis", sidebarWidth: 400, newsHeight: 260, dockHeight: 220,
    singleChart: true, focusMode: true,
  };
  api.writeWorkspace(saved);
  const json = JSON.parse(store.get(KEY));
  assert.equal(json.version, 1);
  assert.equal(json.singleChart, true);
  assert.equal(json.focusMode, true);

  const restored = loadWorkspaceModule({ [KEY]: JSON.stringify(json) }).api.readWorkspace();
  assert.equal(restored.singleChart, true);
  assert.equal(restored.focusMode, true);
  assert.equal(restored.heatWidth, 240);
  assert.equal(restored.mode, "analysis");
});

test("App 从工作区初始化并持久化两个布局字段", () => {
  // 2026-12-11：初始化时纠偏 —— singleChart 只是"分析模式强制单图"的临时位，
  // 旧版本切换模式没复位会把它持久化，导致 chartLayout="4" 却只挂一张图。
  assert.match(appSource, /const \[singleChart, setSingleChart\] = useState\([\s\S]{0,120}initialWorkspace\.singleChart && initialWorkspace\.chartLayout === "1"/);
  assert.match(appSource, /const \[focusMode, setFocusMode\] = useState\(initialWorkspace\.focusMode\);/);
  const writeCall = appSource.match(/writeWorkspace\(\{[^}]*\}\);/);
  assert.ok(writeCall, "应存在 writeWorkspace 调用");
  assert.match(writeCall[0], /singleChart/);
  assert.match(writeCall[0], /focusMode/);
  const effect = appSource.match(/writeWorkspace\(\{[\s\S]*?\}, 180\);[\s\S]*?\}, \[([^\]]+)\]\);/);
  assert.ok(effect, "应存在延迟持久化 effect");
  assert.match(effect[1], /singleChart/);
  assert.match(effect[1], /focusMode/);
});

test("专注文案与实际 CSS 行为一致", () => {
  assert.match(appSource, /data-tip="隐藏资讯\/时钟\/现货条，专注图表（快捷键 F）"/);
  assert.doesNotMatch(appSource, /隐藏右侧栏，只留图表/);
  assert.match(cssSource, /\.focus-mode \.live-news, \.focus-mode \.clock-row, \.focus-mode \.spot-ticker \{ display: none; \}/);
});

test("四图/单图/专注三种布局均可达，快捷键保留", () => {
  assert.match(appSource, /const singleLayout = singleChart \|\| analysisMode;/, "分析模式应固定单图");
  // 工具栏精简：不再保留「图表布局」下拉；双击图卡切换单图/四图。
  assert.doesNotMatch(appSource, /aria-label="图表布局"/);
  assert.match(appSource, /changeLayout\(singleLayout \? "four" : "one"\)/);
  // 专注按钮 2026-12-12 改为多行图标按钮：断言属性同时存在即可，不锁同一行。
  assert.match(appSource, /aria-pressed=\{focusMode\}/);
  assert.match(appSource, /aria-label="专注模式"/);
  assert.match(appSource, /if \(analysisMode\) setMode\("monitor"\);/, "切回四图时应退出分析语境");
  assert.match(appSource, /\["1", "2", "3", "4"\]\.includes\(event\.key\)/);
  assert.match(appSource, /event\.key\.toLowerCase\(\) === "f"/);
});

test("分析模式有差异化内容，且不再重复 single-chart 的布局规则", () => {
  assert.match(appSource, /className="analysis-hint"/);
  assert.match(appSource, /独立指标配置/);
  assert.match(cssSource, /\.chart-slot \.analysis-hint/);
  assert.doesNotMatch(
    cssSource,
    /\.chart-grid\.analysis \{[^}]*grid-template-columns/,
    "analysis 不应再复制 single-chart 的单列布局",
  );
  assert.match(cssSource, /\.chart-grid\.single-chart \{ grid-template-columns: minmax\(0,1fr\); grid-template-rows: minmax\(0,1fr\); \}/);
});
