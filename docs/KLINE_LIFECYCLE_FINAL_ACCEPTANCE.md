# K 线数据生命周期最终验收（2026-12-03）

基线：`1bb1e06` + 本轮 market / 网关 / 修复 / 订阅 / 存储收口。

状态定义：

```text
IMPLEMENTED              代码存在
WIRED                    已接入生产调用路径
UNIT_VERIFIED            单元测试通过
INTEGRATION_VERIFIED     真实生产调用链（真实 httpx/SQLite/队列）集成测试通过
FAULT_INJECTION_VERIFIED 本地 Mock HTTP/WS 故障注入通过
LIVE_VERIFIED            真实低频只读线上验证通过
UNVERIFIED               未执行或无法执行
```

## 1. 验收矩阵

| 项目 | 状态 | 证据 |
|---|---|---|
| 本地 SQLite bars/shards/repair | WIRED / UNIT_VERIFIED / LIVE_VERIFIED | 线上库 126,747 根 Futures 历史迁移后完整保留；`tests/test_kline_db.py` |
| SQLite market 维度迁移 | WIRED / UNIT_VERIFIED / LIVE_VERIFIED | 旧库自动迁移、`market='futures'` 保留 126,747 根；Spot 写入独立 market；`test_old_schema_migrates_to_market_without_data_loss` |
| Spot 本地优先 | WIRED / UNIT_VERIFIED / INTEGRATION_VERIFIED / LIVE_VERIFIED | `/api/klines?...&spot=true` 首次落库 5,000 根，二次返回 `binance-spot-local`；`test_spot_klines_use_local_first_and_stay_isolated` |
| Spot 自动修复 | WIRED / UNIT_VERIFIED / LIVE_VERIFIED | 线上删除 1 根 Spot K 线后，`repair_tasks` 生成 `spot/integrity` 任务并自动补回，复核 missing=0 |
| MergeBuffer 三源合并 | WIRED / UNIT_VERIFIED | `ContractFeed._merged_rows()`、`FeedCache.meta`、`load_bars_with_meta()` |
| WS 断线区间回补 | WIRED / FAULT_INJECTION_VERIFIED | `_on_ws_state()`；`tests/test_kline_faults.py` 断线矩阵 |
| 实时 K 线 WS | WIRED / LIVE_VERIFIED | `ensure_feed()` → `/ws type=kline` → `store.applyKline()` → `series.update()` |
| WS 订阅共享与上限 | WIRED / UNIT_VERIFIED / LIVE_VERIFIED | 同 key 共享 feed；`MAX_ACTIVE_FEEDS=32` LRU 淘汰；线上 4 个活跃订阅稳定 |
| WS 过期消息保护 | WIRED / UNIT_VERIFIED | 迟到消息保留内存但不广播/不落库；`test_stale_ws_message_is_not_broadcast` |
| 请求前权重预算 | WIRED / UNIT_VERIFIED | `BinanceRateLimit.reserve()/release()`，60s 窗口、90% 安全余量；`test_weight_budget_is_reserved_before_requests` |
| 原子权重预留 | WIRED / UNIT_VERIFIED | 网关 worker 请求前 reserve，finally release；响应头用于校正 used weight |
| 优先级调度 | WIRED / UNIT_VERIFIED | 每 scope 独立 PriorityQueue + worker；`test_priority_queue_runs_high_priority_first` |
| 响应头反馈校正 | WIRED / UNIT_VERIFIED | `X-MBX-USED-WEIGHT(-1M)` 取 max，纳入下一次 reserve |
| 451 与 418/429 区分 | WIRED / UNIT_VERIFIED | 451 记为区域限制，不进入权重封禁；`test_http_451_is_region_block_not_weight_ban` |
| 网关队列上限 | WIRED / UNIT_VERIFIED | 每 scope 1,000 个待处理上限；`test_queue_capacity_rejects_instead_of_growing_unbounded` |
| 归档 404 → REST 回填 | WIRED / INTEGRATION_VERIFIED | 修复网关自动 `raise_for_status` 吞掉 404 的真实缺陷；本地 Mock 真实 httpx+网关验证 |
| 修复后重新 analyze | WIRED / UNIT_VERIFIED | verifier 重新扫描实际落库区间，剩余 0 才 done |
| 部分成功拆分 | WIRED / UNIT_VERIFIED | `missing_ranges()` 拆分剩余连续缺口重试；`test_partial_repair_splits_remaining_gaps_until_complete` |
| 空响应自动恢复 | WIRED / FAULT_INJECTION_VERIFIED | Mock `[] → partial → ok` 组合恢复 |
| 队列容量超限恢复 | WIRED / UNIT_VERIFIED | `queue_full` 计数；容量释放后可重新入队；`test_queue_full_recovers_after_capacity_freed` |
| SQLite 体积/WAL/磁盘监控 | WIRED / LIVE_VERIFIED | `/api/kline-storage` 返回 db/wal/shm/disk_free；30 分钟 checkpoint 维护任务 |
| 分周期保留策略 | WIRED / UNIT_VERIFIED | 默认只预览；`confirm=True` 才删除；日线及以上永久保留；`test_retention_plan_never_deletes_without_confirmation` |
| 真实故障注入 | FAULT_INJECTION_VERIFIED（本地 Mock） | `tests/test_kline_production_mock.py`：真实 httpx + 网关 + 队列 + 本地 HTTP Mock；另有 T7 意外触发的真实 418 事故记录 |
| 60 分钟 T7 长稳 | 已执行 / 未通过 | 运行 3,601 秒后触发真实 418；权重估算缺陷已修，完整复跑未执行；见 `docs/KLINE_T7_60MIN_RESULT.md` |
| 分段延迟 | MEASURED | 浏览器真实页面 45s 样本，四段分别统计 |
| Windows 发布门禁 | 见第 5 节 | CI 增加打包后端启动/健康/前端/重启保留数据 smoke |

