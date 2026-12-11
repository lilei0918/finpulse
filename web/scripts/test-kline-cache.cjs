/**
 * klineCache 数据新鲜度/有界性回归。
 * 假时钟与注入 fetcher，不依赖浏览器或后端。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const {
  createKlineCache, klineCacheKey, shouldReuseHistory,
} = require("../.tmp-trading-tests/klineCache.js");

const item = { source: "binance_futures", symbol: "BTCUSDT" };
const result = (close) => ({ bars: [[0, close, close, close, close, 1]], source: "binance", cache: null });

test("5 秒尾部变化必须绕过过期缓存", async () => {
  let now = 0;
  let close = 100;
  let calls = 0;
  const cache = createKlineCache({
    now: () => now,
    ttlMs: 5_000,
    fetcher: async () => { calls += 1; return result(close); },
  });
  assert.equal((await cache.fetch(item, "15m", 500)).bars[0][4], 100);
  close = 110;
  now = 4_999;
  assert.equal((await cache.fetch(item, "15m", 500)).bars[0][4], 100);
  assert.equal(calls, 1);
  now = 5_000;
  assert.equal((await cache.fetch(item, "15m", 500)).bars[0][4], 110);
  assert.equal(calls, 2);
  now = 119_000;
  close = 120;
  assert.equal((await cache.fetch(item, "15m", 500)).bars[0][4], 120);
});

test("尾部轮询/retry/补洞不得使用历史缓存", () => {
  assert.equal(shouldReuseHistory(true, 0, 0), true);
  assert.equal(shouldReuseHistory(false, 0, 0), false, "5s 尾巴不允许缓存");
  assert.equal(shouldReuseHistory(true, 1, 0), false, "retry 不允许缓存");
  assert.equal(shouldReuseHistory(true, 0, 1), false, "补洞不允许缓存");
});

test("缓存 key 含数据源、标的、周期与数量", () => {
  assert.equal(klineCacheKey(item, "15m", 500), "binance_futures|BTCUSDT|15m|500");
  assert.notEqual(klineCacheKey(item, "1m", 500), klineCacheKey(item, "15m", 500));
  assert.notEqual(klineCacheKey({ ...item, source: "okx" }, "15m", 500),
    klineCacheKey(item, "15m", 500));
  assert.notEqual(klineCacheKey(item, "15m", 24), klineCacheKey(item, "15m", 500));
});

test("有界 LRU：超过上限淘汰最旧，命中会刷新", async () => {
  const cache = createKlineCache({ maxEntries: 2, ttlMs: 1000, now: () => 0,
    fetcher: async (it, interval) => ({ ...result(1), source: it.source + interval }) });
  await cache.fetch(item, "1m", 1);
  await cache.fetch(item, "5m", 1);
  await cache.fetch(item, "1m", 1); // 1m becomes most recent
  await cache.fetch(item, "15m", 1);
  assert.equal(cache.size(), 2);
  const again = await cache.fetch(item, "1m", 1);
  assert.equal(again.cache, "client-memory");
});

test("并发同 key 不破坏缓存，取消的请求不写缓存", async () => {
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  let calls = 0;
  const cache = createKlineCache({
    now: () => 0,
    fetcher: async () => { calls += 1; await gate; return result(calls); },
  });
  const a = cache.fetch(item, "15m", 500);
  const b = cache.fetch(item, "15m", 500);
  release();
  const [ra, rb] = await Promise.all([a, b]);
  assert.equal(calls, 2);
  assert.equal(ra.bars.length, 1);
  assert.equal(rb.bars.length, 1);
  assert.equal(cache.size(), 1);

  const aborted = new AbortController();
  aborted.abort();
  const failing = createKlineCache({
    now: () => 0,
    fetcher: async (_item, _interval, _limit, signal) => {
      if (signal?.aborted) throw new Error("aborted");
      return result(1);
    },
  });
  await assert.rejects(() => failing.fetch(item, "15m", 500, aborted.signal));
  assert.equal(failing.size(), 0);
});

test("同一根：请求开始后到达的 WS 优先于 REST，旧 WS 不覆盖 REST", () => {
  const { preferLiveOverRest } = require("../.tmp-trading-tests/klineFreshness.js");
  const rest = { time: 100, open: 1, high: 2, low: 1, close: 100, volume: 1 };
  const live = { ...rest, close: 110 };
  assert.equal(preferLiveOverRest(rest, live, 1000, 1000).close, 110);
  assert.equal(preferLiveOverRest(rest, live, 999, 1000).close, 100);
  assert.equal(preferLiveOverRest(rest, null, 1000, 1000).close, 100);
  assert.equal(preferLiveOverRest(rest, { ...live, time: 101 }, 1000, 1000).close, 100);
  // 跨根由 Chart 的 seam/backfill 处理；这里保证不同时间不会被错误合并。
  assert.equal(preferLiveOverRest(rest, { ...live, time: 99 }, 1000, 1000).time, 100);
});

test("绕过读取的新鲜历史可写回，供布局恢复复用", async () => {
  const cache = createKlineCache({ ttlMs: 1000, now: () => 0,
    fetcher: async () => result(1) });
  assert.equal(cache.size(), 0);
  cache.remember(item, "15m", 500, result(110));
  assert.equal(cache.size(), 1);
  const hit = await cache.fetch(item, "15m", 500);
  assert.equal(hit.bars[0][4], 110);
  assert.equal(hit.cache, "client-memory");
});

test("加载器：5s/119s 尾部新鲜，retry 与补洞绕过，布局历史复用快照", async () => {
  const { createKlineLoader } = require("../.tmp-trading-tests/klineCache.js");
  let now = 0;
  let close = 100;
  let calls = 0;
  const cache = createKlineCache({ now: () => now, ttlMs: 120_000,
    fetcher: async () => result(100) });
  const load = createKlineLoader(cache, async () => { calls += 1; return result(close); });
  const mode = (history, retry = 0, klineEpoch = 0) => ({ history, retry, klineEpoch });

  assert.equal((await load(item, "15m", 500, mode(true))).bars[0][4], 100);
  close = 110; now = 5_000;
  assert.equal((await load(item, "15m", 500, mode(false))).bars[0][4], 110);
  assert.equal(calls, 1, "5s 尾部必须直连");
  close = 120; now = 119_000;
  assert.equal((await load(item, "15m", 500, mode(false))).bars[0][4], 120);
  assert.equal(calls, 2, "119s 尾部必须直连");
  // 布局恢复允许复用 120s 内的历史快照（只用于恢复，不用于尾部）。
  assert.equal((await load(item, "15m", 500, mode(true))).bars[0][4], 100);
  assert.equal(calls, 2);
  close = 130;
  assert.equal((await load(item, "15m", 500, mode(true, 1))).bars[0][4], 130, "retry 必须直连");
  close = 140;
  assert.equal((await load(item, "15m", 500, mode(true, 0, 1))).bars[0][4], 140, "补洞必须直连");
  // 非 WS 源同样适用：source 进入 key，不跨源复用。
  const spot = { source: "binance_spot", symbol: "BTCUSDT" };
  close = 150;
  assert.equal((await load(spot, "15m", 500, mode(false))).bars[0][4], 150);
});

test("尾部成功响应合并进历史快照，布局恢复不再触发补洞", async () => {
  const cache = createKlineCache({ now: () => 0, ttlMs: 120_000,
    fetcher: async () => result(100) });
  const history = {
    bars: [[0, 100, 100, 100, 100, 1], [60_000, 100, 100, 100, 100, 1]],
    source: "binance", cache: null,
  };
  cache.remember(item, "15m", 5000, history);
  cache.mergeTail(item, "15m", [[120_000, 110, 110, 110, 110, 2]]);
  const hit = await cache.fetch(item, "15m", 5000);
  assert.equal(hit.cache, "client-memory");
  // 保持原窗口长度，最旧一根被挤出。
  assert.deepEqual(hit.bars.map((b) => b[0]), [60_000, 120_000]);
  assert.equal(hit.bars[1][4], 110);
  // 不存在的 key 不应凭空创建。
  assert.equal(cache.size(), 1);
});

test("无 WS 数据、cachedAt 与 force 恢复的保护", async () => {
  const { shouldReuseHistory, createKlineLoader, createKlineCache } = require("../.tmp-trading-tests/klineCache.js");
  const { preferLiveOverRest } = require("../.tmp-trading-tests/klineFreshness.js");
  const rest = { time: 100, open: 1, high: 2, low: 1, close: 100, volume: 1 };
  const live = { ...rest, close: 110 };
  // 首个 WS 柱未到：REST 必须原样通过，不得访问 undefined.receivedAt。
  assert.equal(preferLiveOverRest(rest, null, 0, 1000).close, 100);
  // 缓存快照时间晚于 WS：REST 更新；WS 晚于快照：WS 更新。
  assert.equal(preferLiveOverRest(rest, live, 900, 1000).close, 100);
  assert.equal(preferLiveOverRest(rest, live, 1100, 1000).close, 110);
  // 换源/断流 force 必须绕过缓存。
  assert.equal(shouldReuseHistory(true, 0, 0), true);
  assert.equal(shouldReuseHistory(true, 0, 0, true), false);

  let calls = 0;
  const cache = createKlineCache({ now: () => 0, ttlMs: 120_000, fetcher: async () => result(100) });
  cache.remember(item, "15m", 500, result(100));
  const load = createKlineLoader(cache, async () => { calls += 1; return result(120); });
  assert.equal((await load(item, "15m", 500, { history: true, retry: 0, klineEpoch: 0, force: true })).bars[0][4], 120);
  assert.equal(calls, 1);
});

test("缓存命中带 cachedAt，布局恢复可判断 WS 是否更新", async () => {
  const cache = createKlineCache({ now: () => 1234, ttlMs: 120_000, fetcher: async () => result(100) });
  cache.remember(item, "15m", 500, result(100));
  const hit = await cache.fetch(item, "15m", 500);
  assert.equal(hit.cachedAt, 1234);
  assert.equal(hit.cache, "client-memory");
});

test("同根：WS 覆盖 REST 后缓存写回有效值，重挂不退回原始 REST", async () => {
  const { createKlineCache, createKlineLoader, klineCacheKey } = require("../.tmp-trading-tests/klineCache.js");
  let now = 0;
  const cache = createKlineCache({ now: () => now, ttlMs: 120_000, fetcher: async () => result(100) });
  const load = createKlineLoader(cache, async () => result(100));
  // 初次历史：loader 先写原始 REST 100。
  await load(item, "15m", 500, { history: true, retry: 0, klineEpoch: 0 });
  // Chart 应用在途 WS 110 后，把有效末根写回缓存（模拟 Chart.tsx 的处理）。
  cache.remember(item, "15m", 500, result(110));
  now = 1000;
  const restored = await cache.fetch(item, "15m", 500);
  assert.equal(restored.bars[0][4], 110, "重挂必须读到 WS 后的有效值");
  assert.equal(klineCacheKey(item, "15m", 500), "binance_futures|BTCUSDT|15m|500");
});

test("来源隔离：OKX 尾部不能写入/污染 Binance 历史", async () => {
  const { createKlineCache, klineSourceFamily } = require("../.tmp-trading-tests/klineCache.js");
  const fresh = require("../.tmp-trading-tests/klineFreshness.js");
  const { liveSourceForItem, restSupportsBinanceWs } = fresh;
  assert.equal(klineSourceFamily("okx-swap"), "okx");
  assert.equal(klineSourceFamily("binance-contract-stream"), "binance");
  assert.equal(liveSourceForItem("binance_futures"), "binance-contract");
  assert.equal(liveSourceForItem("binance_tradifi"), "binance-contract");
  assert.equal(liveSourceForItem("binance_spot"), null);
  assert.equal(liveSourceForItem("okx"), null);
  assert.equal(restSupportsBinanceWs("okx-swap"), false);
  assert.equal(restSupportsBinanceWs("binance-local"), true);

  const cache = createKlineCache({ now: () => 0, ttlMs: 120_000,
    fetcher: async () => result(100) });
  cache.remember(item, "15m", 20000, { ...result(100), source: "binance-contract" });
  cache.mergeTail(item, "15m", [[0, 106, 106, 106, 106, 1]], "okx-swap");
  // 换源尾部会失效其他长度的旧来源快照，而不是把 106 写进去或继续冒充 Binance。
  assert.equal(cache.size(), 0, "OKX 尾部后旧 Binance 20000 档应失效");

  // 真正切到 OKX：写入 OKX 快照会失效同标的不同长度旧来源。
  cache.remember(item, "15m", 5000, { ...result(106), source: "okx-swap" });
  assert.equal(cache.size(), 1, "换源后旧 Binance 20000 快照应失效");
  const okx = await cache.fetch(item, "15m", 5000);
  assert.equal(okx.bars[0][4], 106);
  cache.mergeTail(item, "15m", [[60_000, 107, 107, 107, 107, 1]], "okx-swap");
  assert.equal((await cache.fetch(item, "15m", 5000)).bars[0][4], 107);
  assert.equal(fresh.candleToBar({
    raw: [0, 1, 2, 1, 1, 3, 77, 9, 88, 11], time: 100,
    open: 2, high: 3, low: 1, close: 2.5, volume: 4,
  })[6], 77);
  assert.equal(fresh.candleToBar({
    raw: [0, 1, 2, 1, 1, 3, 77, 9, 88, 11], time: 100,
    open: 2, high: 3, low: 1, close: 2.5, volume: 4,
  })[9], 11);
});

test("P2 写回保留供应商原始行：收盘时间/成交笔数/尾列不被覆盖", () => {
  const { candleToBar } = require("../.tmp-trading-tests/klineFreshness.js");
  const raw = [1000, 1, 2, 1, 1.5, 3, 77, 9, 88, 11, 22, 33];
  const bar = candleToBar({ raw, time: 2, open: 2, high: 3, low: 1.5, close: 2.5, volume: 4 });
  assert.equal(bar[0], 2000);
  assert.deepEqual(bar.slice(1, 6), [2, 3, 1.5, 2.5, 4]);
  assert.equal(bar[6], 77, "成交笔数不能变成 0");
  assert.equal(bar[8], 88, "未修正尾列保持");
  assert.equal(bar[11], 33, "第 11 列保持");
});

test("迟到响应来源守卫：请求/响应/当前来源必须同族", () => {
  const { sourceStillValid } = require("../.tmp-trading-tests/klineFreshness.js");
  assert.equal(sourceStillValid("binance-contract-stream", "binance-contract", "binance-local"), true);
  assert.equal(sourceStillValid("binance-contract-stream", "binance-contract", "okx-swap"), false);
  assert.equal(sourceStillValid(null, "binance-contract", "okx-swap"), false);
  assert.equal(sourceStillValid("okx-swap", "okx-swap", "okx-swap"), true);
  assert.equal(sourceStillValid("binance-contract-stream", "okx-swap", "okx-swap"), true,
    "请求期间后端切到 OKX 兜底应接受");
  assert.equal(sourceStillValid("binance-contract-stream", "binance-contract", "okx-swap"), false);
});
