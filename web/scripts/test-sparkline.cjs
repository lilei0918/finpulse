const test = require("node:test");
const assert = require("node:assert/strict");
const {
  appendSparkSample, buildSparkGeometry, SPARK_MAX_SAMPLES, SPARK_WINDOW_MS,
} = require("../.tmp-sparkline-tests/sparkline.js");

const t0 = 1_700_000_000_000;

test("行情时间去重、窗口淘汰与样本上限", () => {
  let samples = [];
  samples = appendSparkSample(samples, { ts: t0, price: 10, source: "s", recvAt: t0 }, t0);
  assert.equal(samples.length, 1);
  const same = appendSparkSample(samples, { ts: t0, price: 11, source: "s", recvAt: t0 }, t0);
  assert.equal(same.length, 1);
  assert.equal(same[0].price, 10);
  const old = appendSparkSample([{ ts: t0, price: 10, source: "s", recvAt: t0 - SPARK_WINDOW_MS - 1 }], { ts: t0 + 1, price: 11, source: "s", recvAt: t0 }, t0);
  assert.equal(old.length, 1);
  let many = [];
  for (let i = 0; i < SPARK_MAX_SAMPLES + 10; i += 1) {
    many = appendSparkSample(many, { ts: t0 + i * 1000, price: 10 + i, source: "s", recvAt: t0 }, t0 + i * 1000);
  }
  assert.equal(many.length, SPARK_MAX_SAMPLES);
});

test("单点不画线，恒价在中间，断线和换源分段", () => {
  assert.deepEqual(buildSparkGeometry([{ ts: t0, price: 10, source: "s", recvAt: t0 }]).segments, []);
  const flat = buildSparkGeometry([
    { ts: t0, price: 10, source: "s", recvAt: t0 },
    { ts: t0 + 1000, price: 10, source: "s", recvAt: t0 + 1000 },
  ]);
  assert.equal(flat.segments.length, 1);
  assert.equal(flat.segments[0].every((point) => point.y === 9), true);
  const gap = buildSparkGeometry([
    { ts: t0, price: 10, source: "s", recvAt: t0 },
    { ts: t0 + 1000, price: 11, source: "s", recvAt: t0 + 1000 },
    { ts: t0 + 20_000, price: 12, source: "s", recvAt: t0 + 20_000 },
    { ts: t0 + 21_000, price: 13, source: "other", recvAt: t0 + 21_000 },
  ], 64, 18, 5000);
  assert.equal(gap.segments.length, 3);
});

test("缺报价不补零：无效样本不改变历史", () => {
  const history = [{ ts: t0, price: 10, source: "s", recvAt: t0 }];
  assert.deepEqual(appendSparkSample(history, { ts: t0 + 1, price: 0, source: "s", recvAt: t0 + 1 }, t0 + 1), history);
  assert.deepEqual(appendSparkSample(history, { ts: t0 + 1, price: Number.NaN, source: "s", recvAt: t0 + 1 }, t0 + 1), history);
});
