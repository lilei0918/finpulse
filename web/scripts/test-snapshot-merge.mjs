import assert from "node:assert/strict";
import fs from "node:fs";
import ts from "typescript";

const source = fs.readFileSync(new URL("../src/snapshotMerge.ts", import.meta.url), "utf8");
const js = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
}).outputText;
const mod = await import(`data:text/javascript;base64,${Buffer.from(js).toString("base64")}`);

const base = {
  key: "BTCUSDT.PERP",
  source: "binance_futures",
  symbol: "BTCUSDT",
  market: "crypto",
  price: 60000,
  change_pct: 1.2,
  session: "24x7",
  quality: "realtime",
  stale: false,
  data_status: "live",
  ts_exchange: 1000,
  ts_recv: 1001,
  age_ms: 1,
  extra: { turnover: 100 },
};

// 1. 价格不变、交易所时间更新：行情对象引用保持，质量字段更新。
{
  const tick = { ...base };
  const current = { [tick.key]: tick };
  const next = { ...tick, ts_exchange: 2000, ts_recv: 2001, age_ms: 2 };
  const merged = mod.mergeTicks(current, {}, { [tick.key]: next });
  assert.equal(merged.ticks[tick.key], tick);
  assert.equal(merged.quality[tick.key].ts_exchange, 2000);
  assert.equal(merged.changed, 0);
}

// 2. 接收时间更新也必须进入 quality。
{
  const tick = { ...base };
  const next = { ...tick, ts_recv: 3000 };
  const merged = mod.mergeTicks({ [tick.key]: tick }, {}, { [tick.key]: next });
  assert.equal(merged.ticks[tick.key], tick);
  assert.equal(merged.quality[tick.key].ts_recv, 3000);
}

// 3. 行情停止后 STALE 状态必须替换对象并进入 quality。
{
  const tick = { ...base };
  const next = { ...tick, stale: true, data_status: "delayed", stale_secs: 20 };
  const merged = mod.mergeTicks({ [tick.key]: tick }, {}, { [tick.key]: next });
  assert.notEqual(merged.ticks[tick.key], tick);
  assert.equal(merged.quality[tick.key].stale, true);
  assert.equal(merged.quality[tick.key].data_status, "delayed");
  assert.equal(merged.changed, 1);
}

// 4. 断线重连后 sources 状态更新。
{
  const current = { binance_futures: { name: "binance_futures", connected: false, detail: "offline" } };
  const next = { binance_futures: { name: "binance_futures", connected: true, detail: "market:up" } };
  const merged = mod.mergeSources(current, next);
  assert.equal(merged.binance_futures.connected, true);
  assert.equal(merged.binance_futures.detail, "market:up");
}

// 5. 时间字段更新不产生行情实体变化，避免无关行重渲染。
{
  const tick = { ...base };
  const next = { ...tick, ts_exchange: 4000, ts_recv: 4001, age_ms: 5 };
  const merged = mod.mergeTicks({ [tick.key]: tick }, {}, { [tick.key]: next });
  assert.equal(merged.changed, 0);
  assert.equal(Object.keys(merged.quality).length, 1);
}

console.log("snapshot-merge: 6 checks passed");

// 6. 增量基准只允许来自当前连接：旧连接完整帧在 close/open 后必须失效，
//    但当前连接的首个完整帧已入队、尚未绘制时，紧随增量仍应合并到它。
{
  const oldFull = { type: "snapshot", ticks: { A: base, B: base } };
  const session = { pending: oldFull, last: oldFull };
  // ws.onclose / ws.onopen 的等价重置
  session.pending = null;
  session.last = null;
  assert.equal(mod.deltaBase(session.pending, session.last), null, "重连首个完整帧前增量必须丢弃");
  const firstFull = { type: "snapshot", ticks: { A: base } };
  session.pending = firstFull;
  assert.equal(mod.deltaBase(session.pending, session.last), firstFull, "当前连接首个完整帧入队后增量可合并");
  session.last = firstFull;
  session.pending = null;
  assert.equal(mod.deltaBase(session.pending, session.last), firstFull, "已绘制的当前连接完整帧可作增量基准");
  const storeSource = fs.readFileSync(new URL("../src/store.ts", import.meta.url), "utf8");
  assert.match(storeSource, /ws\.onopen[\s\S]{0,220}lastSnapshot = null/, "onopen 必须清掉旧连接 lastSnapshot");
  assert.match(storeSource, /ws\.onclose[\s\S]{0,220}lastSnapshot = null/, "onclose 必须清掉旧连接 lastSnapshot");
  assert.match(storeSource, /deltaBase\(pendingSnapshot, lastSnapshot\)/);
}
