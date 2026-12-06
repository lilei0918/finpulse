/**
 * 收藏 / 分组语义静态门禁。
 *
 * 根因：收藏页曾用 `(assignments[k] || DEFAULT_GROUP) === DEFAULT_GROUP` 过滤，
 * 于是被移动到自定义分组的标的会从收藏页消失。这里锁住修复后的语义：
 * 收藏 = 自选全部（仅排除 futu），分组只影响「全部 → 我的分组」的归档展示。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");
const app = read("web/src/App.tsx");
const pkg = JSON.parse(read("web/package.json"));

test("收藏 = 自选全部（不含 futu），不受自定义分组过滤", () => {
  const block = app.match(/const favKeys = useMemo\(([\s\S]*?)\n  \);/);
  assert.ok(block, "应保留 favKeys 定义块");
  assert.doesNotMatch(block[0], /groups\.assignments/, "favKeys 不得再按分组归属过滤");
  assert.match(block[0], /source !== "futu"/, "favKeys 仅排除 futu");
});

test("收藏页数据源不再与 favKeys 二次求交", () => {
  assert.doesNotMatch(
    app,
    /sortedWatchKeys\(useApp\.getState\(\)\)\.filter\(\(k\) => favKeys\.includes\(k\)\)/,
    "sourceKeys 不应再用 favKeys.includes 过滤（favKeys 已等于自选全部）",
  );
});

test("取消收藏同时移出自选并清理分组/置顶残留", () => {
  const block = app.match(/const toggleFav = useCallback\([\s\S]*?\n  \}, \[\]\);/);
  assert.ok(block, "应保留 toggleFav");
  assert.match(block[0], /delete assignments\[key\]/);
  assert.match(block[0], /removeWatchlist\(key\)/);
  assert.match(block[0], /pinned: prev\.pinned\.filter/);
  assert.doesNotMatch(block[0], /naturalGroupId/, "取消收藏不再把标的挪回天然分组后继续留在收藏");
});

test("门禁脚本已接线 test:static", () => {
  assert.match(pkg.scripts["test:static"], /test-watch-grouping\.cjs/);
});
