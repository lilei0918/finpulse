/**
 * K 线数据生命周期的静态门禁。
 *
 * 锁住以下结构性约定，防止后续改动把关键保证带回来：
 * 1. 币安标的的 K 线不得自动改用其他交易所（OKX/Gate）——只允许用户手动切换。
 * 2. 所有币安 REST 调用必须经过统一限频器，禁止模块各自维护封禁状态。
 * 3. 新增前端健康组件不得订阅高频行情状态（ticks / fiveMinute）。
 * 4. 指标与判读端点必须返回数据质量字段（不得静默出值）。
 * 5. 缺失值必须是 null，禁止用 0 填充真实缺口。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8");
const exists = (rel) => fs.existsSync(path.join(root, rel));

const mainPy = read("app/main.py");
const klinesPy = read("app/sources/futures_klines.py");
const ratePy = read("app/binance_ratelimit.py");
const dbPy = read("app/kline_db.py");
const integrityPy = read("app/kline_integrity.py");
const mergePy = read("app/kline_merge.py");
const repairPy = read("app/kline_repair.py");
const healthTs = read("web/src/klineHealth.ts");
const badgeTsx = read("web/src/components/KlineHealthBadge.tsx");
const chartTsx = read("web/src/Chart.tsx");
const apiTs = read("web/src/api.ts");
const typesTs = read("web/src/types.ts");

test("K 线生命周期模块齐全", () => {
  const required = [
    "app/kline_db.py",
    "app/kline_integrity.py",
    "app/kline_merge.py",
    "app/binance_ratelimit.py",
    "app/kline_repair.py",
    "web/src/klineHealth.ts",
    "web/src/components/KlineHealthBadge.tsx",
    "tests/test_kline_integrity.py",
    "tests/test_kline_db.py",
    "tests/test_kline_merge.py",
    "tests/test_binance_ratelimit.py",
    "tests/test_kline_faults.py",
  ];
  for (const f of required) assert.equal(exists(f), true, `缺少 ${f}`);
});

test("币安标的不得自动回退到其他交易所", () => {
  // 备用源函数：只允许币安现货兜底，不允许任何跨交易所数据调用。
  const fallback = mainPy.match(/async def _fallback_klines[\s\S]*?\n(?=async def |def )/);
  assert.ok(fallback, "应保留 _fallback_klines");
  assert.doesNotMatch(fallback[0], /fetch_okx|okx_klines/i,
    "_fallback_klines 不得调用 OKX/Gate 数据替代币安 K 线");
  assert.match(fallback[0], /binance-spot/,
    "币安合约不可用时应回退币安现货，而不是其他交易所");

  // 合约主链路的兜底同样不得跨交易所。
  const contractFallback = mainPy.match(/async def contract_fallback[\s\S]*?\n {4}if /);
  assert.ok(contractFallback, "应保留 contract_fallback");
  assert.doesNotMatch(contractFallback[0], /fetch_okx|okx_klines/i,
    "contract_fallback 不得自动改用 OKX");

  // 归档取数模块里更不该出现 OKX。
  assert.doesNotMatch(klinesPy, /okx/i, "归档取数模块不应引用 OKX");

  // 唯一允许的 OKX K 线通道必须由用户手动切换（okx_mode）触发。
  assert.match(mainPy, /if okx_mode:[\s\S]{0,400}fetch_okx_klines/,
    "OKX K 线只能在用户显式切换模式下使用");
});

test("统一限频器被真正接线", () => {
  assert.match(mainPy, /from \.binance_ratelimit import BinanceRateLimit/);
  assert.match(mainPy, /app\.state\.binance_limiter\s*=/,
    "lifespan 必须创建全局限频器");
  assert.match(klinesPy, /limiter\.observe_response|self\.limiter/,
    "归档取数必须经过统一限频器");
  // 不允许模块各自再解析一次封禁时间。
  assert.doesNotMatch(
    mainPy,
    /def _binance_ban_until[\s\S]{0,600}binance_ban_until\s*=\s*ban/,
    "不应绕过统一限频器直接写封禁状态",
  );
});

test("指标与判读端点返回数据质量字段", () => {
  for (const endpoint of [
    "/api/indicators/series",
    "/api/indicators/snapshot",
    "/api/indicators/events",
    "/api/indicators/judge",
  ]) {
    assert.ok(mainPy.includes(endpoint), `缺少端点 ${endpoint}`);
  }
  assert.match(mainPy, /"quality"\s*:\s*"ok"\s+if\s+report\.complete/,
    "指标端点应依据完整性检测给出 quality");
  assert.match(mainPy, /payload\["quality"\]\s*=\s*worst_quality/,
    "判读端点应汇总各周期质量");
  assert.match(typesTs, /quality\?:\s*"ok"\s*\|\s*"partial"/,
    "前端类型应包含判读质量字段");
});

test("K 线健康端点存在且返回必要字段", () => {
  assert.match(mainPy, /@app\.get\("\/api\/kline-health"\)/);
  assert.match(mainPy, /"missing_count"/);
  assert.match(mainPy, /"completeness"/);
  assert.match(mainPy, /"ws_connected"/);
  assert.match(mainPy, /"pending_tasks"/);
  assert.match(apiTs, /export function fetchKlineHealth/);
});

test("前端健康组件不订阅高频行情状态", () => {
  for (const [name, source] of [["klineHealth.ts", healthTs], ["KlineHealthBadge.tsx", badgeTsx]]) {
    assert.doesNotMatch(source, /useApp\(\(s\)\s*=>\s*s\.ticks\)/, `${name} 不应订阅 s.ticks`);
    assert.doesNotMatch(source, /Object\.entries\(s\.ticks\)/, `${name} 不应遍历 s.ticks`);
    assert.doesNotMatch(source, /useApp\(\(s\)\s*=>\s*s\.fiveMinute\)/, `${name} 不应订阅 s.fiveMinute`);
  }
});

test("健康轮询是共享的，不会每个面板各发一次请求", () => {
  assert.match(healthTs, /const inflight = new Set<string>\(\)/,
    "健康请求必须按 key 去重");
  assert.match(healthTs, /POLL_INTERVAL_MS/,
    "轮询节奏必须由全局常量统一控制");
  assert.match(badgeTsx, /useSyncExternalStore/,
    "组件应通过 useSyncExternalStore 订阅快照");
});

test("缺失值使用 null 而不是 0 填充", () => {
  // 落库时缺失列必须是 None（写 0 等于伪造数据）。
  const colHelper = dbPy.match(/def col\(idx: int\):[\s\S]*?\n\n/);
  assert.ok(colHelper, "应保留列解析辅助函数");
  assert.match(colHelper[0], /return None/,
    "持久化的列解析必须在缺失时返回 None");
  assert.doesNotMatch(colHelper[0], /or 0\b/,
    "列解析不得把缺失值兜底成 0");
  // 归档与 REST 的行构造也必须补 None 而不是 0。
  assert.match(klinesPy, /row\.append\(None\)/,
    "取数模块缺失列必须补 None");
  assert.doesNotMatch(klinesPy, /row\.append\(0\)/,
    "取数模块不得用 0 填充缺失列");
});

test("合并规则锁住已收盘根不被实时流覆盖", () => {
  assert.match(mergePy, /SOURCE_RANK\s*=/);
  assert.match(mergePy, /rejected_stale/);
  assert.match(dbPy, /excluded\.rank\s*>\s*bars\.rank/,
    "落库守卫必须按来源权重决定是否覆盖");
});

test("WS 重连回补按真实缺口区间计算", () => {
  assert.match(klinesPy, /_on_ws_state/);
  assert.match(klinesPy, /expected_next\(self\.last_closed_ts/,
    "回补起点必须来自最后一根已收盘 K 线");
  assert.match(klinesPy, /gap_end\s*=\s*period_start\(now_ms/,
    "回补终点必须来自当前时刻");
});

test("缺口修复队列具备去重、优先级与退避", () => {
  assert.match(repairPy, /BACKOFF_BASE_S/);
  assert.match(repairPy, /BACKOFF_MAX_S/);
  assert.match(dbPy, /idx_repair_dedup/,
    "任务表必须有去重唯一索引");
  assert.match(dbPy, /reset_stale_running/,
    "重启后必须把 running 任务恢复为 pending");
});
