/**
 * WS 快照增量门禁：服务端只发变化 tick、客户端合并、30 秒全量兜底。
 * 防止后续把 179KB/s 的全量快照协议改回去而无人发现。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const store = fs.readFileSync(path.join(root, "web/src/store.ts"), "utf8");
const types = fs.readFileSync(path.join(root, "web/src/types.ts"), "utf8");
const mainPy = fs.readFileSync(path.join(root, "app/main.py"), "utf8");

test("客户端声明并处理 snapshot_delta", () => {
  assert.match(types, /export interface SnapshotDelta/);
  assert.match(store, /applySnapshotDelta/);
  assert.match(store, /msg\.type === "snapshot_delta"/);
  assert.match(store, /delta\.removed/);
  assert.match(store, /extra_removed/);
  assert.match(store, /deltaBase\(pendingSnapshot, lastSnapshot\)/);
});

test("服务端只发变化 tick，并保留 30 秒全量兜底", () => {
  assert.match(mainPy, /def _snapshot_delta\(/);
  assert.match(mainPy, /"type": "snapshot_delta"/);
  assert.match(mainPy, /for field, value in tick\.items\(\)/);
  assert.match(mainPy, /diff\["extra"\] = extra_diff/);
  assert.match(mainPy, /last_full/);
  assert.match(mainPy, />= 30/);
});