## 2. 本轮修复的真实问题

### 2.1 网关把归档 404 变成异常

`BinanceRequestGateway._worker` 原先对所有响应调用 `raise_for_status()`。
归档 ZIP 404 被转成 `HTTPStatusError`，`_read()` 只能归类为 `error`，
而不是 `missing`，于是 `_fill_via_rest()` 永远不会触发。

修复：

- `gateway.get(..., raise_for_status=False)` 允许归档读取看到原始 404；
- 其他调用方保持默认 raise 语义；
- 新增 `test_archive_zip_404_falls_back_to_rest_through_gateway`，用本地 HTTP Mock
  走真实 httpx + 网关验证 ZIP 404 后由 REST 回填并落库。

### 2.2 单根缺口无法入队/取数

原 `enqueue_repair` 拒绝 `start_ts == end_ts`，`fetch_repair_range` 在
`cursor >= end_ts` 时直接退出，导致“只缺一根”的区间永远修不了。

修复：区间按闭区间处理，单根缺口可入队、可请求、可复核。

### 2.3 Spot 与 Futures 共用主键

旧 `bars` 主键是 `(symbol, interval, ts)`，Spot 与 Futures 同标的同周期会互相覆盖。

修复：主键改为 `(symbol, market, interval, ts)`，旧库在事务内迁移，
旧数据全部标记 `futures`，迁移测试验证 0 丢失。

## 3. 线上只读验证

在本机真实后端执行：

```text
GET /api/klines?symbol=BTCUSDT&interval=15m&limit=5000&spot=false
→ x-tboard-kline-source: binance-local

GET /api/klines?symbol=BTCUSDT&interval=15m&limit=5000&spot=true
→ 首次 spot 落库 5,000 根
→ 二次 binance-spot-local

GET /api/kline-health?symbol=BTCUSDT&interval=15m&market=spot
→ count=5000, missing_count=0, quality=ok
```

