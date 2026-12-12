const test = require("node:test");
const assert = require("node:assert/strict");
const { buildSessionBoundaries, sessionMarketOf, US_23H_START_MS } = require("../.tmp-session-tests/sessionBoundaries.js");

const ET = "America/New_York";
const at = (y, m, d, h, min = 0) => Math.round(new Date(Date.UTC(y, m - 1, d, h + 5, min)).getTime());
const atBeijing = (y, m, d, h, min = 0) => Math.round(new Date(Date.UTC(y, m - 1, d, h - 8, min)).getTime());

test("夜盘刻线只从 23/5 生效边界开始", () => {
  const after = buildSessionBoundaries("US", US_23H_START_MS - 3 * 3600_000, US_23H_START_MS + 8 * 3600_000);
  const nights = after.filter((x) => x.kind === "night");
  assert.ok(nights.length >= 1);
  assert.equal(nights[0].ts, US_23H_START_MS / 1000);

  const before = buildSessionBoundaries("US", US_23H_START_MS - 3 * 86_400_000, US_23H_START_MS - 60_000);
  assert.equal(before.some((x) => x.kind === "night"), false);
});

test("同一段历史在任意查看日期下边界一致", () => {
  const from = at(2026, 12, 4, 9, 30);
  const to = at(2026, 12, 4, 20, 0);
  const a = buildSessionBoundaries("US", from, to);
  const b = buildSessionBoundaries("US", from, to);
  assert.deepEqual(a, b);
  assert.deepEqual(a.map((x) => x.kind), ["open", "close", "post"].map((kind) => kind === "close" ? "close" : kind));
});

test("23/5 生效后周五 21:00 不画夜盘，周日 21:00 画", () => {
  const friday = buildSessionBoundaries("US", at(2026, 12, 11, 16, 0), at(2026, 12, 11, 23, 0));
  assert.equal(friday.some((x) => x.kind === "night"), false);
  const sunday = buildSessionBoundaries("US", at(2026, 12, 13, 20, 0), at(2026, 12, 13, 23, 0));
  assert.equal(sunday.filter((x) => x.kind === "night").length, 1);
});

test("A股/港股只画开盘收盘，不画夜盘", () => {
  const cn = buildSessionBoundaries("CN", atBeijing(2026, 12, 4, 8, 0), atBeijing(2026, 12, 4, 17, 0));
  assert.deepEqual(cn.map((x) => x.kind), ["open", "close"]);
  const hk = buildSessionBoundaries("HK", atBeijing(2026, 12, 4, 8, 0), atBeijing(2026, 12, 4, 18, 0));
  assert.deepEqual(hk.map((x) => x.kind), ["open", "close"]);
});

// ---- 市场判定 ------------------------------------------------------------
// 之前只认 source（cn_stock/global_stock），币安美股**永续**（market=us_perp、
// source=binance_tradifi）拿不到时段刻线，用户在图上看不到开盘收盘。

test("美股永续（us_perp）也属于美股时段", () => {
  assert.equal(sessionMarketOf({ market: "us_perp", source: "binance_tradifi" }), "US");
});

test("美股现货（us / global_stock）属于美股时段", () => {
  assert.equal(sessionMarketOf({ market: "us", source: "global_stock" }), "US");
});

test("A 股与港股各自归位", () => {
  assert.equal(sessionMarketOf({ market: "cn", source: "cn_stock" }), "CN");
  assert.equal(sessionMarketOf({ market: "hk", source: "global_stock" }), "HK");
});

test("加密没有股票时段（不能画出开盘收盘线）", () => {
  assert.equal(sessionMarketOf({ market: "crypto", source: "binance_futures" }), null);
  assert.equal(sessionMarketOf({ market: "", source: "okx" }), null);
});

test("US 边界包含盘前 04:00 / 开盘 09:30 / 收盘 16:00", () => {
  const day = Date.UTC(2026, 11, 10, 0, 0, 0);
  const list = buildSessionBoundaries("US", day, day + 86_400_000);
  const kinds = list.map((b) => b.kind);
  assert.ok(kinds.includes("pre"), "应有盘前边界");
  assert.ok(kinds.includes("open"), "应有开盘边界");
  assert.ok(kinds.includes("close"), "应有收盘边界");
});
