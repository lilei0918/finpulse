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
| 2 | 行情数据（P1）：K 线合并/聚合、OI/CVD 口径、REST 覆盖 WS、缺口回填 | 🟡 进行中 | DQ-01（已修）、DQ-04（已修）、DQ-02/DQ-03（待定位） |
| 3 | 异步与限频（P1）：事件循环阻塞、任务监管、429/418、客户端复用 | ⏳ 未开始 | — |
| 4 | 性能与可观测（P2）：soak 基线、健康面板、结构化日志 | ⏳ 未开始 | — |
| 5 | 安全与跨平台（P1/P2）：凭据边界、Electron、Windows/NixOS 差异 | ⏳ 未开始 | — |

## 下一轮入口（阶段 2 收尾）

1. 定位 DQ-02：给 `MarketDataV2Engine.bars()` 加「本次返回的数据最老时刻 / REST 排队耗时」
   埋点，确认未收盘根滞后是排队还是 fresh 判定过宽。
2. 定位 DQ-03：Vision 每日对账为什么全 error（读 `VisionGuard.compare` 与归档可用性）。
3. OI / CVD / 主动成交量：逐交易所确认官方可用周期，不提供的必须 `insufficient`。
4. 1d/1w 双所（Binance + OKX）边界对照，确认周/日对齐没有漂移。
5. 重启服务，验证守卫自动为 1m 空洞入队并完成回填（DQ-01 的遗留项）。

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

## 下一轮入口（阶段 2）

1. 读 `app/market_data_v2/**`（或等价模块）与 `KlineStore`、`MergeBuffer`：
   - REST 历史与 WS 实时合并时的 `closed` 语义、source 优先级、乱序处理；
   - 1m/3m/5m/15m/30m/1h/4h/1d/1w 的聚合规则与边界（周线起始、UTC 对齐）；
   - 缺口检测与回填是否有可追踪记录（不允许插值/零填充）。
2. 用**交易所官方 REST**（本机可直连 OKX/Binance）抽样比对同一周期最近 N 根 K 线的 OHLCV；
   交叉验证不依赖 FinPulse 自身的两套实现。
3. OI / CVD / 主动成交量的口径与可用周期，逐交易所确认官方是否提供；不提供的必须标 `insufficient`。
4. 产出 `DATA_QUALITY_AUDIT.md`（如与既有 `DATA_AUDIT.md` 重复则并入）。

## 已知的运维风险（记录，不在本轮修复）

- 交易库位于 autofs 挂载的 NTFS 便携盘：盘未挂载已在启动期拦截（TR-08），但**运行中断开**仍会让 SQLite 报 I/O 错误；需要在阶段 3 增加运行期检测与只读降级。
- 服务用单 worker 运行，多 worker 会被 `TradingService.start()` 拒绝（已实现）。
