# K 线数据生命周期审核（2026-12-03）

审核基线：`dd97c5e..3e37278` + 本次审核修复。范围：持久化、完整性、合并、限频、修复队列、API、前端健康与指标门控。

## 已确认修复

| 问题 | 严重度 | 修复 |
|---|---|---|
| OKX 报价切换后仍可能返回 OKX K 线 | P0 | 删除 `/api/klines` 的 OKX K 线分支；OKX 只保留报价 failover；静态门禁改为禁止 `fetch_okx_klines` |
| `KlineStore.stage_bars()` 与后台 `flush()` 跨线程无锁，可能丢数据/迭代异常 | P0 | staging 与 flush 共用 DB 锁；批量 staging 不再与 flush 交叉 |
| REST/修复返回的当前未收盘根被默认写为 `closed=1` | P0 | `stage_bars(closed=None)` 按 `expected_next` 自动标记；REST 和修复调用使用该模式 |
| 封禁超过等待窗口后 `acquire()` 仍继续发请求 | P0 | 新增 `BinanceRateLimitError`；超时直接抛错，REST/修复调用方放弃并走本地/归档 |
| `1M`/`1y` 用固定 30/365 天除法计算缺失数 | P1 | 按日历 `expected_next()` 逐周期计数 |
| 只检查已有根之间的缺口，尾部过期数据仍显示完整 | P1 | 健康/指标/修复检测新增 `check_trailing=True`；尾部缺口计入完整率 |
| 健康徽标无数据时显示“数据完整” | P1 | 无完整性条目时显示“无数据”；空 items 的 overall quality 为 partial |
| 健康端点把 `binance_tradifi` 当成行情源名 | P1 | 改为真实源 `binance_us_perps` |
| 本地优先来源未显示 | P2 | `binance-local` 显示为「Binance 本地」 |

## 验证

- `pytest -q` → **368 passed**
- 前端静态门禁 → **68/68**
- 指标 TS 测试 → **23/23**
- `tsc --noEmit` → 0 error
- `tsc -b && vite build` → 成功
- 线上低频只读验证：`/api/kline-health?symbol=BTCUSDT&interval=15m` 返回 `quality=ok`、20003 根、missing 0；`/api/health` 正常。
- 未进行真实 418/429 故障注入；组合故障仍全部是 Mock。

## 原审核时未解决、现已处理

- MergeBuffer 已接入 `ContractFeed.bars()` / `FeedCache.meta` / SQLite 元数据。
- 主要公共 Binance REST 已迁移到 `BinanceRequestGateway`。
- 修复队列 running 任务已改为不可变快照，并增加容量上限。
- `stage_limit` 已触发异步 flush。
- 图表指标层与判读已消费 K 线健康状态。

## 仍需单独验收

- Spot 本地优先（bars 表需要 market 维度）。
- 请求前权重预算与严格优先级调度。
- 修复完成后的区间重查。
- 真实 418/429 故障注入。

## 2026-12-03 后续接入（本轮）

| 项目 | 状态 | 生产路径 | 说明 |
|---|---|---|---|
| MergeBuffer | **WIRED** | `ContractFeed.bars()` / `FeedCache.meta` / `KlineStore.load_bars_with_meta()` | history + live 按 source/rank/closed 合并；已收盘归档根不被 WS 覆盖；未收盘根允许实时更新 |
| REST 网关 | **WIRED（主要公共链路）** | `BinanceRequestGateway` → K 线 / 归档 REST / search / derivatives / futures & spot source | 按 futures/spot/futures_data/archive 分 scope，并发去重，封禁守卫；签名账户接口除外 |
| 修复队列竞态 | **WIRED** | `KlineStore.enqueue_repair()` | 只合并 pending；running 任务保持 immutable snapshot；新增缺口生成 pending；容量上限 2000 |
| staging 阈值 | **WIRED** | `ContractFeed.on_kline()` | 达到 `stage_limit` 异步 flush；定时/退出 flush 保留 |
| 指标质量门控 | **WIRED（图表 + 判读）** | `KlineHealthBadge` → `useSyncExternalStore` → `ChartIndicatorLayer.setQuality()` / `IndicatorJudge` | K 线不完整时隐藏覆盖线/副图并停止状态栏指标；判读返回 partial 提示 |
| Spot 本地优先 | **NOT_WIRED** | — | 仍只覆盖合约；需要 bars 表增加 market 维度后才能安全隔离 |
| REST 网关优先级/权重预算 | **PARTIAL** | — | 已有 scope 隔离、去重、封禁；尚未实现优先队列和请求前权重预留 |
| 修复后重查实际缺口 | **NOT_WIRED** | — | 当前成功即标记 done，尚未在完成后重新 analyze 区间 |
| 真实故障注入 | **NOT_VERIFIED** | — | 全部故障仍为 Mock；线上仅低频只读健康检查 |

### 最新验证

- `pytest -q` → **368 passed**
- 静态门禁 → **68/68**
- 指标测试 → **23/23**
- `tsc --noEmit` / `vite build` → 成功
- 线上低频只读：`/api/kline-health?symbol=BTCUSDT&interval=15m` → `quality=ok`，20003 根，missing 0

结论修正：MergeBuffer、网关主要公共链路、修复队列竞态、staging 阈值和图表指标质量门控已真正接入生产。Spot 本地优先、请求前权重预算、修复后重查、真实故障注入仍未完成，不能宣称“全部 13 项生产闭环”。

## 2026-12-03 最终收口（本轮）

| 原遗留 | 当前状态 | 证据 |
|---|---|---|
| Spot 本地优先 | **WIRED / LIVE_VERIFIED** | `bars.market` + `/api/klines?spot=true` 本地命中；线上落库 5,000 根并自动修复单根缺口 |
| 请求前权重预算 | **WIRED** | `reserve()/release()`，60s 窗口 + 90% 余量；响应头校正 used weight |
| 严格优先级调度 | **WIRED** | 每 scope `PriorityQueue` + worker；高优先级先执行 |
| 修复后重查实际缺口 | **WIRED** | verifier 实际扫描；部分成功拆分 `missing_ranges()` |
| 空响应/队列满恢复 | **WIRED** | 空响应拆分重试；容量释放后可重新入队 |
| Spot/Futures 隔离 | **WIRED** | 主键 `(symbol, market, interval, ts)`；旧库迁移保留 126,747 根 |
| ZIP 404 → REST 回填 | **WIRED / INTEGRATION_VERIFIED** | 修复网关吞掉 404 的真实缺陷；本地 HTTP Mock 真实链路验证 |
| WS 订阅累积 | **WIRED** | 共享 feed + 32 上限 LRU + 120s 空闲释放 + 过期消息不广播 |
| 真实故障注入 | **FAULT_INJECTION_VERIFIED（本地 Mock 真实链路）** | `tests/test_kline_production_mock.py` |
| 60 分钟 T7 | 已执行但未通过（第 52 分钟真实 418） | `scripts/bench/t7_soak.py`、`docs/KLINE_T7_60MIN_RESULT.md` |
| 真实 Win11 桌面 | **UNVERIFIED** | CI 只覆盖自动化启动/健康/前端/数据保留 |

最新验证：`pytest -q` → **387 passed**；`tsc --noEmit`、`tsc -b && vite build` 通过；
指标 TS 测试 23/23。
