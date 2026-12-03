/**
 * 命令面板 / 异动条的纯逻辑单测（`node --test`）。
 *
 * 被测代码先由 `tsc -p tsconfig.search-tests.json` 编译到 `.tmp-search-tests/`，
 * 因此这里 require 的是编译产物，测试的是真实运行代码而不是源码文本。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const OUT = path.resolve(__dirname, "../.tmp-search-tests");
// `package.json` 里的 `"type": "module"` 会让 `.tmp-search-tests/*.js` 被当成 ESM，
// 而 `tsc` 按 CommonJS 输出。写一个作用域标记让 Node 按 CJS 解析这个编译产物目录
// （目录本身在 .gitignore 里，不提交）。
fs.mkdirSync(OUT, { recursive: true });
fs.writeFileSync(path.join(OUT, "package.json"), '{"type":"commonjs"}');

const { pinyinInitials, PINYIN_OVERRIDES } = require(path.join(OUT, "pinyin.js"));
const {
  scoreMatch,
  rankRows,
  SCORE_CODE_EXACT,
  SCORE_CODE_PREFIX,
  SCORE_LABEL_EXACT,
  SCORE_CODE_CONTAINS,
  SCORE_LABEL_PREFIX,
  SCORE_INITIALS_PREFIX,
  SCORE_LABEL_CONTAINS,
  SCORE_FUZZY,
} = require(path.join(OUT, "fuzzy.js"));
const {
  TurnoverTracker,
  topMovers,
  BASE_WINDOW_MS,
  SAMPLE_WINDOW_MS,
} = require(path.join(OUT, "movers.js"));

// ---------------------------------------------------------------------------
// pinyin
// ---------------------------------------------------------------------------

test("拼音首字母：常见标的名", () => {
  assert.equal(pinyinInitials("英伟达"), "ywd");
  assert.equal(pinyinInitials("贵州茅台"), "gzmt");
  assert.equal(pinyinInitials("腾讯控股"), "txkg");
  assert.equal(pinyinInitials("比特币"), "btb");
  assert.equal(pinyinInitials("苹果"), "pg");
});

test("拼音首字母：多音字走覆盖表", () => {
  assert.equal(pinyinInitials("工商银行"), "gsyh");
  assert.equal(PINYIN_OVERRIDES["工商银行"], "gsyh");
  // 未收录的词仍按单字主读音，允许与正确读音不同，但必须稳定。
  assert.equal(pinyinInitials("中国平安"), "zgpa");
});

test("拼音首字母：保留 ASCII 代码、跳过标点", () => {
  assert.equal(pinyinInitials("NVDA 英伟达"), "nvdaywd");
  assert.equal(pinyinInitials("0700 · 腾讯"), "0700tx");
  assert.equal(pinyinInitials(""), "");
  assert.equal(pinyinInitials("——"), "");
});

// ---------------------------------------------------------------------------
// fuzzy
// ---------------------------------------------------------------------------

const NVDA = {
  key: "NVDAUSDT.PERP",
  symbol: "NVDAUSDT",
  label: "英伟达",
  initials: pinyinInitials("英伟达"),
};

test("评分梯度：8 档逐档命中", () => {
  assert.equal(scoreMatch("NVDAUSDT", NVDA), SCORE_CODE_EXACT);
  assert.equal(scoreMatch("nvda", NVDA), SCORE_CODE_PREFIX);
  assert.equal(scoreMatch("英伟达", NVDA), SCORE_LABEL_EXACT);
  assert.equal(scoreMatch("usdt", NVDA), SCORE_CODE_CONTAINS);
  assert.equal(scoreMatch("英伟", NVDA), SCORE_LABEL_PREFIX);
  assert.equal(scoreMatch("ywd", NVDA), SCORE_INITIALS_PREFIX);
  assert.equal(scoreMatch("伟达", NVDA), SCORE_LABEL_CONTAINS);
  const fuzzy = scoreMatch("nvt", NVDA);
  assert.ok(fuzzy != null && fuzzy > 0 && fuzzy <= SCORE_FUZZY, `子序列模糊分应在 (0, 100]，实际 ${fuzzy}`);
});

test("评分梯度：全不中返回 null，空查询返回 null", () => {
  assert.equal(scoreMatch("zzzz", NVDA), null);
  assert.equal(scoreMatch("", NVDA), null);
  assert.equal(scoreMatch("   ", NVDA), null);
});

test("rankRows：按分数降序、同分保留原顺序、按 limit 截断", () => {
  const rows = [
    { key: "A", symbol: "AAPLUSDT", label: "苹果", initials: "pg" },
    { key: "B", symbol: "AAPL2", label: "苹果二号", initials: "pgeh" },
    { key: "C", symbol: "MSFTUSDT", label: "微软", initials: "wr" },
  ];
  const ranked = rankRows(rows, "aapl", 2);
  assert.deepEqual(ranked.map((row) => row.key), ["A", "B"]);
  assert.deepEqual(rankRows(rows, "aapl", 0), []);
  assert.deepEqual(rankRows(rows, "zzz", 10), []);

  // 同分（都是中文名前缀 500）时保持传入顺序。
  const ties = [
    { key: "T1", symbol: "X1USDT", label: "苹果一号", initials: "pgyh" },
    { key: "T2", symbol: "X2USDT", label: "苹果二号", initials: "pgeh" },
  ];
  assert.deepEqual(rankRows(ties, "苹果", 5).map((row) => row.key), ["T1", "T2"]);
  // 同一输入重复调用结果一致（面板重渲染不抖动）。
  assert.deepEqual(rankRows(ties, "苹果", 5), rankRows(ties, "苹果", 5));
});

// ---------------------------------------------------------------------------
// TurnoverTracker
// ---------------------------------------------------------------------------

test("成交额增量：无 5 分钟基准时返回空对象", () => {
  const tracker = new TurnoverTracker();
  const t0 = 1_000_000;
  tracker.sample(t0, { A: 100 });
  tracker.sample(t0 + 60_000, { A: 150 });
  assert.deepEqual(tracker.delta(t0 + 60_000), {}, "冷启动 1 分钟内没有 5 分钟基准");
});

test("成交额增量：基准落在 [5min, 6min] 时给出差值", () => {
  const tracker = new TurnoverTracker();
  const t0 = 5_000_000;
  tracker.sample(t0, { A: 100, B: 200 });
  tracker.sample(t0 + 240_000, { A: 400, B: 500 });
  tracker.sample(t0 + BASE_WINDOW_MS, { A: 500, B: 800 });
  const delta = tracker.delta(t0 + BASE_WINDOW_MS);
  assert.deepEqual(delta, { A: 400, B: 600 });
});

test("成交额增量：基准过旧（> 6 分钟）不再参与", () => {
  const tracker = new TurnoverTracker();
  const t0 = 9_000_000;
  tracker.sample(t0, { A: 100 });
  tracker.sample(t0 + SAMPLE_WINDOW_MS + 60_000, { A: 900 });
  assert.deepEqual(tracker.delta(t0 + SAMPLE_WINDOW_MS + 60_000), {});
});

test("成交额增量：过密采样被节流，窗口有界", () => {
  const tracker = new TurnoverTracker();
  const t0 = 12_000_000;
  tracker.sample(t0, { A: 1 });
  tracker.sample(t0 + 1_000, { A: 2 }); // < 4s，丢弃
  assert.equal(tracker.size, 1);
  for (let i = 1; i <= 200; i += 1) tracker.sample(t0 + i * 4_000, { A: i });
  assert.ok(tracker.size <= 95, `6 分钟窗口内采样应有界，实际 ${tracker.size}`);
  // 最新值与 5 分钟前基准之差必须能算出来。
  const now = t0 + 200 * 4_000;
  const delta = tracker.delta(now);
  assert.equal(typeof delta.A, "number");
});

test("成交额增量：只统计两边都有的 key", () => {
  const tracker = new TurnoverTracker();
  const t0 = 20_000_000;
  tracker.sample(t0, { A: 10 });
  tracker.sample(t0 + BASE_WINDOW_MS, { A: 30, B: 5 });
  assert.deepEqual(tracker.delta(t0 + BASE_WINDOW_MS), { A: 20 });
});

// ---------------------------------------------------------------------------
// topMovers
// ---------------------------------------------------------------------------

function mover(key, change5m, surge, turnover = 1_000_000) {
  return { key, symbol: key, label: key, change5m, turnover, surge };
}

test("异动排序：pin 在最前且不重复出现", () => {
  const rows = [mover("A", 1.0, 0.01), mover("B", -3.0, 0.02), mover("C", 2.0, null)];
  const result = topMovers(rows, ["C"], 3, 2);
  assert.equal(result[0].input.key, "C");
  assert.equal(result[0].pinned, true);
  assert.equal(result.filter((row) => row.input.key === "C").length, 1);
});

test("异动排序：|change_5m| 降序取前 3，null 不参与", () => {
  const rows = [
    mover("A", 1.0, null),
    mover("B", -3.0, null),
    mover("C", 2.0, null),
    mover("D", null, null),
    mover("E", 0.5, null),
  ];
  const result = topMovers(rows, [], 3, 0);
  assert.deepEqual(result.map((row) => row.input.key), ["B", "C", "A"]);
  assert.deepEqual(result.map((row) => row.kind), ["down", "up", "up"]);
  assert.ok(!result.some((row) => row.input.key === "D"), "change_5m 为 null 的标的不能出现");
});

test("异动排序：放量榜按 surge 降序取前 2，跳过已上榜与 null", () => {
  const rows = [
    mover("A", 5.0, 0.01),
    mover("B", 0.1, 0.09),
    mover("C", 0.1, 0.05),
    mover("D", 0.1, null),
    mover("E", 0.1, 0.07),
  ];
  const result = topMovers(rows, [], 1, 2);
  assert.deepEqual(result.map((row) => row.input.key), ["A", "B", "E"]);
  assert.deepEqual(result.map((row) => row.kind), ["up", "surge", "surge"]);
});

test("异动排序：空输入返回空数组", () => {
  assert.deepEqual(topMovers([], []), []);
});
