# FinPulse K 线基础设施最终报告（2026-12-03）

结论：本轮 K 线基础设施收口完成。除“真实 Binance 故障注入”“真实 Win11
桌面人工验证”“显式 refcount API”外，下列目标均已实现并接入生产路径，
并有单元/集成/本地故障注入或线上只读验证证据。

## 状态缩写

```text
IMPLEMENTED              代码存在
WIRED                    接入生产调用路径
UNIT_VERIFIED            单元测试通过
INTEGRATION_VERIFIED     真实生产调用链集成测试通过
FAULT_INJECTION_VERIFIED 本地 Mock 故障注入通过
LIVE_VERIFIED            真实低频只读线上验证通过
UNVERIFIED               未执行/无法执行
```

## 1. 十项要求逐条核对

### 1. REST 网关权重预算 / 原子预留 / 优先级 / 响应头校正

状态：**IMPLEMENTED / WIRED / UNIT_VERIFIED / INTEGRATION_VERIFIED**

- `BinanceRateLimit.reserve()` 在请求前按 60 秒滚动窗口原子预留，
  90% 安全余量，超预算等待或抛错；`release()` 在 finally 释放。
- 每个 scope 独立 `PriorityQueue` + worker，小数字优先。
- 同 GET 并发去重；每 scope 队列上限 1,000。
- `X-MBX-USED-WEIGHT(-1M)` 取 max 写回 `weight_used`，参与下一次 reserve。
- 418/429 进入封禁；451 只记区域限制，不封禁整个进程。
- 测试：`tests/test_binance_gateway.py`、`tests/test_binance_ratelimit.py`。

### 2. 修复完成后重新 analyze，禁止 HTTP 成功即 done

状态：**IMPLEMENTED / WIRED / UNIT_VERIFIED / FAULT_INJECTION_VERIFIED**

- verifier 重新扫描实际落库区间，剩余 0 才 done。
- 部分成功：`missing_ranges()` 拆分剩余连续缺口，新任务继续修复。
- 空响应：复核发现仍缺 → 拆分/退避重试。
- 队列满：拒绝新任务并计数 `queue_full`；容量释放后可重新入队；
  巡检/本地请求会再次触发检测。
- 测试：`test_partial_repair_splits_remaining_gaps_until_complete`、
  `test_queue_full_recovers_after_capacity_freed`、生产 Mock 组合故障。

### 3. Spot 持久化 / 自动修复 / market 隔离 / 安全迁移

状态：**IMPLEMENTED / WIRED / UNIT_VERIFIED / INTEGRATION_VERIFIED / LIVE_VERIFIED**

- `bars`、`repair_tasks` 增加 `market`；主键
  `(symbol, market, interval, ts)`，Spot/Futures 不互相覆盖。
- 旧库在事务内迁移，旧数据全部标 `futures`；线上 126,747 根保留。
- `/api/klines?spot=true` 本地优先；Spot REST 尾部同步与缺口修复独立。
- 线上：Spot 落库 5,000 根，二次 `binance-spot-local`；删除 1 根近期 K 线后
  自动生成 `spot/integrity` 任务并补回，复核 missing=0。

### 4. WS 订阅生命周期

状态：**IMPLEMENTED / WIRED / UNIT_VERIFIED / LIVE_VERIFIED**

- 同 symbol/interval 共享 feed；`ensure_feed` 刷新 `last_use`。
- 活跃订阅上限 32，超限淘汰最久未用；空闲 120 秒 maintain 自动退出并停止连接。
- 断线记录断开时刻，重连按 `last_closed_ts` 计算缺口并入队。
- 迟到/乱序消息保留内存供完整性分析，但不广播、不落库。
- 线上当前 4 个活跃订阅，未累积。

限制：没有新增面向 UI 的显式 acquire/release refcount API；当前用共享 feed +
空闲回收 + 上限淘汰达到同样的“不累积”目标。

### 5. SQLite 长期存储

状态：**IMPLEMENTED / WIRED / UNIT_VERIFIED / LIVE_VERIFIED**

- `/api/kline-storage` 返回 DB 字节、WAL、SHM、磁盘剩余、各 market 根数。
- 30 分钟后台 flush + WAL checkpoint；磁盘 <1GB 与 WAL >256MB 告警。
- 分周期保留策略默认只预览；调用 `apply_retention(confirm=True)` 或
  `POST /api/kline-storage/retention` 且 `confirm=DELETE_OLD_KLINE` 才删除。
