/**
 * 收藏 / 分组语义静态门禁。
 *
 * 语义：收藏 = 星标集合（groups.favorites），与自选、分组解耦。
 * - 加入星标：标的若不在自选，先补进自选，再写入 favorites；
 * - 取消星标：只从 favorites 移除，不动自选 / 分组 / 置顶。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");
const app = read("web/src/App.tsx");
const pkg = JSON.parse(read("web/package.json"));

test("收藏 = groups.favorites 星标集合，不再等于自选全部", () => {
  const block = app.match(/const favKeys = useMemo\(([\s\S]*?)\n  \}, \[groups\.favorites[^\]]*\]\);/);
  assert.ok(block, "应保留 favKeys 定义块");
  assert.match(block[0], /groups\.favorites/, "favKeys 必须来自 groups.favorites");
  assert.doesNotMatch(block[0], /source !== "futu"/, "favKeys 不再用自选 source 过滤定义");
  assert.doesNotMatch(block[0], /groups\.assignments/, "favKeys 不得按分组归属过滤");
});

test("收藏页数据源使用星标集合而非自选全部", () => {
  const block = app.match(/const sourceKeys = tab === "watch"([\s\S]*?)\n    : tab === "all"/);
  assert.ok(block, "应保留 sourceKeys 定义");
  assert.match(block[0], /favKeys|favSet/, "收藏页 sourceKeys 必须来自 favKeys/favSet");
  assert.doesNotMatch(
    app,
    /sortedWatchKeys\(useApp\.getState\(\)\)\.filter\(\(k\) => meta\?\.items\[k\]\?\.source !== "futu"\)/,
    "不再用「自选全部（排除 futu）」作为收藏页数据源",
  );
});

test("取消收藏只从收藏移除，不动自选/分组", () => {
  const block = app.match(/const toggleFav = useCallback\([\s\S]*?\n  \}, \[groups\.favorites\]\);/);
  assert.ok(block, "应保留 toggleFav");
  assert.doesNotMatch(block[0], /removeWatchlist/, "取消收藏不得再从自选移除");
  assert.doesNotMatch(block[0], /removeRef/, "取消收藏不得再调用 removeRef");
  assert.doesNotMatch(block[0], /delete assignments\[key\]/, "取消收藏不得再改分组归属");
  assert.doesNotMatch(block[0], /pinned: prev\.pinned\.filter/, "取消收藏不得再清理置顶");
  assert.match(block[0], /addWatchRef\(key\)/, "加入收藏时动态标的先补进自选");
  assert.match(block[0], /favorites: \(prev\.favorites \?\? \[\]\)\.filter/, "取消收藏只从 favorites 移除");
});

test("favorites 缺失时一次性迁移未分组自选", () => {
  assert.match(app, /groups\.favorites !== undefined/, "应保留「已初始化」判断");
  assert.match(app, /prev\.favorites === undefined/, "迁移仅写回未初始化的配置");
  assert.match(app, /favMigratedRef/, "迁移必须只执行一次");
  assert.match(app, /item\.source === "futu"/, "迁移需排除 futu");
});

test("门禁脚本已接线 test:static", () => {
  assert.match(pkg.scripts["test:static"], /test-watch-grouping\.cjs/);
});
