/**
 * Fiapp 色阶门禁：把"实测出来的参数"钉住。
 *
 * 这些数字来自对 https://fiapp.pro/zh/markets 的 computed style 反解，
 * 一旦有人把 oklab 插值改成 sRGB 混合、或改了 ±3% 截断，测试先红。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { createRequire } = require("node:module");

const root = path.resolve(__dirname, "..");
const esbuild = createRequire(require.resolve("vite/package.json"))("esbuild");

let heat;
test.before(async () => {
  const out = await esbuild.build({
    entryPoints: [path.join(root, "src/marketsHeat.ts")],
    bundle: true, write: false, format: "cjs", platform: "node",
  });
  heat = { exports: {} };
  new Function("module", "exports", out.outputFiles[0].text)(heat, heat.exports);
});

test("端点色与实测一致", () => {
  assert.equal(heat.exports.fiaapColor(3, { greenUp: true }), "#269B4C");
  assert.equal(heat.exports.fiaapColor(-3, { greenUp: true }), "#C25B5A");
  assert.equal(heat.exports.fiaapColor(0, { greenUp: true }), "#152618");
});

test("±3% 截断：超出部分不再变化（实测 -3% 与 -25% 同色）", () => {
  assert.equal(
    heat.exports.fiaapColor(-3.01, { greenUp: true }),
    heat.exports.fiaapColor(-24.9, { greenUp: true }),
  );
  assert.equal(
    heat.exports.fiaapColor(3.2, { greenUp: true }),
    heat.exports.fiaapColor(18.6, { greenUp: true }),
  );
});

test("中间值贴近参考站实测色（oklab 插值，不是 sRGB）", () => {
  // 实测：+1.0% → #1E4B29，+2.0% → #24703A
  const one = heat.exports.parseColor(heat.exports.fiaapColor(1, { greenUp: true }));
  const expectOne = heat.exports.parseColor("#1E4B29");
  assert.ok(Math.abs(one.g - expectOne.g) <= 4, `+1% 绿色分量偏差过大: ${one.g} vs ${expectOne.g}`);
  const two = heat.exports.parseColor(heat.exports.fiaapColor(2, { greenUp: true }));
  const expectTwo = heat.exports.parseColor("#24703A");
  assert.ok(Math.abs(two.g - expectTwo.g) <= 4, `+2% 绿色分量偏差过大: ${two.g} vs ${expectTwo.g}`);
});

test("方向可切换：绿涨红跌 / 红涨绿跌", () => {
  const greenUp = heat.exports.parseColor(heat.exports.fiaapColor(2, { greenUp: true }));
  const redUp = heat.exports.parseColor(heat.exports.fiaapColor(2, { greenUp: false }));
  assert.ok(greenUp.g > greenUp.r, "绿涨时应偏绿");
  assert.ok(redUp.r > redUp.g, "红涨时应偏红");
});

test("块色上的浅字对比度：中间档 ≥4.5，饱和端点 ≥3.0", () => {
  // 复刻参考站就必然继承它的对比度：端点是 #269B4C（3.42:1）与 #C25B5A（4.07:1），
  // 低于正文 AA(4.5)。色块文字是 14px/600，按大字号 AA(3.0) 判定可接受。
  // 这条测试守的是"不许把中间档也调亮到看不清"。
  const mid = [-1.5, -0.8, -0.3, 0, 0.3, 0.8, 1.5, 2.4];
  for (const pct of mid) {
    const fill = heat.exports.fiaapColor(pct, { greenUp: true });
    const ratio = heat.exports.contrastRatio("#FAFAFA", fill);
    assert.ok(ratio >= 4.5, `${pct}% 的块 ${fill} 配浅字只有 ${ratio.toFixed(2)}:1`);
  }
  for (const pct of [-3, -25, 3, 18]) {
    const fill = heat.exports.fiaapColor(pct, { greenUp: true });
    const ratio = heat.exports.contrastRatio("#FAFAFA", fill);
    assert.ok(ratio >= 3.0, `饱和端点 ${pct}% 的块 ${fill} 配浅字只有 ${ratio.toFixed(2)}:1`);
  }
});