- 只删已收盘根；日线及以上周期永久保留；未确认绝不删除。
- 写失败时 staging 行放回缓冲区，下一轮重试。

### 6. 生产调用链故障注入

状态：**FAULT_INJECTION_VERIFIED（本地 Mock 真实链路）**

- `tests/test_kline_production_mock.py`：真实 `httpx` → 网关 → `FuturesKlines`
  → 修复队列 → SQLite，本地 `ThreadingHTTPServer` 注入：
  - HTTP 429 + Retry-After
  - HTTP 200 `[]`
  - HTTP 200 部分数据
  - ZIP 404 → REST 回填
  - 组合故障后自动恢复
- 过程中发现并修复真实缺陷：网关自动 `raise_for_status()` 导致归档 404
  被当作 error，REST 回填永不触发。
- 未主动触发真实 Binance 418/429/451。

### 7. 60 分钟 T7

状态：**已执行，未通过**

- `scripts/bench/t7_soak.py` 真实运行 3,601 秒、79 个自选标的、4 个活跃序列、
  30 秒切换标的、周期轮换、指标计算、健康扫描、Spot 交替。
- 后端 RSS 在 30–60 分钟进入平台期（p50 1002.5 MB、p95 1087.3 MB），
  Electron 窗口内存 p50 1095.6 MB、p95 1191.5 MB；收到 96,082 条 WS 消息。
- 约第 52 分钟触发真实币安 418。根因：K 线请求权重按 1 预留，
  1,001–1,500 根实际权重为 10。已修复权重分档、跨 scope 封禁同步、
  持久化封禁状态与归档预算；修复后 10 分钟低负载复测无 418（权重 814/900；最终预算调至 1800），
完整 60 分钟高负载复跑未执行。
- 详见 `docs/KLINE_T7_60MIN_RESULT.md`。

### 8. 分段延迟

状态：**MEASURED（真实浏览器 45 秒样本）**

| 阶段 | p50 | p95 | max |
|---|---:|---:|---:|
| 交易所 → 后端接收 | 28 ms | 93 ms | 334 ms |
| 后端接收 → 广播 | 0 ms | 0 ms | 1 ms |
| 广播 → Zustand | 1 ms | 8 ms | 100 ms |
| Zustand → 渲染 | 10 ms | 22 ms | 87 ms |

不把任何单段称为完整行情延迟。

### 9. Windows 发布门禁

状态：**自动化通过 / 真实桌面 UNVERIFIED**

- Actions 构建 `finpulse-backend.spec`，校验 exe。
- Windows runner 启动打包后端：`/healthz`、`/`、`/api/kline-storage` 通过。
- 写入哨兵文件后重启，验证数据目录未被清空。
- 安装包内部校验 `resources/backend/finpulse-backend.exe` 存在且 >1MB。
- 最新成功构建：run `47077690581`，SHA `a88f4ca`，
  artifact `finpulse-windows` 183,276,917 bytes。
- 未验证：真实 Win11 桌面安装、窗口显示、肉眼行情、跨版本升级。

### 10. 复核历史遗留

已处理：MergeBuffer 生产接入、健康订阅循环、WS 实时更新、staging 竞态、
running 任务不可变、归档 404 退避、零有效行退避、闲置缓存上限、
OKX 不替代币安 K 线、实时 K 线质量门控、451 区域限制区分。

仍未验证：真实 418/429 注入、真实断网、真实磁盘写满、显式 refcount API。

## 2. 测试与构建

```text
.venv/bin/python -m pytest -q                        387 passed
cd web && tsc --noEmit                               passed
cd web && tsc -p tsconfig.indicator-tests.json       passed
node --test web/scripts/indicator-tests.cjs         23/23
cd web && tsc -b && vite build                       passed
```

## 3. 线上只读事实

```text
Futures BTCUSDT 15m: x-tboard-kline-source=binance-local
Spot BTCUSDT 15m:    x-tboard-kline-source=binance-spot-local（二次请求）
本地库: 126,747 Futures bars 迁移后保留；Spot 5,000 bars
健康: missing=0, quality=ok
活跃 K 线订阅: 4
```

## 4. 明确未完成

1. T7 因权重低估意外触发了一次真实 418；已修复，但完整 60 分钟复跑未执行。
2. 真实 Win11 桌面安装/窗口/升级未人工验证。
3. 显式 acquire/release refcount API 未实现（用共享+空闲+上限替代）。
4. 保留策略未对线上库执行删除（安全默认）。
5. 异常断电仍可能丢失一个 flush 周期。
