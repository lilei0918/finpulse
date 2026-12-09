/**
 * 交易通知：动作识别、状态文案与去重。
 *
 * 用户明确要求：**必须一眼看出做了什么、成功还是失败**。
 * 所以标题统一成「开多/开空/平多/平空/撤单 + 标的 + 张数 + 结果」。
 */
const test = require("node:test");
const assert = require("node:assert/strict");

const notify = require("../.tmp-trading-tests/tradeNotify.js");

test("开仓与平仓要能分清（方向 + 是否只减仓）", () => {
  assert.equal(notify.actionLabel("buy", false), "开多");
  assert.equal(notify.actionLabel("sell", false), "开空");
  assert.equal(notify.actionLabel("sell", true), "平多");
  assert.equal(notify.actionLabel("buy", true), "平空");
});

test("标题必须带「做了什么 + 结果」", () => {
  const base = { local_id: "o1", symbol: "BTCUSDT", side: "buy", qty: "2",
    price: "47000", order_type: "limit", reduce_only: false };

  const open = notify.describeStatus({ ...base, to: "FILLED", avg_price: "47100" });
  assert.equal(open.kind, "success");
  assert.equal(open.title, "开多 BTCUSDT 2 张 成交成功");

  const cancel = notify.describeStatus({ ...base, to: "CANCELED" });
  assert.equal(cancel.title, "撤单成功 · BTCUSDT 2 张");
  assert.match(cancel.detail, /原委托：开多 @ 47000/);

  const reject = notify.describeStatus({ ...base, to: "REJECTED", reason: "51008 保证金不足" });
  assert.equal(reject.title, "开多 BTCUSDT 2 张 失败");
  assert.match(reject.detail, /51008/);

  // 平仓方向不能写成开仓
  const close = notify.describeStatus({ ...base, side: "sell", reduce_only: true, to: "FILLED" });
  assert.equal(close.title, "平多 BTCUSDT 2 张 成交成功");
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

  assert.equal(notify.shouldNotify("o3", "CANCELED"), true);
  assert.equal(notify.shouldNotify("o4", "REJECTED"), true);
});

test("内部流程标记不能出现在通知里", () => {
  const base = { local_id: "o9", symbol: "BTCUSDT", side: "sell", qty: "1" };
  assert.equal(notify.describeStatus({ ...base, to: "CANCELED", reason: "cancel response" }).detail,
    "原委托：开空");
  assert.equal(notify.describeStatus({ ...base, to: "REJECTED", reason: "cancel: SubmitRejected" }).detail,
    "风控或交易所拒绝");
  assert.match(notify.describeStatus({ ...base, to: "REJECTED", reason: "51008 保证金不足" }).detail, /51008/);
});

test("本机动作（改单/批量撤单）也能进同一个通知栈", () => {
  const seen = [];
  const off = notify.subscribeNotices((n) => seen.push(n));
  notify.notifyAction({ action: "改单", ok: true, symbol: "BTCUSDT", detail: "47000 · 2 张" });
  notify.notifyAction({ action: "批量撤单", ok: false, detail: "3 笔失败" });
  off();
  assert.equal(seen[0].title, "改单 BTCUSDT 成功");
  assert.equal(seen[0].kind, "success");
  assert.equal(seen[1].title, "批量撤单 失败");
  assert.equal(seen[1].kind, "error");
});
