const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");
const path = require("node:path");
const web = path.resolve(__dirname, "..");
function load(values = {}) {
  const data = new Map(Object.entries(values));
  const localStorage = {getItem: k => data.get(k) ?? null, setItem: (k,v) => data.set(k,v)};
  const modules = {};
  function read(name) {
    if (modules[name]) return modules[name];
    const exports = {};
    const source = fs.readFileSync(path.join(web, "src", name + ".ts"), "utf8");
    const code = ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.CommonJS}}).outputText;
    vm.runInNewContext(code, {exports, require: n => read(n.replace("./", "")), localStorage});
    modules[name] = exports;
    return exports;
  }
  return {theme: read("theme"), data, localStorage};
}
test("旧主题迁移、优先级、旧键保留", () => {
  for (const name of ["tradingview", "hyperliquid", "bloomberg", "gruvbox", "tokyo-night", "catppuccin", "nord", "linear", "dark", "light", "unknown"]) {
    for (const value of [name, JSON.stringify(name)]) {
      const {theme, data} = load({finpulse_theme_v1: value});
      assert.equal(theme.readTheme(), name === "light" ? "light" : "dark");
      assert.equal(data.get("finpulse_theme_v1"), value);
      assert.equal(data.get("finpulse_theme_v2"), name === "light" ? "light" : "dark");
    }
  }
  assert.equal(load({tboard_theme_v3: "light"}).theme.readTheme(), "light");
  assert.equal(load({finpulse_theme_v2: "dark", finpulse_theme_v1: "light"}).theme.readTheme(), "dark");
  const {theme} = load();
  // 2026-12-12：首次使用（无任何旧键）的默认主题改为 fiapp-dark。
  // 旧主题仍统一迁移到 dark —— 不能把用户存过的 gruvbox 之类偷偷换成新主题。
  assert.equal(theme.readTheme(), "fiapp-dark");
  theme.writeTheme("light"); assert.equal(theme.readTheme(), "light");
  theme.writeTheme(theme.readLastDark()); assert.equal(theme.readTheme(), "fiapp-dark");
  // 显式保存的新主题必须原样读回（曾因 normalizeTheme 归一把它吃成 dark）
  theme.writeTheme("fiapp-dark"); assert.equal(theme.readTheme(), "fiapp-dark");
  theme.writeTheme("fiapp-light"); assert.equal(theme.readTheme(), "fiapp-light");
  // 右上角按钮在 Fiapp 明暗之间成对切换
  assert.equal(theme.toggleTheme("fiapp-dark"), "fiapp-light");
  assert.equal(theme.toggleTheme("fiapp-light"), "fiapp-dark");
  theme.writeTheme("fiapp-light"); assert.equal(theme.readTheme(), "fiapp-light");
  // 右上角按钮在 Fiapp 明暗之间成对切换
  assert.equal(theme.toggleTheme("fiapp-dark"), "fiapp-light");
  assert.equal(theme.toggleTheme("fiapp-light"), "fiapp-dark");
});
test("首屏引导与运行时主题一致", () => {
  const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
  const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
  for (const values of [{}, {finpulse_theme_v1:"nord"}, {finpulse_theme_v1:'"light"'}, {finpulse_theme_v2:"dark", finpulse_theme_v1:"light"}, {tboard_theme_v3:"light"}]) {
    const {theme, localStorage} = load(values);
    const document = {documentElement: {dataset: {}, style: {setProperty() {}}}};
    vm.runInNewContext(script, {localStorage, document});
    assert.equal(document.documentElement.dataset.theme, theme.readTheme());
  }
});
