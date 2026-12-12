// 自选列表 ↔ 图卡联动决策的门禁测试。
//
// 两条规则都来自真实 bug：
// 1. 点列表里"已在别的图里"的标的，会把焦点图替换成同一个标的 → 四图出现重复
// 2. 布局变窄后焦点停在隐藏槽位 → 可见图都不是激活态
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { createRequire } = require("node:module");

const req = createRequire(require.resolve("vite/package.json"));
const esbuild = req("esbuild");

let mod;

test.before(async () => {
  const out = await esbuild.build({
    entryPoints: [path.join(__dirname, "../src/chartLinkage.ts")],
    bundle: true, write: false, format: "cjs", platform: "node",
  });
  const code = out.outputFiles[0].text;
  const m = { exports: {} };
  new Function("module", "exports", code)(m, m.exports);
  mod = m.exports;
});

const KEYS = ["BTCUSDT", "ANTUSDT", "NVDAUSDT", "XAUUSDT"];

test("已有可见图 → 聚焦那张，不替换", () => {
  const t = mod.resolveCardTarget({
    chartKeys: KEYS, activeIndex: 0, key: "NVDAUSDT", slotCount: 4, singleLayout: false,
  });
  assert.deepEqual(t, { kind: "focus", index: 2 }, "点已在槽 2 的标的应聚焦槽 2");
});

test("不在任何图里 → 替换焦点图", () => {
  const t = mod.resolveCardTarget({
    chartKeys: KEYS, activeIndex: 1, key: "SOLUSDT", slotCount: 4, singleLayout: false,
  });
  assert.deepEqual(t, { kind: "replace", index: 1 });
});

test("标的只在隐藏槽位 → 替换焦点图（聚焦看不见的图没有意义）", () => {
  const t = mod.resolveCardTarget({
    chartKeys: KEYS, activeIndex: 0, key: "XAUUSDT", slotCount: 2, singleLayout: false,
  });
  assert.deepEqual(t, { kind: "replace", index: 0 });
});

test("单图模式：点当前那张 → 聚焦自己；点别的 → 替换", () => {
  const same = mod.resolveCardTarget({
    chartKeys: KEYS, activeIndex: 2, key: "NVDAUSDT", slotCount: 1, singleLayout: true,
  });
  assert.deepEqual(same, { kind: "focus", index: 2 });

  const other = mod.resolveCardTarget({
    chartKeys: KEYS, activeIndex: 2, key: "BTCUSDT", slotCount: 1, singleLayout: true,
  });
  assert.deepEqual(other, { kind: "replace", index: 2 });
});

test("布局收窄：焦点越界时收敛到 0", () => {
  assert.equal(mod.clampActiveIndex(3, 2, false), 0);
  assert.equal(mod.clampActiveIndex(2, 1, false), 0);
});

test("布局不变时不动焦点", () => {
  assert.equal(mod.clampActiveIndex(1, 4, false), null);
  assert.equal(mod.clampActiveIndex(3, 4, false), null);
});

test("单图模式不收敛（可见的就是焦点自己）", () => {
  assert.equal(mod.clampActiveIndex(3, 1, true), null);
});

test("同一标的的不同命名空间视为同一个（.PERP / .WATCH）", () => {
  assert.equal(mod.instrumentId("XAUUSDT.PERP"), "XAUUSDT");
  assert.equal(mod.instrumentId("XAUUSDT.WATCH"), "XAUUSDT");
  assert.equal(mod.sameInstrument("XAUUSDT.PERP", "XAUUSDT.WATCH"), true);
});

test("交易所后缀不能当命名空间裁掉（0700.HK ≠ 0700.SS）", () => {
  assert.equal(mod.instrumentId("0700.HK"), "0700.HK");
  assert.equal(mod.sameInstrument("0700.HK", "0700.SS"), false);
});

test("点列表项（.WATCH）时能匹配到图卡里的同一标的（.PERP）", () => {
  const t = mod.resolveCardTarget({
    chartKeys: ["BTCUSDT.PERP", "ANTUSDT.PERP", "NVDAUSDT.PERP", "XAUUSDT.PERP"],
    activeIndex: 0, key: "XAUUSDT.WATCH", slotCount: 4, singleLayout: false,
  });
  assert.deepEqual(t, { kind: "focus", index: 3 }, "应按身份匹配到槽 3，而不是替换槽 0");
});

test("身份相同但图卡在隐藏槽位 → 仍然替换", () => {
  const t = mod.resolveCardTarget({
    chartKeys: ["BTCUSDT.PERP", "ANTUSDT.PERP", "NVDAUSDT.PERP", "XAUUSDT.PERP"],
    activeIndex: 0, key: "XAUUSDT.WATCH", slotCount: 2, singleLayout: false,
  });
  assert.deepEqual(t, { kind: "replace", index: 0 });
});

// ---- 槽位可见性 ----------------------------------------------------------
// 回归：布局=1 且激活格是第 2 格时，曾把激活格也标成 is-hidden → 整片空白。

test("单图 + 激活第 2 格：只有第 2 格可见（曾全部隐藏）", () => {
  const visible = [0, 1, 2, 3].filter((i) => !mod.isSlotHidden({
    index: i, activeIndex: 1, slotCount: 1, singleLayout: true, omsActive: false,
  }));
  assert.deepEqual(visible, [1], "激活格必须可见，否则整片空白");
});

test("单图 + 激活第 4 格（activeIndex=3）也只显示该格", () => {
  const visible = [0, 1, 2, 3].filter((i) => !mod.isSlotHidden({
    index: i, activeIndex: 3, slotCount: 1, singleLayout: true, omsActive: false,
  }));
  assert.deepEqual(visible, [3]);
});

test("四图布局：四格全可见", () => {
  const visible = [0, 1, 2, 3].filter((i) => !mod.isSlotHidden({
    index: i, activeIndex: 2, slotCount: 4, singleLayout: false, omsActive: false,
  }));
  assert.deepEqual(visible, [0, 1, 2, 3]);
});

test("双图布局：只显示前两格", () => {
  const visible = [0, 1, 2, 3].filter((i) => !mod.isSlotHidden({
    index: i, activeIndex: 3, slotCount: 2, singleLayout: false, omsActive: false,
  }));
  assert.deepEqual(visible, [0, 1]);
});

test("布局=1 但未置 singleLayout：仍按激活格显示", () => {
  const visible = [0, 1, 2, 3].filter((i) => !mod.isSlotHidden({
    index: i, activeIndex: 1, slotCount: 1, singleLayout: false, omsActive: false,
  }));
  assert.deepEqual(visible, [1]);
});

test("交易工作区：只保留第一格", () => {
  const visible = [0, 1, 2, 3].filter((i) => !mod.isSlotHidden({
    index: i, activeIndex: 2, slotCount: 4, singleLayout: false, omsActive: true,
  }));
  assert.deepEqual(visible, [0]);
});
