# K 线数据生命周期设计（2026-12-03）

## 1. 目标与边界

解决 K 线的**缺失、重复、乱序、延迟、断线、限频、不一致**七类问题，覆盖从采集、持久化、修复到消费的完整生命周期。

硬约束（来自 AGENTS.md）：
- 币安标的只用币安官方数据（REST / WebSocket / Binance Vision），**禁止 OKX/Gate 替代**。
- 缺失值一律 `null`，禁止 0 填充与插值。
- `/api/klines` 保持原始数组透传；新增能力走新端点且带 `quality`/`source`/`coverage_start`。
- 不阻塞事件循环；不做高频同步 SQLite 写；无上限缓存。
- 不引入自动交易。

## 2. 现状缺口（代码审查结论）

| 层 | 现状 | 缺陷 |
|---|---|---|
| 持久化 | 全部内存（`FeedCache` / `KlineCache` / `live`） | 重启全丢，无本地历史底座 |
| REST 限频 | main / futures_klines / search / binance_futures / derivatives 各自 5 套状态 | 单位不统一、不读 `Retry-After` / `X-MBX-USED-WEIGHT`、各自重试 |
| WS 回补 | 重连只重订阅 | 断线窗口的根永久缺失；图表连接状态不上报 |
| 完整性 | 仅 ts 去重 | 无缺失/乱序/OHLC/未收盘检测；已加载分片不再校验 |
| 修复队列 | 无 | 退避状态内存态，重启丢失，无优先级/合并 |
| 源合并 | `combined.update(live)` | WS 6 列覆盖归档 12 列，成交额等丢失；无幂等规则 |
| 指标门控 | 仅 `min_bars` | 缺口静默计算；`Candle.from_binance_row` 用 `or 0.0` 违反真实性 |
| 前端健康 | 仅来源文本 | 无缺失数、完整率、待修复、WS/REST 状态 |

## 3. 增量架构

```
币安 Vision ZIP ─┐
币安 REST ───────┼─→ MergeBuffer（幂等/去重/收盘保护）─→ SQLite(kline.db)
币安 WS kline ───┘                                    │
       │                                              ├─→ FeedCache.history（内存热路径）
       │                                              ├─→ IntegrityChecker ─→ RepairQueue
       └── on_state_change(断开/恢复) ─→ 计算缺口区间 ────┘         │
                                                                  └─→ REST limiter 解禁后自动执行
                                                                             │
/api/klines（原样）← bars() ← 内存 + 本地库 ←──────────────────────────────┘
/api/kline-health（新）← 健康快照（来源/WS/REST/缺失/完整率/待修复）
指标/判读 ← 复用 /api/klines + integrity 标记 → quality=partial 门控
```

### 3.1 新增模块

| 模块 | 职责 | 依赖 |
|---|---|---|
| `app/kline_db.py` | SQLite 持久化：bars / shards / repair_tasks，幂等 upsert，按 ts 排序查询 | 标准库 sqlite3，复用 `paths.cache_dir()` |
| `app/kline_integrity.py` | 纯函数完整性检测：缺失/重复/乱序/ts 异常/OHLC 异常/未收盘；周期边界对齐 | 无 IO |
| `app/binance_ratelimit.py` | 全局限频器：权重、并发、418/429、`Retry-After`、Header、统一退避 | httpx |
| `app/kline_repair.py` | 持久化缺口任务队列：去重、合并、优先级、指数退避、重启恢复、解禁唤醒 | kline_db + ratelimit |
| `app/kline_merge.py` | 三源合并规则：幂等、去重、未收盘更新、已收盘保护 | 纯逻辑 |

### 3.2 接线点（最小改动）

- `app/sources/futures_klines.py`：`FeedCache` 挂载 `kline_db`；`on_kline` 写 MergeBuffer；`on_state_change` 触发缺口检测；`maintain()` 巡检完整性并入队。
- `app/main.py`：lifespan 装配 db/limiter/repair worker；关停时 flush；`/api/health` 增加 kline 段；新增 `/api/kline-health`；指标端点加 `quality`/`coverage_start` 门控。
- `app/indicators/types.py`：`or 0.0` → `None`，遵守数据真实性。
- `web/src/types.ts` + `HealthDashboard.tsx`：健康状态展示。
- **不修改** `/api/klines` 返回格式、图表组件结构、行情 WS 订阅。

### 3.3 关键规则

1. **来源纯净**：币安标的的 K 线只来自 `data.binance.vision` ZIP、`fapi/v1/klines`、`fstream kline`。移除 `contract_fallback` 中对 crypto 的 OKX swap 自动兜底；加密币安永续缺口走归档+REST。OKX 仅保留在用户显式切换的行情源模式（非 K 线替代）。
2. **回补区间**：`gap_start = 最后一根已确认收盘 K 线的开盘 ts + step`，`gap_end = 当前周期起点`。以断开时刻与恢复时刻共同界定，不拉固定根数。上市时间未知时以本地最早根为 `coverage_start`，不误判上市前为缺口。
3. **合并优先级**：同 ts 同 OHLCV → 幂等；归档 ZIP 与 REST 的已收盘根不被 WS 覆盖；未收盘根持续由 WS 更新，收盘后锁定；迟到数据按 ts 归位而非追加。
4. **完整性检测**：仅检查 `[coverage_start, 最后已收盘根]` 区间，周期性边界用 `period_start` 对齐；`1d/3d/1w` 按 UTC 日界，避开交易所时区差异误判；未收盘根单列标记不算缺失。
5. **限频统一**：所有币安 klines REST 请求经同一 limiter；429/418 解析 `Retry-After` 与正文 `banned until N`，写入全局 `ban_until_ms`；并发上限 3；解禁时唤醒 repair worker。
6. **门控**：`IntegrityReport.has_gap` 为真时，指标结果 `quality=partial`、`detail` 标明缺失数；判读结果不得输出确定性方向信号（`signal_strength=0` + `data_incomplete=true`）。

## 4. 测试策略

- 单元：纯函数（integrity/merge/db/queue/ratelimit）用 Mock 客户端与内存 DB。
- 故障注入：3s/30s/5min/1h 断线、跨收盘边界、ZIP 404、REST 429/418、三故障组合、限频解除、进程重启（新建实例读取同一 DB）、乱序迟到、多标的并发、缓存与 DB 一致性、修复后指标重算。
- 禁止真实高频请求触发币安封禁；集成冒烟只用低频只读请求。
- 严格区分：单元通过 / 集成通过 / 线上验证通过。

## 5. 成功标准

币安官方数据可用时，网络短断、程序重启、归档延迟、API 临时限频均可自动发现并补齐，无需手工刷新或重启。