Spot 修复实测：从线上库删除 1 根近期 Spot K 线 → 请求本地窗口触发
`analyze` → 生成 `spot/integrity` 修复任务 → 队列用币安 Spot REST 补回 →
复核 `missing=0`。

> 全程未主动触发真实 418/429/451，未高频请求币安。

## 4. 60 分钟 T7 长稳

工具：`scripts/bench/t7_soak.py`

实际运行：**3,601 秒**，真实自选 79 个标的，4 个活跃序列，30 秒切换标的、
周期轮换、每 20 秒指标计算、30 秒健康扫描、Spot 交替、WS 长连。

资源结果：后端 RSS p50 1002.5 MB / p95 1087.3 MB，30–60 分钟进入平台期；
后端 CPU mean 0.444 核；Electron 窗口内存 p50 1095.6 MB、p95 1191.5 MB；
收到 96,082 条 K 线 WS 消息；`queue_full=0`，订阅 8–20 个。

**未通过原因**：约第 52 分钟触发真实币安 418。根因是 K 线权重按 1 预留，
而 1,001–1,500 根请求实际权重为 10。已修复权重分档、跨 scope 封禁同步、
持久化封禁状态与归档预算；修复后做了 10 分钟低负载复测（无 418，权重 814/900；随后预算调至 1800），
但完整 60 分钟高负载复跑未执行。

完整数据与时间线：`docs/KLINE_T7_60MIN_RESULT.md`。
本轮 T7 脚本不驱动浏览器四图切换；浏览器渲染分段由第 6 节单独实测。

## 5. Windows 发布门禁

已加入 `.github/workflows/build-windows.yml`：

1. 构建 `finpulse-backend.spec`，校验 `backend-dist/finpulse-backend/finpulse-backend.exe`。
2. 在 Windows runner 直接启动打包后的后端：
   - `/healthz` 200
   - `/` 返回前端 `index.html`
   - `/api/kline-storage` 可读
   - 进程可正常终止
3. 写入 `upgrade-sentinel.txt` 后重启后端，验证用户数据目录未被清空。
4. 校验 `release/win-unpacked/resources/backend/finpulse-backend.exe` 存在且大于 1MB。

**未验证**：无法在当前环境操作真实 Win11 桌面完成人工安装、窗口显示、
实时行情肉眼确认与跨版本升级。CI 只覆盖可自动化的启动/健康/前端/数据保留。

## 6. 分段延迟（真实浏览器页面）

工具：`scripts/bench/kline_latency.py --seconds 45`，真实后端 + 真实 Chromium。

| 阶段 | p50 | p95 | max |
|---|---:|---:|---:|
| 交易所事件 → 后端本地接收 | 28 ms | 93 ms | 334 ms |
| 后端接收 → 后端广播 | 0 ms | 0 ms | 1 ms |
| 后端广播 → 浏览器 Zustand | 1 ms | 8 ms | 100 ms |
| Zustand → 下一帧渲染 | 10 ms | 22 ms | 87 ms |

四段必须分开看；任何单独一段都不能称为“完整行情延迟”。

## 7. 测试与构建

- `.venv/bin/python -m pytest -q`：**387 passed**
- `cd web && ./node_modules/.bin/tsc --noEmit`：通过
- `tsc -p tsconfig.indicator-tests.json`：通过
- `node --test web/scripts/indicator-tests.cjs`：23/23
- `tsc -b && vite build`：通过

## 8. 未完成 / 未验证

1. 真实 Binance 418/429/451 未主动注入；只有本地 Mock 故障注入。
2. 真实 Win11 桌面安装/窗口显示/升级未人工验证。
3. 显式“引用计数”没有独立 API；当前用共享 feed + `last_use` 空闲回收 +
   32 个订阅上限控制累积。这一设计等价目标已测试，但不是字面意义的 refcount。
4. 保留策略未对线上库执行删除（这是刻意的安全默认）；只验证了预览与
   `confirm=True` 的单元行为。
5. 异常断电仍可能丢失一个 flush 周期。
