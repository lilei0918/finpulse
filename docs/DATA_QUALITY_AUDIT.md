# 数据质量审计（DATA_QUALITY_AUDIT）

> 与 `DATA_AUDIT.md`（行情源与字段口径）互补：本文件只记录**实测到的问题与验证方法**，
> 每条都有可复现命令，不写没有证据的结论。
> 最后更新：2026-12-09（阶段二进行中）

## 验证方法：与交易所官方 REST 交叉比对

不复用 FinPulse 自己的两套实现（它们可能共享同一个错误数据源），直接比对
Binance 官方 `fapi/v1/klines` 与本地 `/api/klines`：

```bash
.venv/bin/python scripts/audit_kline_vs_exchange.py --symbol BTCUSDT --bars 60
```

脚本检查四件事：逐字段 OHLCV 一致、`close_time == 下一根 open_time - 1`、
相邻间隔等于周期、末根未收盘。

### 结果（2026-12-09，60 根/周期）

| 周期 | 已收盘根 | 未收盘根（采集瞬间） |
|---|---|---|
| 1m / 5m / 15m / 1h / 4h / 1d / 1w | **逐字段完全一致** | 会出现差异，原因见 DQ-02 |

结论：**历史已收盘 K 线与交易所逐字段一致**，聚合/对齐规则（UTC、周一起始）没有发现偏移。

## 已确认问题

### DQ-01（P1）1m 序列存在 894 根空洞，且守卫永远不扫 1m

证据：

```text
GET /api/kline-health?symbol=BTCUSDT&interval=1m
  quality=partial  completeness=0.9444
  gaps=[[1796731980000, 1796785620000]]  missing_count=894
  coverage_start=1795824000000  last_closed_ts=1796789220000
```

即 2026-12-08 有一段约 **14.9 小时**的 1m 数据完全缺失。

根本原因：`HistoryGuard` 的扫描周期集合写死为 `("5m","15m","1h")`，1m 根本不进入
完整性扫描 → 永远不入队修复。数据库里 `repair_tasks` 只有 15m 的 `integrity` 任务，
**没有任何 BTCUSDT 1m 修复任务**，与此一致。

影响：1m 是图表默认周期与交易上下文用的周期；缺失区间在图上表现为断档，指标在
跨越该区间时会给出不完整 warm-up。

修复：新增 `parse_intervals()`，守卫默认周期改为 `1m,5m,15m,1h`，可用
`MARKET_DATA_V2_HISTORY_GUARD_INTERVALS` 覆盖。实测分析开销可忽略
（BTCUSDT 1m 15195 根：load 0.02s + analyze 0.03s）。**已修**，回归见
`tests/test_kline_integrity.py::test_history_guard_scans_1m_by_default`。

遗留：历史空洞本身尚未回填——需要服务重启后由守卫入队、修复队列拉取
（单次 REST 1500 根即可覆盖 894 根，成本可忽略）。重启是运维动作，本轮未执行。

### DQ-02（P2，待定位）未收盘根会滞后，最长观测到约 3 分钟

证据（同一分钟内多次采样）：

```text
t=1796789232  1m 末根 1796789160000（落后 1 个桶）
t=1796789353  1m 末根 1796789160000（落后 3 个桶，约 190s）
t=1796789322  1m 末根 1796789280000（与交易所一致）
```

同一时刻 15m 未收盘根本地 `H/L/V = 47442.9 / 47414.3 / 86.095`，
而本地 1m 聚合结果为 `47487.6 / 47336.2 / 1110.492`，交易所为
`47487.6 / 47336.2 / 1189.369`——未收盘根明显是几秒到几分钟前的快照。

判定：**未收盘根滞后**会自愈，但"看到的最新价"可能落后真实盘口数分钟。对看盘影响小
（交易票面走独立 WS 逐笔），对「按图表末根价判断」有影响。

疑似原因（未证实）：`MarketDataV2Engine.bars()` 的 `fresh` 判定为
`max(local) + step + 30s >= now`，命中即直接用库里数据；REST 抓取走共享 semaphore +
`to_thread`，高峰期排队可能让响应本身晚到。需要在阶段三（并发）里加时间戳埋点确认。

### DQ-03（P2）Vision 每日对账全部失败

```text
GET /api/market-data/v2/vision/status
  last_results[*].quality = "error"   （BTCUSDT / ETHUSDT / SOLUSDT …）
  guard.runs = 1  last_finished_at=1796787046921
```

每日「本地 vs 官方归档」对账没有跑出结果，等于数据质量的自检环节失效。
本轮只记录，未定位（需要看 `VisionGuard` 的 compare 分支与归档可用性）。

### DQ-04（P2，已修）内存合并时 `closed` 会被回退

`MergeBuffer.merge()` 原实现 `self.closed[ts] = closed` 无条件覆盖：WS 标为已收盘后，
一条 `closed=0` 的 REST 行会把同一根**重新打开**。后果是指标把已收盘根当临时值反复
重算、完整性检测把已收盘根报成 `open_bars`。

复现（修复前）：

```python
buf.merge([row], source="ws", closed=True)   # closed=True
buf.merge([row2], source="rest", closed=False)
# closed 变成 False —— 已收盘根被重新打开
```

修复：`closed` 单调递增（`bool(self.closed.get(ts)) or bool(closed)`），回归见
`tests/test_kline_merge.py::test_closed_flag_is_monotonic_and_cannot_be_reopened_by_rest`。
注：SQLite 侧的 `BARS_UPSERT` 本来就有 `WHERE bars.closed = 0 OR ...` 守卫，未受影响。

## 尚未验证（不得当成已通过）

1. OI / CVD / 主动成交量的口径与可用周期（`sync_oi` 是否按交易所真实周期落库）。
2. 1d/1w 的交易所边界差异（OKX 与 Binance 周起始均为周一 UTC，未做双所对照）。
3. 缺口回填在限频压力下的行为（Binance 429/418 时的退避是否会把缺口留成永久空洞）。
4. TradFi 永续（XAU/NVDA 等）的归档与正股映射一致性。
5. 本地库与 `/api/klines` 在极端并发下的时序一致性（参见 DQ-02）。
