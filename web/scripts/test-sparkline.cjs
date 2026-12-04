const test = require("node:test");
const assert = require("node:assert/strict");
const {
  appendSparkSample, buildSparkGeometry, connectionBreak, lastSparkSegment, pruneSparkSamples, sparkChange,
  SPARK_MAX_SAMPLES, SPARK_WINDOW_MS,
} = require("../.tmp-sparkline-tests/sparkline.js");

const t0 = 1_700_000_000_000;

test("行情时间去重、窗口淘汰、样本上限与数组引用", () => {
  let samples = [];
  samples = appendSparkSample(samples, { ts: t0, price: 10, source: "s", recvAt: t0 }, t0);
  assert.equal(samples.length, 1);
  const same = appendSparkSample(samples, { ts: t0, price: 11, source: "s", recvAt: t0 }, t0);
  assert.equal(same, samples, "重复行情时间不应改变数组引用");
  const invalid = appendSparkSample(samples, { ts: t0 + 1, price: 0, source: "s", recvAt: t0 + 1 }, t0 + 1);
  assert.equal(invalid, samples);
  const old = appendSparkSample([{ ts: t0, price: 10, source: "s", recvAt: t0 - SPARK_WINDOW_MS - 1 }], { ts: t0 + 1, price: 11, source: "s", recvAt: t0 }, t0);
  assert.equal(old.length, 1);
  let many = [];
  for (let i = 0; i < SPARK_MAX_SAMPLES + 10; i += 1) {
    many = appendSparkSample(many, { ts: t0 + i * 1000, price: 10 + i, source: "s", recvAt: t0 }, t0 + i * 1000);
  }
  assert.equal(many.length, SPARK_MAX_SAMPLES);
  assert.equal(pruneSparkSamples(many, t0 + 1), many, "未淘汰时保持引用");
  const empty = [];
  assert.equal(pruneSparkSamples(empty, t0), empty, "空历史保持引用");

});

test("单点不画线，恒价在中间，断线/换源分段", () => {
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
  const broken = buildSparkGeometry([
    { ts: t0, price: 10, source: "s", recvAt: t0 },
    { ts: t0 + 1000, price: 11, source: "s", recvAt: t0 + 1000 },
    { ts: t0 + 2000, price: 12, source: "s", recvAt: t0 + 2000, break: true },
    { ts: t0 + 3000, price: 13, source: "s", recvAt: t0 + 3000 },
  ], 64, 18, 5000);
  assert.equal(broken.segments.length, 2, "10 秒内断线重连也要靠 break 分段");
});

test("区间涨跌只取最后一个连续同源段", () => {
  const samples = [
    { ts: t0, price: 100, source: "binance", recvAt: t0 },
    { ts: t0 + 1000, price: 110, source: "binance", recvAt: t0 + 1000 },
    { ts: t0 + 2000, price: 1, source: "okx", recvAt: t0 + 2000, break: true },
    { ts: t0 + 3000, price: 2, source: "okx", recvAt: t0 + 3000 },
  ];
  assert.equal(sparkChange(samples), 100);
  assert.equal(lastSparkSegment(samples).length, 2);
  assert.equal(sparkChange([samples[2]]), null);
});

test("缺报价不补零：无效样本不改变历史", () => {
  const history = [{ ts: t0, price: 10, source: "s", recvAt: t0 }];
  assert.equal(appendSparkSample(history, { ts: t0 + 1, price: 0, source: "s", recvAt: t0 + 1 }, t0 + 1), history);
  assert.equal(appendSparkSample(history, { ts: t0 + 1, price: Number.NaN, source: "s", recvAt: t0 + 1 }, t0 + 1), history);
});


test("连接状态变化留下断点，即使采样间隔内完成断开+重连", () => {
  assert.equal(connectionBreak(true, false), true);
  assert.equal(connectionBreak(false, true), true);
  assert.equal(connectionBreak(true, true), false);
  const before = [
    { ts: t0, price: 10, source: "s", recvAt: t0 },
    { ts: t0 + 5000, price: 11, source: "s", recvAt: t0 + 5000 },
  ];
  // 5 秒内断开又重连：下一有效点带 break，首点不足，第二点恢复同段涨跌。
  const after = appendSparkSample(before, { ts: t0 + 8000, price: 12, source: "s", recvAt: t0 + 8000, break: true }, t0 + 8000);
  assert.equal(buildSparkGeometry(after).segments.length, 2);
  assert.equal(sparkChange(after), null);
  const second = appendSparkSample(after, { ts: t0 + 9000, price: 13, source: "s", recvAt: t0 + 9000 }, t0 + 9000);
  assert.equal(sparkChange(second), 100 * (13 / 12 - 1));
});
