/**
 * 增量 K 线合并的缺口判定。
 *
 * 回归背景：图表增量刷新只处理"旧根晚到"，前进方向跳空不报，
 * 于是缺口被静默画上去（用户只看到"少了几根柱子"）。
 * Freqtrade 用 "Time jump detected. Evicting cache" 防的正是这件事。
 */
const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const path = require("node:path");

const SRC = path.join(__dirname, "../src/klineMerge.ts");

async function loadModule() {
  const src = fs.readFileSync(SRC, "utf8");
  // 极简去类型标注：仅用于跑纯逻辑，不改变行为
  const js = src
    .replace(/export function hasForwardGap\([\s\S]*?\): boolean \{/,
      "export function hasForwardGap(prevTime, incomingTimes, stepSec) {")
    .replace(/export function mergeIncoming\([\s\S]*?\{[\s\S]*?\}\s*\{/,
      "export function mergeIncoming(prevTime, incoming, stepSec) {")
    .replace(/import[^;]+;/g, "")
    .replace(/:\s*number\[\]|:\s*number\s*\|\s*null|:\s*number|:\s*boolean/g, "")
    .replace(/\):\s*\{[\s\S]*?\}\s*\{/g, ") {");
  const mod = await import("data:text/javascript;base64,"
    + Buffer.from(js).toString("base64"));
  return mod;
}

const MIN = 60;
const T = 1_700_000_000;

test("增量合并：连续帧不触发重载", async () => {
  const m = await loadModule();
  assert.equal(m.hasForwardGap(T, [T + MIN, T + 2 * MIN], MIN), false);
});

test("增量合并：前进方向跳空必须触发重载", async () => {
  const m = await loadModule();
  assert.equal(m.hasForwardGap(T, [T + 5 * MIN, T + 6 * MIN], MIN), true);
});

test("增量合并：只有旧根时不误报", async () => {
  const m = await loadModule();
  assert.equal(m.hasForwardGap(T, [T - 3 * MIN, T - 2 * MIN], MIN), false);
});

test("增量合并：替换末根 + 追加 + 跳空标记", async () => {
  const m = await loadModule();
  const out = m.mergeIncoming(T, [{ time: T }, { time: T + 3 * MIN }], MIN);
  assert.equal(out.replaceLast, true);
  assert.deepEqual(out.append.map((d) => d.time), [T + 3 * MIN]);
  assert.equal(out.needsReload, true);
});
