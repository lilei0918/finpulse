/**
 * 导出 TypeScript 指标结果与耗时，供 Python 侧交叉校验与性能对比使用。
 *
 *   node web/scripts/dump-ts-series.cjs > /tmp/ts-indicators.json
 */

const fs = require("node:fs");
const path = require("node:path");
const ind = require("../.tmp-indicator-tests/index.js");

const FIXTURE = path.join(__dirname, "..", "..", "tests", "fixtures", "indicator_golden.json");
const payload = JSON.parse(fs.readFileSync(FIXTURE, "utf8"));

function candlesOf(caseData) {
  return caseData.candles.map((r) => ({
    ts: r[0], open: r[1], high: r[2], low: r[3], close: r[4], volume: r[5],
  }));
}

function build(key) {
  const [name, arg] = key.split(":");
  switch (name) {
    case "sma": return new ind.SMA(Number(arg));
    case "ema": return new ind.EMA(Number(arg));
    case "rsi": return new ind.RSI(Number(arg));
    case "atr": return new ind.ATR(Number(arg));
    case "atr_pct": return new ind.ATRPercent(Number(arg));
    case "volume_ma": return new ind.VolumeMA(Number(arg));
    case "rvol": return new ind.RVOL(Number(arg));
    case "vwap": return new ind.VWAP({ mode: arg });
    default: throw new Error(key);
  }
}

const values = {};
for (const caseData of payload.cases) {
  const candles = candlesOf(caseData);
  for (const key of Object.keys(caseData.expected)) {
    values[`${caseData.name}|${key}`] = build(key).warmup(candles);
  }
}

// ---- 性能：5000 根合成 K 线 ----
function synthetic(n) {
  const out = [];
  let close = 100;
  let seed = 12345;
  const rand = () => {
    seed = (seed * 1103515245 + 12345) & 0x7fffffff;
    return seed / 0x7fffffff;
  };
  for (let i = 0; i < n; i += 1) {
    const open = close;
    close = Math.max(0.01, open + (rand() - 0.5) * 2);
    const high = Math.max(open, close) + rand();
    const low = Math.min(open, close) - rand();
    out.push({ ts: 1_796_000_000_000 + i * 900000, open, high, low: Math.max(0.01, low), close, volume: 500 + rand() * 1500 });
  }
  return out;
}

const BARS = 5000;
const candles = synthetic(BARS);
const SPECS = [
  ["sma", { period: 20 }],
  ["sma", { period: 50 }],
  ["ema", { period: 9 }],
  ["ema", { period: 21 }],
  ["rsi", { period: 14 }],
  ["atr", { period: 14 }],
  ["volume_ma", { period: 20 }],
  ["vwap", { mode: "day_utc" }],
];

function nowMs() {
  const [s, ns] = process.hrtime();
  return s * 1000 + ns / 1e6;
}

function percentile(sorted, p) {
  const idx = Math.min(sorted.length - 1, Math.floor((p / 100) * sorted.length));
  return sorted[idx];
}

const batchRuns = [];
for (let r = 0; r < 15; r += 1) {
  const t0 = nowMs();
  for (const [name, params] of SPECS) {
    ind.REGISTRY[name].build(params).warmup(candles);
  }
  batchRuns.push(nowMs() - t0);
}
batchRuns.sort((a, b) => a - b);

// 增量：先 warmup，再逐根 update 200 次
const insts = SPECS.map(([name, params]) => ind.REGISTRY[name].build(params, 900000));
insts.forEach((i) => i.warmup(candles));
const incRuns = [];
for (let k = 1; k <= 200; k += 1) {
  const last = candles[candles.length - 1];
  const candle = { ...last, ts: last.ts + k * 900000, close: last.close + (k % 7) - 3 };
  const t0 = nowMs();
  insts.forEach((i) => i.update(candle, true));
  incRuns.push(nowMs() - t0);
}
incRuns.sort((a, b) => a - b);

// 参数修改：换 period 重新批量
const paramRuns = [];
for (let r = 0; r < 10; r += 1) {
  const t0 = nowMs();
  ind.REGISTRY.ema.build({ period: 21 + (r % 5) }).warmup(candles);
  paramRuns.push(nowMs() - t0);
}
paramRuns.sort((a, b) => a - b);

// 历史修正：从 checkpoint 重放
const corr = new ind.EMA(21);
corr.warmup(candles);
const corrRuns = [];
for (let r = 0; r < 10; r += 1) {
  const modified = candles.slice();
  modified[2500] = { ...modified[2500], close: modified[2500].close * (1 + 0.001 * (r + 1)) };
  const t0 = nowMs();
  corr.applyCorrection(modified, 2500);
  corrRuns.push(nowMs() - t0);
}
corrRuns.sort((a, b) => a - b);

const mem = process.memoryUsage();

// 保留内存：4 张图 × 6 指标 × 5000 根，全部留在内存里
const RETENTION_SPECS = [
  ["ema", { period: 9 }], ["ema", { period: 21 }], ["rsi", { period: 14 }],
  ["atr", { period: 14 }], ["volume_ma", { period: 20 }], ["vwap", { mode: "day_utc" }],
];
if (global.gc) global.gc();
const beforeHeap = process.memoryUsage().heapUsed;
const kept = [];
for (let chart = 0; chart < 4; chart += 1) {
  for (const [name, params] of RETENTION_SPECS) {
    kept.push(ind.REGISTRY[name].build(params, 900000).warmup(candles));
  }
}
if (global.gc) global.gc();
const afterHeap = process.memoryUsage().heapUsed;
const retainedMb = (afterHeap - beforeHeap) / 1024 / 1024;
const seriesCount = kept.length;

console.log(JSON.stringify({
  language: "typescript",
  bars: BARS,
  values,
  timing: {
    batch_ms: { p50: percentile(batchRuns, 50), p95: percentile(batchRuns, 95), p99: percentile(batchRuns, 99), min: batchRuns[0], max: batchRuns[batchRuns.length - 1] },
    incremental_ms: { p50: percentile(incRuns, 50), p95: percentile(incRuns, 95), p99: percentile(incRuns, 99), min: incRuns[0], max: incRuns[incRuns.length - 1] },
    param_change_ms: { p50: percentile(paramRuns, 50), p95: percentile(paramRuns, 95), p99: percentile(paramRuns, 99) },
    correction_ms: { p50: percentile(corrRuns, 50), p95: percentile(corrRuns, 95), p99: percentile(corrRuns, 99) },
  },
  heap_used_mb: mem.heapUsed / 1024 / 1024,
  rss_mb: mem.rss / 1024 / 1024,
  retained_mb: retainedMb,
  retained_series: seriesCount,
}));
