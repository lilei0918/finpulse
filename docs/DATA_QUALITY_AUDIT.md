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

回填验证（2026-12-09 12:14 重启后）：守卫立刻入队 `repair_tasks#211`
（BTCUSDT 1m 1796731980000..1796785620000），第一次尝试即 `done`；
只读复核原缺口区间现有 **895 行**，空洞消失。

### DQ-02（P1，已定位未修复）v2 权威 K 线库没有实时写入，只靠「请求时补」

证据（同一分钟内多次采样 /api/klines 与交易所 REST）：

```text
t=1796789232  1m 末根 1796789160000（落后 1 个桶）
t=1796789353  1m 末根 1796789160000（落后 3 个桶，约 190s）
t=1796789322  1m 末根 1796789280000（与交易所一致）
```

同一时刻 15m 未收盘根本地 `H/L/V = 47442.9 / 47414.3 / 86.095`，本地 1m 聚合为
`47487.6 / 47336.2 / 1110.492`，交易所为 `47487.6 / 47336.2 / 1189.369`。

根本原因（读码确认，非猜测）：

- v2 的实时通道 `app/market_data/realtime_shadow.py` 自述是 **shadow**，
  "deliberately does not write raw trades into the authoritative store yet"，
  且默认不启用（需 `FINPULSE_MARKET_DATA_V2_REALTIME=shadow`）。
- 因此 v2 权威 K 线库只有两条写入路径：`Engine.bars()` 的**按需 REST 抓取**，
  以及 scheduler 的 OI/ratio/funding（不含 OHLCV）。
- `bars()` 里 `fresh = max(local) + step + 30s >= now` 命中就直接返回库里数据；
  不命中才抓 REST。所以「有没有最新根」取决于**最近有没有人请求过**。

表现：

1. `/api/klines` 的返回通常是对的（不新鲜会现场抓），但抓取有共享 semaphore +
   `to_thread` 排队，高峰期响应会晚到，看起来就是「末根滞后几分钟」。
2. `/api/kline-health` 读的是库，于是把「还没人请求过的那几分钟」报成尾部缺口
   （实测 `gaps=[[1796789340000,1796790000000]]`，11 根），quality 长期 `partial`。

修复方向（未做，需要设计决策）：

- 方案 A：给 v2 正式接入 K 线 WS 写入（复用 V1 `contract_klines` 的 kline 流），
  库与服务端就都实时了；代价是新增一条持续写入路径。
- 方案 B：保持 REST-on-demand，但健康检查对「尾根」加宽限（例如只对
  `now - 2*step` 之前判缺口），把健康指标从「尾根噪声」里解放出来。

**均未实施**——A 涉及数据写入路径变更，B 会改变健康判定语义，都需要先确认。

### DQ-03（P2，已修）Vision 每日对账形同虚设：永远扫「未发布」的那一天

证据（直接探测官方归档，不经 FinPulse）：

```text
HEAD .../BTCUSDT-5m-2026-12-07.zip → 200（14352 bytes）
HEAD .../BTCUSDT-5m-2026-12-08.zip → 404
```

2026-12-09 04:43 UTC 时，昨天的日归档还没发布。而 `VisionGuard` 固定扫
`today - 1`，每次都被判 `insufficient`（此前版本报 `error`），于是**每日自检
从未真正比对过任何一天**。

修复：`scan_once()` 在不指定日期时先 HEAD 探测，向前回退到最近一个已发布的日子
（最多回看 3 天，可用 `max_lookback_days` 调）；探测本身失败（网络异常）不盲目回退。
显式传 `day` 的调用保持原语义。

修复后活体验证（重启服务）：

```text
BTCUSDT 5m 2026-12-07  quality=ok  compared=288  mismatch_count=0
ETHUSDT 5m 2026-12-07  quality=insufficient  compared=0
SOLUSDT 5m 2026-12-07  quality=insufficient  compared=0
```

两点结论：

1. **BTCUSDT 5m 与官方归档逐字段一致（288 根 / 0 不一致）** —— 这是独立于 REST
   的第二条验证路径，与 DQ-00 的 REST 交叉验证互相印证。
2. ETHUSDT / SOLUSDT 当天 `compared=0`（本地该日无数据），说明这两个标的的历史
   仍有空洞，**未修复**，列入下一轮。

回归：`tests/test_vision_guard_fallback.py`。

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
