/**
 * 收藏页附加行情合并逻辑单测（`node --test`）。
 *
 * 被测代码先由 `tsc -p tsconfig.us-extra-tests.json` 编译到 `.tmp-us-extra-tests/`，
 * 因此这里 require 的是真实运行代码，而不是源码文本。
 *
 * 覆盖防闪烁四条约定：
 * 1. 时段 pre 且本次为空 → 保留上一帧；
 * 2. 时段 closed → 删除；
 * 3. 连续 6 分钟没有新值 → 丢弃；
 * 4. 正股缺少 price → 不产生条目。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const OUT = path.resolve(__dirname, "../.tmp-us-extra-tests");
// 根 package.json 是 ESM，编译产物是 CommonJS；写作用域标记让 Node 按 CJS 解析。
fs.mkdirSync(OUT, { recursive: true });
fs.writeFileSync(path.join(OUT, "package.json"), '{"type":"commonjs"}');

const { mergeUsExtra, STALE_TTL_MS } = require(path.join(OUT, "usExtra.js"));

const NOW = 1_700_000_000_000;
const stockSpec = [{ key: "NVDA.US", kind: "stock" }];
const prevStock = {
  "NVDA.US": {
    kind: "stock",
    premium: null,
    extended: { session: "pre", change_pct: 1.2, price: 123.45 },
    updatedAt: NOW,
  },
};

test("时段 pre 且本次为空 → 保留上一帧", () => {
  const next = mergeUsExtra(prevStock, {
    keys: stockSpec,
    premiumData: null,
    extendedData: { session: "pre", items: {} },
    now: NOW + 15_000,
  });
  assert.deepEqual(next["NVDA.US"], prevStock["NVDA.US"]);
});

test("请求失败（extendedData 为 null）→ 保留上一帧", () => {
  const next = mergeUsExtra(prevStock, {
    keys: stockSpec,
    premiumData: null,
    extendedData: null,
    now: NOW + 15_000,
  });
  assert.deepEqual(next["NVDA.US"], prevStock["NVDA.US"]);
});

test("时段 closed → 删除条目", () => {
  const next = mergeUsExtra(prevStock, {
    keys: stockSpec,
    premiumData: null,
    extendedData: { session: "closed", items: {} },
    now: NOW + 15_000,
  });
  assert.equal(next["NVDA.US"], undefined);
});

test("时段 regular → 删除条目（扩展时段确实结束）", () => {
  const next = mergeUsExtra(prevStock, {
    keys: stockSpec,
    premiumData: null,
    extendedData: { session: "regular", items: {} },
    now: NOW + 15_000,
  });
  assert.equal(next["NVDA.US"], undefined);
});

test("连续 6 分钟没有新值 → 丢弃", () => {
  const next = mergeUsExtra(prevStock, {
    keys: stockSpec,
    premiumData: null,
    extendedData: { session: "pre", items: {} },
    now: NOW + STALE_TTL_MS + 60_000,
  });
  assert.equal(next["NVDA.US"], undefined);
});

test("正股缺少 price → 不产生条目", () => {
  const next = mergeUsExtra({}, {
    keys: stockSpec,
    premiumData: null,
    extendedData: {
      session: "pre",
      items: { "NVDA.US": { session: "pre", change_pct: 1.2 } },
    },
    now: NOW,
  });
  assert.equal(next["NVDA.US"], undefined);
});

test("正股有效扩展行情 → 写入 price / change_pct", () => {
  const next = mergeUsExtra({}, {
    keys: stockSpec,
    premiumData: null,
    extendedData: {
      session: "pre",
      items: { "NVDA.US": { session: "pre", change_pct: 0.8, price: 120.5 } },
    },
    now: NOW,
  });
  assert.deepEqual(next["NVDA.US"], {
    kind: "stock",
    premium: null,
    extended: { session: "pre", change_pct: 0.8, price: 120.5 },
    updatedAt: NOW,
  });
});

test("合约取相对正股涨跌幅，无文字标签口径依赖", () => {
  const next = mergeUsExtra({}, {
    keys: [{ key: "NVDAUSDT.PERP", kind: "contract" }],
    premiumData: { items: { "NVDAUSDT.PERP": { premium_pct: 1.23 } } },
    extendedData: { session: "pre", items: {} },
    now: NOW,
  });
  assert.deepEqual(next["NVDAUSDT.PERP"], {
    kind: "contract",
    premium: 1.23,
    extended: null,
    updatedAt: NOW,
  });
});
