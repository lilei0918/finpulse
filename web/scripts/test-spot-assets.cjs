/** 静态一致性：SPOT_ASSETS 的 key 必须在 config/sources.yaml 中存在且不重复。 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const source = fs.readFileSync(path.join(root, "web/src/spotAssets.ts"), "utf8");
const yaml = fs.readFileSync(path.join(root, "config/sources.yaml"), "utf8");

const block = source.match(/export const SPOT_ASSETS[\s\S]*?\n\];/);
assert.ok(block, "spotAssets.ts 必须导出 SPOT_ASSETS 数组");

const entries = block[0].match(/\{[^{}]*\}/g) || [];
assert.ok(entries.length > 0, "SPOT_ASSETS 不能为空");

const yamlKeys = new Set(
  [...yaml.matchAll(/^\s{2}([A-Z0-9]+\.SPOT):\s*$/gm)].map((match) => match[1]),
);
assert.ok(yamlKeys.size > 0, "config/sources.yaml 必须声明 *.SPOT key");

test("每个 SPOT_ASSETS 的 key 都存在于 config/sources.yaml", () => {
  for (const entry of entries) {
    const key = entry.match(/key:\s*"([^"]+)"/)?.[1];
    assert.ok(key, `条目缺少 key: ${entry}`);
    assert.ok(yamlKeys.has(key), `config/sources.yaml 缺少现货源: ${key}`);
  }
});

test("除显式标记外没有重复的 SPOT_ASSETS key", () => {
  const seen = new Map();
  for (const entry of entries) {
    const key = entry.match(/key:\s*"([^"]+)"/)?.[1];
    if (!key) continue;
    const explicit = /allowDuplicateKey:\s*true/.test(entry);
    const list = seen.get(key) || [];
    list.push(explicit);
    seen.set(key, list);
  }
  for (const [key, marks] of seen) {
    if (marks.length > 1) {
      assert.ok(
        marks.every(Boolean),
        `${key} 重复出现但未在全部条目上显式标记 allowDuplicateKey: true`,
      );
    }
  }
});

test("顶部现货只保留 BTC / ETH / USDC", () => {
  const keys = entries
    .map((entry) => entry.match(/key:\s*"([^"]+)"/)?.[1])
    .filter(Boolean);
  assert.deepEqual(keys, ["BTCUSDT.SPOT", "ETHUSDT.SPOT", "USDCUSDT.SPOT"]);
  for (const removed of ["BNBUSDT.SPOT", "SOLUSDT.SPOT", "HYPEUSDT.SPOT"]) {
    assert.ok(!keys.includes(removed), `spotAssets.ts 不应再包含 ${removed}`);
    assert.ok(!yamlKeys.has(removed), `config/sources.yaml 不应再声明 ${removed}`);
  }
});
