# K 线数据生命周期最终验收（2026-12-03）

基线：`3cd08c0` 及本次接入修复。状态定义：

```text
IMPLEMENTED      代码存在
WIRED            已接入生产调用路径
UNIT_VERIFIED    单元测试通过
INTEGRATION_VERIFIED 生产路径集成测试通过
FAULT_INJECTION_VERIFIED Mock/故障注入通过
LIVE_VERIFIED    真实低频只读线上验证通过
```

| 项目 | 状态 | 证据 |
|---|---|---|
| 本地 SQLite bars/shards/repair | WIRED / UNIT_VERIFIED | `app/kline_db.py`；`tests/test_kline_db.py` |
| MergeBuffer 三源合并 | WIRED / UNIT_VERIFIED | `ContractFeed._merged_rows()`、`FeedCache.meta`、`load_bars_with_meta()`；`test_closed_archive_bar_is_not_overwritten_by_live_stream` |
| WS 断线区间回补 | WIRED / FAULT_INJECTION_VERIFIED | `_on_ws_state()`；`tests/test_kline_faults.py` 3s/30s/5min/1h |
| ZIP + REST 修复 | WIRED / FAULT_INJECTION_VERIFIED | `futures_klines.history/_fill_via_rest/fetch_repair_range` |
| 全局限频网关 | WIRED（主要公共 REST）/ UNIT_VERIFIED | `app/binance_gateway.py`；K 线、归档、搜索、衍生品、Futures/Spot 源；`tests/test_binance_gateway.py` |
| 修复后复核 | WIRED（部分区间） | `KlineStore.missing_in_range()` + `KlineRepairQueue.set_verifier()` | 成功后按周期复核；达到 8 次重试后标记完成但保留缺口供后续巡检 |
| 修复队列 | WIRED / UNIT_VERIFIED | pending 合并、running immutable、容量上限；`test_running_task_is_immutable...` |
| staging/flush | WIRED / UNIT_VERIFIED | staging 锁、`stage_limit` 异步 flush、退出 flush；`test_closed_none...` |
| 实时 K 线 WS | WIRED / LIVE_VERIFIED（单样本） | `ContractFeed.ensure_feed()` + `on_kline_update()` + `/ws type=kline` + `store.applyKline()` + Chart incremental update | 实测 p95 24ms（25s 页面样本） |
| 图标质量门控 | WIRED（图表 + 判读） | `Chart.tsx`、`chartIndicators.setQuality()`、`IndicatorJudge` |
| Spot 本地优先 | NOT_WIRED | 需要 bars 表 market 维度和 Spot 修复 fetcher |
| 请求前权重预算 / 优先级 | PARTIAL | scope 隔离、去重、封禁已有；未实现严格优先级队列和权重预留 |
| 修复后重新检查缺口 | NOT_WIRED | 当前成功即 done |
| 真实故障注入 | NOT_VERIFIED | 全部 Mock；线上只做低频只读健康检查 |

## 测试

- `pytest -q`：368 passed
- 静态门禁：68/68
- 指标测试：23/23
- `tsc --noEmit`、`vite build`：成功
- 线上只读：`/api/health` ok；`/api/kline-health?symbol=BTCUSDT&interval=15m` quality=ok，20003 根，missing=0

## 性能影响（本轮）

- MergeBuffer 只在 `bars()` 合并时执行，单图 20k 根以内；未增加每 tick 全量重算。
- 网关对相同并发 GET 去重；scope 隔离限频；未新增服务/依赖。
- staging 达到阈值才异步 flush；正常路径仍按 maintain 周期批量写。
- 未重新跑 60 分钟 T7；本轮不宣称长稳通过。

## 剩余限制

1. Spot K 线尚未进入本地优先/自动修复；Futures 与 Spot 需要显式 market 维度。
2. 网关签名账户接口（`binance_client.py`）仍独立；公共 REST 已接入。
3. 权重只做反馈校正，尚未在请求前按预算拒绝/排队；priority 参数未形成严格调度。
4. 修复 worker 成功后未重新 analyze 区间；可能把部分失败误标完成。
5. 真实 418/429 故障未注入；Mock 不能替代线上故障验收。
6. 本地优先命中时 K 线专属 WS 不常驻，最新一根最坏约 20 秒同步延迟。
7. 异常断电仍可能丢失一个 flush 周期。
