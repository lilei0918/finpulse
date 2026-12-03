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

- `pytest -q` → **361 passed**
- 前端静态门禁 → **68/68**
- 指标 TS 测试 → **23/23**
- `tsc --noEmit` → 0 error
- `tsc -b && vite build` → 成功
- 线上低频只读验证：`/api/kline-health?symbol=BTCUSDT&interval=15m` 返回 `quality=ok`、20003 根、missing 0；`/api/health` 正常。
- 未进行真实 418/429 故障注入；组合故障仍全部是 Mock。

## 尚未解决 / 需后续处理

1. **`MergeBuffer` 未接入生产**：`app/kline_merge.py` 只有单元测试使用；`ContractFeed.bars()` 仍是 `history dict + live update`。DB 的 upsert 守卫保护了持久层，但内存视图仍可能让 WS 覆盖已归档根。需要给 `FeedCache` 增加 per-ts `closed/source/rank` 元数据后再接线。
2. **限频器接入范围未全覆盖**：`api_klines`、归档 REST 已接入；搜索、衍生品采集及其他 Binance REST 调用仍需逐一核对并迁移，`api_klines` 内部仍有自己的 3 次重试循环。
3. **权重只观测不预算**：limiter 读取 `X-MBX-USED-WEIGHT`，但没有在请求前按权重做预算拒绝/排队。
4. **本地优先只覆盖合约**：spot K 线尚未持久化/本地优先。
5. **健康端点成本**：每次 poll 对每个标的/周期全量 `load_bars + analyze`，标的多、周期多时会放大 SQLite/CPU；应限制窗口或按周期缓存。
6. **本地优先无 feed 时 `ws_connected=false`**：健康面板显示 K 线流未连接，但实际是由本地库供数；语义需要区分“本地命中”和“K 线流断开”。
7. **指标图层面未消费 K 线健康**：`IndicatorJudge` 有质量提示，但 `ChartIndicatorLayer` 直接基于当前 Candle 计算，未因 K 线缺口暂停/降级。
8. **修复队列**：运行中的任务被新缺口合并时会改写 start/end，worker 可能仍执行旧窗口；队列也缺少总量上限。
9. **崩溃窗口**：WS bar 先进入 staging，`maintain()` 每约 60s flush；异常断电最多丢一个 flush 周期。
10. **`stage_limit` 未生效**：`KlineStore` 定义了容量参数但未执行，只是 `_staged` 上限的风险提示。

## 结论

本轮修复消除了 4 个 P0 级数据一致性问题（OKX 替代、staging 竞态、未收盘根误标、封禁期继续请求），并补上尾部缺口与日历周期计数。距离需求中的“完备生命周期”仍差生产级三源合并接线、全 REST 限频覆盖和指标图层面质量门控，建议作为下一阶段而不是宣称全部完成。
