/**
 * TypeScript 指标实现测试。
 *
 * 没有引入 vitest / @types/node，因此用 node:test 驱动 tsc 编译产物：
 *   web/node_modules/.bin/tsc -p web/tsconfig.indicator-tests.json
 *   node --test web/scripts/indicator-tests.cjs
 *
 * 与 Python 侧共用同一份 tests/fixtures/indicator_golden.json。
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const ind = require("../.tmp-indicator-tests/index.js");

const FIXTURE = path.join(__dirname, "..", "..", "tests", "fixtures", "indicator_golden.json");
const payload = JSON.parse(fs.readFileSync(FIXTURE, "utf8"));
const { atol, rtol } = payload.tolerance;

function candlesOf(caseData) {
  return caseData.candles.map((r) => ({
    ts: r[0],
    open: r[1],
    high: r[2],
    low: r[3],
    close: r[4],
    volume: r[5],
  }));
}

function build(key) {
  const [name, arg] = key.split(":");
  switch (name) {
    case "sma":
      return new ind.SMA(Number(arg));
    case "ema":
      return new ind.EMA(Number(arg));
    case "rsi":
      return new ind.RSI(Number(arg));
    case "atr":
      return new ind.ATR(Number(arg));
    case "atr_pct":
      return new ind.ATRPercent(Number(arg));
    case "volume_ma":
      return new ind.VolumeMA(Number(arg));
    case "rvol":
      return new ind.RVOL(Number(arg));
    case "vwap":
      return new ind.VWAP({ mode: arg });
    default:
      throw new Error(`unknown indicator ${key}`);
  }
}

function assertClose(actual, expected, where) {
  if (expected === null) {
    assert.equal(actual, null, `${where}: 期望 null，实际 ${actual}`);
    return;
  }
  assert.notEqual(actual, null, `${where}: 期望 ${expected}，实际 null`);
  assert.ok(Number.isFinite(actual), `${where}: 非有限值`);
  const diff = Math.abs(actual - expected);
  assert.ok(
    diff <= atol + rtol * Math.abs(expected),
    `${where}: ${actual} vs ${expected}（差 ${diff.toExponential(3)}）`,
  );
}

const CASES = payload.cases.map((c) => c.name);

for (const caseName of CASES) {
  test(`accuracy: ${caseName}`, () => {
    const caseData = payload.cases.find((c) => c.name === caseName);
    const candles = candlesOf(caseData);
    for (const [key, expected] of Object.entries(caseData.expected)) {
      const indicator = build(key);
      const actual = indicator.warmup(candles);
      assert.equal(actual.length, candles.length, `${caseName}/${key}: 长度不一致`);
      for (let i = 0; i < actual.length; i += 1) {
        assertClose(actual[i], expected[i], `${caseName}/${key}[${i}]`);
      }
    }
  });
}

const FACTORIES = {
  sma20: () => new ind.SMA(20, 900000),
  ema9: () => new ind.EMA(9, 900000),
  ema50: () => new ind.EMA(50, 900000),
  rsi14: () => new ind.RSI(14, 900000),
  atr14: () => new ind.ATR(14, 900000),
  volume_ma20: () => new ind.VolumeMA(20, 900000),
  rvol20: () => new ind.RVOL(20, 900000),
  vwap_day: () => new ind.VWAP({ mode: "day_utc" }, 900000),
};

test("batch equals incremental (all indicators)", () => {
  const candles = candlesOf(payload.cases.find((c) => c.name === "trend_up"));
  for (const [key, factory] of Object.entries(FACTORIES)) {
    const batch = factory().warmup(candles);
    const incremental = factory();
    const values = candles.map((c) => incremental.update(c, true).value);
    assert.equal(values.length, batch.length, key);
    for (let i = 0; i < values.length; i += 1) {
      assertClose(values[i], batch[i], `${key}[${i}]`);
    }
  }
});

test("provisional updates do not accumulate", () => {
  const candles = candlesOf(payload.cases.find((c) => c.name === "trend_up"));
  const indicator = new ind.EMA(21);
  candles.slice(0, -1).forEach((c) => indicator.update(c, true));
  const lengthBefore = indicator.getSeries().length;
  const confirmedBefore = indicator.confirmedTimestamp;
  const forming = candles[candles.length - 1];
  const values = [];
  for (let i = 0; i < 100; i += 1) values.push(indicator.update(forming, false).value);
  assert.equal(indicator.getSeries().length, lengthBefore);
  assert.equal(indicator.confirmedTimestamp, confirmedBefore);
  assert.ok(values.every((v) => v === values[0]));
});

test("repeated close is idempotent", () => {
  const candles = candlesOf(payload.cases.find((c) => c.name === "trend_up"));
  const indicator = new ind.EMA(21);
  candles.forEach((c) => indicator.update(c, true));
  const before = indicator.getSeries();
  const result = indicator.update(candles[candles.length - 1], true);
  assert.equal(result.committed, false);
  assert.deepEqual(indicator.getSeries(), before);
});

test("last bar correction recomputes without reinit", () => {
  const candles = candlesOf(payload.cases.find((c) => c.name === "trend_up"));
  const indicator = new ind.EMA(21);
  indicator.warmup(candles);
  const last = candles[candles.length - 1];
  const fixed = { ...last, close: last.close + 2.5, high: last.high + 3 };
  const result = indicator.update(fixed, true);
  assert.equal(result.corrected, true);

  const expected = new ind.EMA(21).warmup([...candles.slice(0, -1), fixed]);
  const actual = indicator.getSeries();
  assertClose(actual[actual.length - 1], expected[expected.length - 1], "corrected last");
});

test("deep correction replays from checkpoint", () => {
  const base = candlesOf(payload.cases.find((c) => c.name === "trend_up"));
  const long = [];
  for (let round = 0; round < 3; round += 1) {
    base.forEach((c, i) => long.push({ ...c, ts: base[0].ts + (round * base.length + i) * 900000 }));
  }
  const indicator = new ind.EMA(21);
  indicator.warmup(long);
  assert.ok(indicator.checkpointCount > 0, "长序列应产生 checkpoint");

  const modified = long.slice();
  modified[400] = { ...modified[400], close: modified[400].close * 1.05 };
  indicator.applyCorrection(modified, 400);

  const expected = new ind.EMA(21).warmup(modified);
  const actual = indicator.getSeries();
  for (let i = 0; i < actual.length; i += 1) assertClose(actual[i], expected[i], `deep[${i}]`);
});

test("out of order candle throws", () => {
  const candles = candlesOf(payload.cases.find((c) => c.name === "trend_up"));
  const indicator = new ind.EMA(9);
  candles.slice(0, 10).forEach((c) => indicator.update(c, true));
  assert.throws(() => indicator.update(candles[3], true), ind.OutOfOrderCandle);
});

test("gap flags needsBackfill", () => {
  const candles = candlesOf(payload.cases.find((c) => c.name === "trend_up"));
  const indicator = new ind.EMA(9, 900000);
  indicator.update(candles[0], true);
  indicator.update(candles[1], true);
  const result = indicator.update(candles[5], true);
  assert.equal(result.needsBackfill, true);
});

test("new bar without close is flagged", () => {
  const candles = candlesOf(payload.cases.find((c) => c.name === "trend_up"));
  const indicator = new ind.EMA(9, 900000);
  candles.slice(0, 5).forEach((c) => indicator.update(c, true));
  indicator.update(candles[5], false);
  const result = indicator.update(candles[6], false);
  assert.equal(result.unconfirmedGap, true);
  assert.equal(indicator.confirmedTimestamp, candles[4].ts);
});

test("engine caches per identity and data version", () => {
  const candles = candlesOf(payload.cases.find((c) => c.name === "trend_up"));
  const engine = new ind.IndicatorEngine();
  const identity = {
    exchange: "binance",
    marketType: "crypto_perp",
    instrumentId: "BTCUSDT",
    timeframe: "15m",
    dataSource: "binance-contract",
  };
  const specs = [{ name: "ema", params: { period: 9 } }];
  const first = engine.series(identity, specs, candles);
  const second = engine.series(identity, specs, candles);
  assert.equal(engine.stats().hits, 1);
  assert.deepEqual(first["ema:9"].values, second["ema:9"].values);

  engine.series({ ...identity, dataSource: "okx-swap" }, specs, candles);
  assert.equal(engine.stats().misses, 2, "不同数据源不得共用缓存");
});

test("engine data version tracks forming bar OHLCV", () => {
  const candles = candlesOf(payload.cases.find((c) => c.name === "trend_up")).slice(0, 60);
  const engine = new ind.IndicatorEngine();
  const identity = {
    exchange: "binance",
    marketType: "crypto_perp",
    instrumentId: "BTCUSDT",
    timeframe: "15m",
    dataSource: "binance-contract",
  };
  const smaSpecs = [{ name: "sma", params: { period: 5 } }];
  const first = engine.series(identity, smaSpecs, candles)["sma:5"];
  engine.series(identity, smaSpecs, candles);
  assert.equal(engine.stats().hits, 1);

  const last = candles[candles.length - 1];
  const changedClose = candles.slice();
  changedClose[changedClose.length - 1] = { ...last, close: last.close * 1.1 };
  const second = engine.series(identity, smaSpecs, changedClose)["sma:5"];
  assert.equal(engine.stats().misses, 2, "同长度同 ts 但 close 变化必须重算");
  assert.notEqual(second.values.at(-1), first.values.at(-1));

  const rvolSpecs = [{ name: "rvol", params: { period: 20 } }];
  const rvolFirst = engine.series(identity, rvolSpecs, candles)["rvol:20"];
  const changedVolume = candles.slice();
  changedVolume[changedVolume.length - 1] = { ...last, volume: last.volume * 2 };
  const rvolSecond = engine.series(identity, rvolSpecs, changedVolume)["rvol:20"];
  assert.notEqual(rvolSecond.values.at(-1), rvolFirst.values.at(-1), "成交量变化必须重算 RVOL");

  const hitsBefore = engine.stats().hits;
  engine.series(identity, rvolSpecs, changedVolume);
  assert.equal(engine.stats().hits, hitsBefore + 1, "相同末根 OHLCV 应命中缓存");
});

test("capability matrix matches Python", () => {
  assert.equal(ind.capability("sma", "crypto_perp", "binance-contract").status, "SUPPORTED");
  assert.equal(ind.capability("oi", "crypto_perp", "binance-contract").status, "NOT_IMPLEMENTED");
  assert.equal(ind.capability("oi", "us_stock", "yahoo").status, "UNSUPPORTED");
  assert.equal(ind.capability("cvd", "crypto_perp", "okx-swap").status, "UNSUPPORTED");
  assert.equal(ind.capability("cvd", "crypto_perp", "binance-contract").status, "SUPPORTED");
  assert.equal(ind.capability("cvd", "us_stock", "yahoo").status, "UNSUPPORTED");
  assert.equal(ind.capability("vwap", "us_stock", "yahoo").status, "PARTIAL");
  assert.equal(ind.capability("sma", "crypto_perp", "binance-contract", 10, 20).status, "INSUFFICIENT");
});

test("vwap session start matches built-in market calendars", () => {
  // US 2024-01-02 09:30 EST = 14:30 UTC
  const usTs = 1_704_205_800_000;
  assert.equal(ind.sessionStartMs(usTs, "session", 0, null, null, "us"), usTs);
  assert.equal(ind.sessionStartMs(usTs + 3_600_000, "session", 0, null, null, "us"), usTs);
  // 收盘后
  assert.equal(ind.sessionStartMs(usTs + 7 * 3_600_000, "session", 0, null, null, "us"), null);
  // 周末
  const saturday = 1_704_470_400_000;
  assert.equal(ind.sessionStartMs(saturday + 14 * 3_600_000 + 30 * 60_000, "session", 0, null, null, "us"), null);
});

test("vwap bands are symmetric and ordered", () => {
  const candles = [];
  const baseTs = 1_704_067_200_000;
  for (let i = 0; i < 30; i += 1) {
    const close = 100 + i;
    candles.push({ ts: baseTs + i * 60_000, open: close, high: close + 1, low: close - 1, close, volume: 1 });
  }
  const vwap = new ind.VWAP({ mode: "day_utc", output: "vwap" }).warmup(candles);
  const upper1 = new ind.VWAP({ mode: "day_utc", output: "upper_1" }).warmup(candles);
  const lower1 = new ind.VWAP({ mode: "day_utc", output: "lower_1" }).warmup(candles);
  const upper2 = new ind.VWAP({ mode: "day_utc", output: "upper_2" }).warmup(candles);
  const lower2 = new ind.VWAP({ mode: "day_utc", output: "lower_2" }).warmup(candles);
  for (let i = 0; i < candles.length; i += 1) {
    if (vwap[i] === null) continue;
    assert.ok(upper1[i] >= vwap[i] && vwap[i] >= lower1[i], `band order ${i}`);
    assert.ok(upper2[i] >= upper1[i] && lower2[i] <= lower1[i], `band width ${i}`);
    assert.ok(Math.abs(upper1[i] - vwap[i] - (vwap[i] - lower1[i])) < 1e-12, `band symmetry ${i}`);
  }
});

// ---------------------------------------------------------------- CVD 纯函数状态

function cvdCandles(count = 10) {
  const price = 2;
  const out = [];
  for (let i = 0; i < count; i += 1) {
    const taker = 60 + (i % 5) * 10;
    const volume = 100;
    out.push({
      ts: i * 900000,
      open: price,
      high: price,
      low: price,
      close: price,
      volume,
      quoteVolume: volume * price,
      takerBuyBase: taker,
      takerBuyQuote: taker * price,
    });
  }
  return out;
}

test("cvd version bumped", () => {
  assert.equal(new ind.CVD({}).version, 2);
});

test("cvd batch equals incremental with provisional updates", () => {
  const candles = cvdCandles(10);
  const batch = new ind.CVD({}).warmup(candles);

  const indicator = new ind.CVD({});
  const values = [];
  for (const candle of candles) {
    const provisional = indicator.update(candle, false);
    assert.equal(provisional.provisional, true);
    assert.equal(provisional.committed, false);
    const committed = indicator.update(candle, true);
    assert.equal(committed.committed, true);
    values.push(committed.value);
  }
  assert.deepEqual(values, batch);
  assert.deepEqual(indicator.getSeries(), batch);
  // 每根 delta 依次 +20/+40/+60/+80/+100，十根累计 600（旧实现会翻倍到 1200）。
  assert.equal(values[values.length - 1], 600);
});

test("cvd provisional ticks do not accumulate", () => {
  const candles = cvdCandles(10);
  const indicator = new ind.CVD({});
  candles.slice(0, -1).forEach((c) => indicator.update(c, true));
  assert.equal(indicator.getSeries()[indicator.getSeries().length - 1], 500);

  const forming = candles[candles.length - 1];
  const tick = { ...forming, takerBuyBase: 95 };
  const values = [];
  for (let i = 0; i < 5; i += 1) values.push(indicator.update(tick, false).value);
  assert.ok(values.every((v) => v === values[0]));
  assert.equal(indicator.getSeries()[indicator.getSeries().length - 1], 500);
  assert.equal(indicator.confirmedTimestamp, candles[candles.length - 2].ts);

  assert.equal(indicator.update(forming, true).value, 600);
});

test("cvd last tick correction equals batch", () => {
  const candles = cvdCandles(10);
  const indicator = new ind.CVD({});
  candles.slice(0, -1).forEach((c) => indicator.update(c, true));

  const last = candles[candles.length - 1];
  indicator.update({ ...last, takerBuyBase: 95 }, false);
  assert.equal(indicator.update(last, true).value, 600);

  const tick = { ...last, takerBuyBase: 105 };
  const result = indicator.update(tick, true);
  assert.equal(result.corrected, true);
  assert.equal(result.value, 610);

  const expected = new ind.CVD({}).warmup([...candles.slice(0, -1), tick]);
  assert.deepEqual(indicator.getSeries(), expected);
});

test("cvd taker change with same OHLCV triggers correction", () => {
  const candles = cvdCandles(10);
  const indicator = new ind.CVD({});
  indicator.warmup(candles);

  const last = candles[candles.length - 1];
  const fixed = { ...last, takerBuyBase: last.takerBuyBase + 10 };
  const result = indicator.update(fixed, true);
  assert.equal(result.corrected, true);
  assert.equal(result.value, 620);
  assert.deepEqual(
    indicator.getSeries(),
    new ind.CVD({}).warmup([...candles.slice(0, -1), fixed]),
  );

  const repeated = indicator.update(fixed, true);
  assert.equal(repeated.committed, false);
  assert.equal(repeated.corrected, false);
});

test("cvd applyCorrection resets state for later updates", () => {
  const candles = cvdCandles(6);
  const indicator = new ind.CVD({});
  indicator.warmup(candles);

  const modified = candles.slice();
  modified[3] = { ...modified[3], takerBuyBase: 100 };
  indicator.applyCorrection(modified, 3);
  const expected = new ind.CVD({}).warmup(modified);
  assert.deepEqual(indicator.getSeries(), expected);

  const extra = {
    ts: 6 * 900000, open: 2, high: 2, low: 2, close: 2, volume: 100,
    quoteVolume: 200, takerBuyBase: 70, takerBuyQuote: 140,
  };
  assert.equal(indicator.update(extra, true).value, expected[expected.length - 1] + 40);
});

// ---------------------------------------------------------------- W2：数据版本 / quality

const ENGINE_IDENTITY = {
  exchange: "binance",
  marketType: "crypto_perp",
  instrumentId: "BTCUSDT",
  timeframe: "15m",
  dataSource: "binance-contract",
};

function longCandles(count = 480) {
  const base = candlesOf(payload.cases.find((c) => c.name === "trend_up"));
  const out = [];
  for (let i = 0; i < count; i += 1) {
    const candle = base[i % base.length];
    out.push({ ...candle, ts: base[0].ts + i * 900000 });
  }
  return out;
}

test("engine data version covers mid-history corrections", () => {
  const candles = longCandles();
  const engine = new ind.IndicatorEngine();
  const specs = [{ name: "ema", params: { period: 21 } }];
  const first = engine.series(ENGINE_IDENTITY, specs, candles)["ema:21"];
  engine.series(ENGINE_IDENTITY, specs, candles);
  assert.equal(engine.stats().hits, 1, "未修正时应命中缓存");

  const corrected = candles.slice();
  const target = corrected[395];
  corrected[395] = { ...target, close: target.close * 1.03 };
  // 旧 dataVersion 只看根数与末根，这两项都没变 —— 旧实现会命中旧结果。
  assert.equal(corrected.length, candles.length);
  assert.deepEqual(corrected[corrected.length - 1], candles[candles.length - 1]);

  const second = engine.series(ENGINE_IDENTITY, specs, corrected)["ema:21"];
  assert.equal(engine.stats().misses, 2, "历史中段修正必须重算");
  assert.notEqual(second.values.at(-1), first.values.at(-1), "修正后末值不得等于旧值");

  const fresh = new ind.IndicatorEngine().series(ENGINE_IDENTITY, specs, corrected)["ema:21"];
  assert.deepEqual(second.values, fresh.values);

  const hitsBefore = engine.stats().hits;
  engine.series(ENGINE_IDENTITY, specs, corrected);
  assert.equal(engine.stats().hits, hitsBefore + 1, "修正后的数据应重新命中缓存");
});

test("engine quality: all-null -> insufficient, partial-null -> partial", () => {
  const candles = longCandles(240);
  const engine = new ind.IndicatorEngine();

  const missingResult = engine.series(
    ENGINE_IDENTITY,
    [{ name: "vwap", params: { mode: "anchored" } }],
    candles,
  );
  const missing = Object.values(missingResult)[0];
  assert.equal(missing.quality, "insufficient", "全 null 不得报 ok");
  assert.match(missing.detail, /anchorTs/);
  assert.ok(missing.values.every((v) => v === null));

  const result = engine.series(
    ENGINE_IDENTITY,
    [{ name: "vwap", params: { mode: "anchored", anchorTs: candles[120].ts } }],
    candles,
  );
  const anchored = result[Object.keys(result)[0]];
  assert.equal(anchored.quality, "partial", "锚点前无数据属于部分覆盖");
  assert.equal(anchored.values[0], null);
  assert.notEqual(anchored.values[120], null, "带合法 anchorTs 必须返回非空值");
  assert.notEqual(anchored.values.at(-1), null);
});

test("engine quality: session fallback is partial with detail", () => {
  const candles = longCandles(240);
  const engine = new ind.IndicatorEngine();
  const fallbackResult = engine.series(
    ENGINE_IDENTITY,
    [{ name: "vwap", params: { mode: "session" } }],
    candles,
  );
  const fallback = Object.values(fallbackResult)[0];
  assert.equal(fallback.quality, "partial", "session 缺市场日历不得报 ok");
  assert.match(fallback.detail, /session_fallback/);
});

test("engine quality: unsupported capability passes through", () => {
  const candles = longCandles(120);
  const engine = new ind.IndicatorEngine();
  const unsupported = engine.series(
    { ...ENGINE_IDENTITY, dataSource: "okx-swap" },
    [{ name: "cvd" }],
    candles,
  )["cvd"];
  assert.equal(unsupported.quality, "unsupported", "UNSUPPORTED 不得降级为 partial");

  const planned = engine.series(ENGINE_IDENTITY, [{ name: "oi" }], candles)["oi"];
  assert.equal(planned.quality, "unsupported");
  assert.match(planned.detail, /尚未接入/);
});

test("engine quality: sparse structure outputs stay ok", () => {
  const candles = longCandles(240);
  const engine = new ind.IndicatorEngine();
  const result = engine.series(ENGINE_IDENTITY, [{ name: "bos" }, { name: "fvg" }], candles);
  assert.equal(result["bos"].quality, "ok", "结构类稀疏输出不算 partial");
  assert.equal(result["fvg"].quality, "ok");
});

test("vwap registry wires anchorTs / sessions and validates them", () => {
  const anchored = ind.REGISTRY.vwap.build({ mode: "anchored", anchorTs: 1704067200000 });
  assert.equal(anchored.anchorTs, 1704067200000);
  assert.throws(() => ind.REGISTRY.vwap.build({ mode: "anchored", anchorTs: -1 }), /anchorTs/);
  assert.throws(() => ind.REGISTRY.vwap.build({ mode: "nope" }), /mode/);
  assert.throws(
    () => ind.REGISTRY.vwap.build({ mode: "session", sessions: [[60, 60]] }),
    /sessions/,
  );
  const session = ind.REGISTRY.vwap.build({ mode: "session", sessions: [[0, 60]] });
  assert.equal(session.sessionFallback, false);
  const fallback = ind.REGISTRY.vwap.build({ mode: "session" });
  assert.equal(fallback.sessionFallback, true);
});
