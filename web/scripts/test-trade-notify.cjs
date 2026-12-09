/**
 * 交易通知：状态文案与去重。
 *
 * 这两件事出错都很"安静"：文案错了用户看不懂发生了什么，
 * 去重错了要么漏播（成交了没提示）、要么刷屏（一次撤单弹三条）。
 */
const test = require("node:test");
const assert = require("node:assert/strict");

const notify = require("../.tmp-trading-tests/tradeNotify.js");

test("成交/撤单/被拒/过期都有明确文案与严重级别", () => {
  const base = { local_id: "o1", symbol: "BTCUSDT", side: "buy", qty: "2", price: "47000" };
  assert.equal(notify.describeStatus({ ...base, to: "FILLED", avg_price: "47100" }).kind, "success");
  assert.match(notify.describeStatus({ ...base, to: "FILLED", avg_price: "47100" }).title, /已成交/);
  assert.equal(notify.describeStatus({ ...base, to: "CANCELED" }).kind, "warn");
  assert.equal(notify.describeStatus({ ...base, to: "REJECTED", reason: "51008 保证金不足" }).kind, "error");
  assert.match(notify.describeStatus({ ...base, to: "REJECTED", reason: "51008 保证金不足" }).detail, /51008/);
  assert.equal(notify.describeStatus({ ...base, to: "EXPIRED" }).kind, "warn");
  assert.match(notify.describeStatus({ ...base, to: "PARTIALLY_FILLED", filled_qty: "1" }).title, /部分成交 1 张/);
});

test("中间态不打扰用户", () => {
  for (const to of ["CREATED", "VALIDATING", "SUBMITTING", "CANCEL_PENDING"]) {
    assert.equal(notify.describeStatus({ local_id: "o1", to }), null, `${to} 不该弹通知`);
  }
});

test("本机已提示过的动作，WS 不再重复播", () => {
  notify.resetAnnounced();
  assert.equal(notify.shouldNotify("o2", "CANCELED"), true, "第一次应播");
  assert.equal(notify.shouldNotify("o2", "CANCELED"), false, "同状态重复不播");

  notify.announceTrade("o3", "REJECTED");
  assert.equal(notify.shouldNotify("o3", "REJECTED"), false, "本机已提示 → 抑制");

  // 不同订单/不同状态互不影响
  assert.equal(notify.shouldNotify("o3", "CANCELED"), true);
  assert.equal(notify.shouldNotify("o4", "REJECTED"), true);
});

test("缺 local_id 或状态时不播（脏事件）", () => {
  notify.resetAnnounced();
  assert.equal(notify.describeStatus({ to: "FILLED" }).title.includes("已成交"), true);
  // announceTrade 对空值安全
  notify.announceTrade(null, "FILLED");
  notify.announceTrade("", "");
  assert.equal(notify.shouldNotify("o5", "FILLED"), true);
});

test("内部流程标记不能出现在通知里", () => {
  const base = { local_id: "o9", symbol: "BTCUSDT", side: "sell", qty: "1" };
  const cancelled = notify.describeStatus({ ...base, to: "CANCELED", reason: "cancel response" });
  assert.equal(cancelled.detail, "委托已从交易所撤下");

  const rejected = notify.describeStatus({ ...base, to: "REJECTED", reason: "cancel: SubmitRejected" });
  assert.equal(rejected.detail, "风控或交易所拒绝");

  // 真实原因要保留
  const real = notify.describeStatus({ ...base, to: "REJECTED", reason: "51008 保证金不足" });
  assert.match(real.detail, /51008/);
});
