/**
 * Squarified treemap 布局门禁。
 *
 * 自绘 treemap 的风险不在"画不出来"，而在**布局悄悄错了还看不出来**：
 * 面积不等于权重、块之间重叠、超出容器、极端权重把某块挤成 0。
 * 这里用可量化断言把这些钉住。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { createRequire } = require("node:module");

const root = path.resolve(__dirname, "..");
const esbuild = createRequire(require.resolve("vite/package.json"))("esbuild");

let mod;
test.before(async () => {
  const out = await esbuild.build({
    entryPoints: [path.join(root, "src/marketsTreemap.ts")],
    bundle: true, write: false, format: "cjs", platform: "node",
  });
  mod = { exports: {} };
  new Function("module", "exports", out.outputFiles[0].text)(mod, mod.exports);
});

const W = 1200;
const H = 800;

function rects(items) {
  return mod.exports.squarify(items, { x: 0, y: 0, w: W, h: H });
}

test("面积与权重成正比", () => {
  const map = rects([
    { key: "a", value: 4 },
    { key: "b", value: 1 },
  ]);
  const a = map.get("a");
  const b = map.get("b");
  const areaA = a.w * a.h;
  const areaB = b.w * b.h;
  assert.ok(Math.abs(areaA / areaB - 4) < 0.08, `面积比 ${(areaA / areaB).toFixed(2)} 应接近 4`);
  assert.ok(Math.abs(areaA + areaB - W * H) < W * H * 0.02, "应铺满整个矩形");
});

test("不重叠、不越界", () => {
  const items = Array.from({ length: 40 }, (_, i) => ({ key: `k${i}`, value: 1 + (i % 7) * 3 }));
  const map = rects(items);
  assert.equal(map.size, items.length, "每项都要有矩形");
  for (const [key, r] of map) {
    assert.ok(r.x >= -0.01 && r.y >= -0.01, `${key} 越界（左/上）`);
    assert.ok(r.x + r.w <= W + 0.5, `${key} 越界（右）`);
    assert.ok(r.y + r.h <= H + 0.5, `${key} 越界（下）`);
  }
  const list = [...map.entries()];
  for (let i = 0; i < list.length; i += 1) {
    for (let j = i + 1; j < list.length; j += 1) {
      const a = list[i][1];
      const b = list[j][1];
      const overlapX = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
      const overlapY = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
      const overlap = Math.min(overlapX, overlapY);
      assert.ok(overlap <= 0.5, `${list[i][0]} 与 ${list[j][0]} 重叠 ${overlap.toFixed(2)}px`);
    }
  }
});

test("极端权重不会把小块挤没", () => {
  const items = Array.from({ length: 30 }, (_, i) => ({ key: `k${i}`, value: 1 }));
  items.push({ key: "huge", value: 100000 });
  const map = rects(items);
  const small = map.get("k0");
  assert.ok(small.w > 0 && small.h > 0, "小块必须仍有可见面积");
});

test("接近正方形：长宽比不应失控", () => {
  const items = Array.from({ length: 24 }, (_, i) => ({ key: `k${i}`, value: 10 + i }));
  const map = rects(items);
  const ratios = [...map.values()].map((r) => Math.max(r.w / r.h, r.h / r.w));
  const worst = Math.max(...ratios);
  // squarified 的典型上界；超过说明行分组逻辑退化成了 strip
  assert.ok(worst < 8, `最差长宽比 ${worst.toFixed(2)} 过大`);
});

test("空输入与零宽容器安全返回", () => {
  assert.equal(mod.exports.squarify([], { x: 0, y: 0, w: W, h: H }).size, 0);
  assert.equal(mod.exports.squarify([{ key: "a", value: 1 }], { x: 0, y: 0, w: 0, h: H }).size, 0);
});
