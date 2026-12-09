# 审计进度（AUDIT_PROGRESS）

> 恢复审计时**以本文件为准**，不以聊天记录为准。
> 规则：一轮只推进一个阶段；每阶段「读源码 → 拿实测/测试证据 → 修可确认的问题 → 补回归 → 提交」。
> 没有证据的猜测必须标记「待验证」，不得写成结论。

环境：NixOS，Python 3.13（`.venv`），FastAPI/Uvicorn 单 worker，SQLite WAL；
数据目录 `/run/media/lilei/DATATB/FinPulse`（autofs + NTFS，便携盘），交易库 `trading.db`。
真实资金下单全程禁用（live readiness = false）。

## 阶段状态

| 阶段 | 内容 | 状态 | 产出 |
|---|---|---|---|
| 0 | 文档体系与证据口径 | ✅ 完成 | 本文件、`TRADING_AUDIT.md`、`TRADING_PRICE_SYNC.md`、`DATA_QUALITY_AUDIT.md` |
| 1 | 交易与凭据（P0）：订单状态机、外部下单同步、UNKNOWN 恢复、密钥环启动竞态、存储身份 | ✅ 完成 | TR-01…TR-09 |
| 2 | 行情数据（P1）：K 线合并/聚合、OI/CVD 口径、REST 覆盖 WS、缺口回填 | 🟡 进行中 | DQ-01（已修+已回填）、DQ-04（已修）、DQ-02/DQ-03（待定位） |
| 3 | 异步与限频（P1）：事件循环阻塞、任务监管、429/418、客户端复用 | 🟡 进行中 | AR-01（已修）、AR-02（已修）、AR-03（已记） |
| 4 | 性能与可观测（P2）：soak 基线、健康面板、结构化日志 | ⏳ 未开始 | — |
| 5 | 安全与跨平台（P1/P2）：凭据边界、Electron、Windows/NixOS 差异 | ⏳ 未开始 | — |

## 重启验证（2026-12-09 12:14 / 12:18）

`systemctl --user restart finpulse-backend` 后逐项核对，全部符合预期：

```text
GET /api/trading/v1/status
  storage.db_path = /run/media/lilei/DATATB/FinPulse/trading.db
  storage.portable_active = true   storage.degraded = false
  paper READY / okx-demo READY(trading=true) / binance-readonly READY(trading=false)
  streams.okx-demo.last_message_age_s = 28   positions_connected = true

日志
  [app.market_data.history_guard] V2 history guard 已启动：3 symbols × 4 intervals
  [app.trading.service] 交易库就绪：/run/media/lilei/DATATB/FinPulse/trading.db

1m 缺口回填（DB 只读复核）
  repair_tasks#211 BTCUSDT 1m 1796731980000..1796785620000  status=done attempts=1
  原缺口区间现有 895 行（预期 ~894），缺口消失；仅剩当前未走完的尾根

错误语义（活体验证）
  GET /api/trading/v1/account/no-such-account -> 409 {"quality":"not_ready","retryable":true}
```

## 阶段 3 发现

| ID | 级别 | 问题 | 证据 | 状态 |
|---|---|---|---|---|
| AR-01 | P1 | V2 行情不共享 V1 的币安封禁状态：V1 已知被封到某个时刻，V2 仍每 300s 继续请求，可能延长封禁 | `app/market_data/ccxt_adapter.py` 只依赖 ccxt 内部 limiter，未引用 `binance_ratelimit` | 已修：`CcxtAdapter(limiter=...)`，封禁窗口内直接抛 `RateLimited` 不发请求；撞 418/429 回喂共享限频器 |
| AR-02 | P2 | 交易接口把「账户初始化中」当 502（网关错误），前端显示「数据异常」、运维误判 | 重启时 `GET /account/okx-demo` 连续 502 | 已修：`_trading_error()` 映射 not_ready→409；新增全局 `TradingServiceError` 处理器，未捕获也不再冒 500 |
| AR-03 | P2 | 资讯源 429 无冷却：coindesk 每轮都请求、每轮都 429（10 分钟 6 次） | `app/news/feeds.py` 仅 `raise_for_status()`，无 Retry-After/冷却 | **未修**，列入下一轮 |

已核查、未发现问题：凭据读取 `resolve()` 走 `to_thread` + timeout（不阻塞事件循环）；调度器三个同步任务持有引用并各自兜异常；`_attach_source` 有内部 try/except；限频器本身（滚动 60s 权重、90% 余量、418/429/451 区分、Retry-After、解禁唤醒）实现完整。

## 阶段 1 已完成核查（含证据）

见 `TRADING_AUDIT.md` 的「已确认并修复」与「已核查、未发现缺陷」两张表。要点：

- 价格链路 6 条（TR-01…TR-06）：有实测数据（books5 100ms / bbo-tbt 10ms / REST 往返 0.65–1.97s）与报文层断言。
- 存储与持久化 2 条（TR-07、TR-08）：`synchronous=FULL`；便携盘未挂载时禁止开仓并给出原因。
- 私有流有效性 1 条（TR-09）：静默 + 对账停摆 → DEGRADED。
- 状态机、幂等、UNKNOWN 恢复、外部订单导入、密钥环恢复：**已有测试覆盖，逐条读过实现，未发现缺陷**。

## 待验证 / 未覆盖（不得当成已修复）

1. Windows 11 实机（密钥环 DPAPI、打包、Electron 进程管理）——本轮未验证。
2. 真实 OKX demo 下单链路的端到端时序（本机无可用 demo key 轮换权限，未执行）。
3. 长时间 soak（>24h）与内存曲线——未运行，`scripts/indicator_soak.py` 只覆盖指标侧。
4. 交易所侧 429/418 的真实退避效果——未构造实盘限频。
5. 便携盘掉线（运行中断开）时 SQLite I/O 失败的表现——只在启动期做了身份校验，运行期未做故障注入。
6. hedge 模式下单（见 `TRADING_AUDIT.md` 缺口 1）。
7. 前端 `storage.degraded` 横幅只在代码层验证，未在真实降级环境下目视确认（本机便携盘正常）。

## 下一轮入口（阶段 3 收尾 → 阶段 4）

1. AR-03：资讯源 429 冷却（`app/news/feeds.py` 无 Retry-After/冷却，coindesk 每轮必 429）。
2. DQ-02：给 `MarketDataV2Engine.bars()` 加「最老返回时刻 / REST 排队耗时」埋点，
   确认未收盘根滞后是排队还是 `fresh` 判定过宽。
3. DQ-03：Vision 每日对账为什么全 error（读 `VisionGuard.compare` 与归档可用性）。
4. OI / CVD / 主动成交量：逐交易所确认官方可用周期；1d/1w 双所边界对照。
5. 阶段 4：建 soak 基线（内存/fd/任务数/事件循环延迟），把 `streams.silent`、
   `storage.degraded`、`repair.failed` 接进健康面板。

## 已知的运维风险（记录，不在本轮修复）

- 交易库位于 autofs 挂载的 NTFS 便携盘：盘未挂载已在启动期拦截（TR-08），但**运行中断开**仍会让 SQLite 报 I/O 错误；需要在阶段 3 增加运行期检测与只读降级。
- 服务用单 worker 运行，多 worker 会被 `TradingService.start()` 拒绝（已实现）。
