# FinPulse Trading V1 架构

## 边界

交易子系统与行情子系统故障隔离：

```text
Market Data: CCXT REST / Cryptofeed / Binance Vision / SQLite
Trading V1:  CCXT async adapter / OMS / Risk / SQLite WAL
```

交易服务单独开关：

```text
FINPULSE_TRADING_V1_ENABLED=1
```

默认关闭；行情、资讯、指标、图表不依赖交易服务。

## 模块

| 模块 | 文件 | 当前状态 |
|---|---|---|
| Decimal 模型/状态机 | `app/trading/models.py` | 已实现 |
| 事件总线 | `app/trading/events.py` | 已实现 |
| SQLite 仓储 | `app/trading/repository.py` | 已实现 |
| 风险引擎 | `app/trading/risk.py` | 已实现基础规则 |
| OMS | `app/trading/oms.py` | 已实现提交/撤单/对账基础 |
| CCXT adapter | `app/trading/adapters/ccxt_adapter.py` | OKX/Binance 只读/模拟 |
| Reconciliation | `app/trading/reconciliation.py` | 启动/30s 对账、外部订单导入 |
| Private WS | `app/trading/streams.py` | CCXT Pro 私有订单/持仓流 |
| Paper Trading | `app/trading/adapters/paper.py` | 复用 OMS/风控/SQLite |
| 服务门面 | `app/trading/service.py` | 已实现 |
| REST API | `app/main.py` `/api/trading/v1/*` | 已实现 |
| 交易 UI | 现有 OKX 面板 + 新 OMS API | UI 尚未迁移到 OMS |

## 订单状态机

```text
CREATED -> VALIDATING -> SUBMITTING
  -> ACKNOWLEDGED / OPEN / PARTIALLY_FILLED / FILLED
  -> CANCEL_PENDING -> CANCELED
  -> REJECTED / EXPIRED / UNKNOWN
```

- 非法迁移会被 OMS 拒绝并抛出错误。
- `UNKNOWN` 只能通过交易所查询进入确定状态。
- 下单超时/网络错误进入 `UNKNOWN`，**绝不自动重发**。
- 重复 `client_order_id` 直接返回已有订单，不再次提交。

## 幂等与持久化

防重复下单：

- 前端 client_order_id + OMS 幂等
- 后端指纹去重：同账户/品种/方向/类型/数量/价格/ReduceOnly，在
  `FINPULSE_TRADING_DUPLICATE_WINDOW_MS`（默认 2000ms）内且原单未终态时拒绝
- 拒绝写 risk/audit 日志

SQLite WAL 表：

```text
accounts, orders, fills, positions, order_events,
risk_events, balances, audit_log, trading_meta
```

- `UNIQUE(account_id, client_order_id)` 防重复订单。
- `UNIQUE(order_local_id, exchange_fill_id)` 防重复成交。
- 所有状态变化写 `order_events`。
- 所有资金数值存 TEXT/Decimal，不用 float 计算。
- 本地订单状态与交易所回报分离，交易所为最终事实源。

## 风险引擎

当前规则：

- 紧急停止
- 数量/价格合法性
- 杠杆上限
- 行情时间戳过期
- 单笔名义金额
- 账户名义敞口
- 最大持仓数量
- 最大未成交委托数
- 每日最大亏损（UTC 当日已实现 PnL，按平仓腿汇总）
- 保证金占用率
- Reduce Only 例外

前端不能绕过：新 OMS 下单 API 在后端调用 `RiskEngine`。

## API

```text
GET  /api/trading/v1/status
GET  /api/trading/v1/accounts
GET  /api/trading/v1/account/{account_id}
GET  /api/trading/v1/positions/{account_id}
GET  /api/trading/v1/orders/{account_id}
POST /api/trading/v1/order
POST /api/trading/v1/orders/{account_id}/{local_id}/cancel
POST /api/trading/v1/orders/{account_id}/{local_id}/reconcile
```

保护：

- 只接受本机 `127.0.0.1/::1` 请求。
- 可选 `FINPULSE_TRADING_API_TOKEN`，请求头 `X-Trading-Token`。
- 默认只为 OKX demo / Binance testnet 注册 adapter。
- `live` 模式 adapter 为只读，除非显式构造 `allow_live=True`（当前服务不这样做）。

## 对账

`ReconciliationEngine` 在服务启动后立即运行，之后每 30 秒：

- 拉取账户/持仓快照；
- 拉取当前未成交订单；
- 更新本地 OPEN/UNKNOWN 订单；
- 把交易所网页/手机端创建的外部订单导入本地（`strategy_tag=external`）；
- 查询不在 open list 中的本地订单，必要时进入 UNKNOWN；
- 所有动作写 audit/order_events。

API：

```text
POST /api/trading/v1/reconcile?account_id=...
```

- Binance 默认账本为 `binance-readonly`；CCXT 4.5 已移除 Binance futures testnet，改用
  `enable_demo_trading`，但必须使用 Binance demo API Key，因此默认只读。
- OKX demo 对账和订单提交已验证。

## 私有 WebSocket

`PrivateOrderStream` 使用 CCXT Pro：

- `watch_orders`
- `watch_positions`
- OKX 私有 WS 使用 `:443`（OKX 已通知 `:8443` 退役）
- Binance 使用 demo/read-only 配置
- 断线自动重连，状态写入 `/api/trading/v1/status.streams`
- REST 对账仍是最终补偿来源

前端专用 WebSocket：

```text
ws://127.0.0.1:8765/ws/trading
```

连接后先收到 snapshot，随后接收 `order.*`、`order.external` 等事件和 20s 心跳。

## 图表交易线

新 OMS 提供：

```text
GET /api/trading/v1/chart?symbol=BTC/USDT:USDT
```

K 线图每 5 秒读取本地 OMS 持仓/委托并绘制：

- 持仓开仓价线（`持仓多/持仓空`）
- 强平价线（若有真实数据）
- 未成交限价委托线（`委托买/委托卖`）
- 条件单触发价线（本地/原生/移动止损）
- 拖动未成交委托线，本地显示“改单预览”，松手后二次确认调用 modify API
- 右键点击持仓线/委托线弹出操作菜单：
  - 持仓线：市价平仓
  - 委托线：撤销委托

这些线与价格提醒线不同：提醒线静态，OMS 线来自真实本地 OMS 状态。
图表读取失败不会影响行情/K 线。

## 成交记录

`GET /api/trading/v1/fills/{account_id}` 从 CCXT `fetch_my_trades` 同步成交并
写入 SQLite fills 表，按交易所成交 ID 幂等去重。OMS 面板展示：

- 时间、品种、方向、价格、数量、手续费/币种。

实测：OKX demo 市价开仓和平仓各产生一笔成交，手续费写入正确。

## 新 OMS 交易面板

交易面板顶部增加：

```text
币安 / OKX / OMS
```

OMS 面板：

- 账户选择（okx-demo / binance-readonly）
- 权益/可用/持仓/本地订单
- 限价/市价、买卖、杠杆、Reduce Only
- 后端风险预览
- 下单、撤单、对账、平仓
- `/ws/trading` 订单事件触发自动刷新

## 已验证

- OMS 单元测试：幂等、状态迁移、超时 UNKNOWN、风控拒绝。
- 仓储测试：订单/成交唯一约束、health。
- CCXT OKX 模拟盘账户读取成功。
- 通过 OMS 在 OKX 模拟盘挂出限价单，状态 ACK -> OPEN，随后 cancel -> CANCELED。
- 全后端测试通过。

## 已知限制（必须继续做）

- 私有 WS 已接入，但尚未做成交级完整回放/条件委托历史。
- 对账已覆盖账户/持仓/当前委托/外部订单；尚无成交级回放和条件委托历史。
- Binance 当前只读；如需 demo 交易必须配置 Binance demo API Key。
- 没有把现有 OKX/Binance UI 迁到新 OMS；两套交易入口暂时并存。
- 没有 OS 凭据库，当前密钥来自本机 `.env`（已 gitignore）。
- 没有 Paper Trading 与新 OMS 的共用。
- 风控规则是基础版，尚未有完整保证金/强平/滑点模型。
- 没有交易统计/复盘页面。
- 实盘交易未启用。


## 历史筛选与导出

- `GET /api/trading/v1/orders/{account}` 支持 `symbol/since/until/limit`
- `GET /api/trading/v1/fills/{account}` 支持同样筛选
- `GET /api/trading/v1/export/{account}?kind=orders|fills&format=csv|json`
- OMS 面板提供“订单 CSV / 成交 CSV”下载


## 改单/批量撤单能力

`app/trading/capabilities.py` 明确记录交易所能力；只有能力为 true 才允许 UI 操作。

- `POST /api/trading/v1/orders/{account}/{local_id}/modify`
  - 仅限价单
  - 后端重新跑风控
  - OKX/Binance CCXT `edit_order`（Binance 只读时禁用）
- `POST /api/trading/v1/cancel-all/{account}`
  - 优先交易所批量撤单
  - 不支持时逐笔撤本地未完成订单
- `GET /api/trading/v1/capabilities`

实测 OKX demo：限价单改价成功，撤销全部后本地/交易所均无挂单。


## 附加止盈止损

OMS 下单支持可选：

```text
stop_loss
take_profit
```

- 后端 RiskEngine 校验方向：多单止损 < 入场 < 止盈，空单相反。
- CCXT OKX 映射为 `attachAlgoOrds`，触发类型 `last`，市价执行。
- 图表从 OMS 订单字段绘制“止损 / 止盈”虚线。
- 实测 OKX demo 订单在交易所返回 `attachAlgoOrds`，包含 `slTriggerPx=39000`、`tpTriggerPx=41000`。

注意：附加保护单的查询目前仍依赖订单字段；独立条件委托/保护单列表尚未持久化。


## 交易统计

`GET /api/trading/v1/stats/{account_id}` 返回：

- 订单数/状态分布
- 成交笔数
- 买入/卖出/总名义
- USDT 手续费
- 持仓数
- 权益快照点
- 首/末权益和变化（明确标注未做现金流调整）
- 已实现盈亏（平均成本法，扣除 USDT 手续费）
- 平仓笔数、胜率、Profit Factor、平均盈利/亏损
- 权益最大回撤

成交名义使用 `qty × contractSize × price`，合约不会再误用张数直接乘价格。


## Paper Trading

`PaperAdapter` 与真实 adapter 使用同一套 OMS、RiskEngine 和 SQLite：

- 初始资金默认 100,000 USDT（`FINPULSE_TRADING_PAPER_BALANCE`）
- 市价单立即按当前行情成交
- 限价单等待行情触及后由 paper matching task 成交
- 手续费固定 0.0005（可配置）
- 持仓/余额/成交持久化在 `trading_meta`
- OMS 状态机、风控、成交统计完全复用

局限：

- 无订单簿/部分成交/真实滑点
- 无真实保证金/强平
- 不模拟资金费率
- 仅用于策略与流程验证，不代表真实成交能力


## 交易复盘备注

`trade_notes` 表按本地订单 ID 保存：

- note 复盘内容
- reason 交易理由
- tags 策略标签
- screenshot 截图路径/URL

API：

```text
GET  /api/trading/v1/notes
GET  /api/trading/v1/notes/{local_id}
POST /api/trading/v1/notes/{local_id}
```

OMS 订单行提供“备注”入口。备注与订单/成交同库持久化。


## 凭证管理

`app/trading/credentials.py` 支持：

- Linux Secret Service（`secret-tool`，已验证可用）
- Python keyring（Windows/macOS，若安装）
- 环境变量仅作为显式 fallback

密钥以 JSON 存入：

```text
service=finpulse-trading account=<account_id>
```

API：

```text
GET  /api/trading/v1/credentials/status   # 只返回 backend/available，不返回密钥
POST /api/trading/v1/credentials/{account}
DELETE /api/trading/v1/credentials/{account}
```

迁移脚本：

```bash
.venv313/bin/python scripts/trading_credentials_migrate.py --apply
```

当前本机 OKX/Binance 凭证已迁移到 Secret Service；`status` 显示
`backend=secret-service`。

旧 OKX 交易客户端和 Binance 只读客户端也已改为优先使用 CredentialManager。
`.env` 中的交易密钥已移除，并通过 systemd drop-in 设置：

```text
FINPULSE_TRADING_ALLOW_ENV_CREDENTIALS=0
```

当前 `env_fallback=false`，两个交易所账户、私有 WS 和旧 OKX 面板均正常。


## 策略标签绩效

`GET /api/trading/v1/tags/performance?account_id=...`：

- 按交易备注中的 tags 归集
- 统计订单数、成交笔数、名义金额、手续费、涉及品种
- 逐笔成交标签优先于订单标签
- 已实现盈亏按平仓腿标签归因
- 胜率按平仓腿统计
- `fill_notes` 表按交易所成交 ID 保存备注和策略标签

OMS 面板显示标签绩效表。


## 逐笔成交标签

API：

```text
GET  /api/trading/v1/fill-notes
GET  /api/trading/v1/fill-notes/{exchange_fill_id}
POST /api/trading/v1/fill-notes/{exchange_fill_id}
```

标签优先级：

```text
成交级标签 > 订单级标签
```

这样开仓腿、平仓腿可分别归因。


## 本地条件委托

第一版条件单为**本地执行**，不是交易所托管：

- SQLite `conditional_orders`
- 每秒检查行情
- 触发后走同一 OMS/RiskEngine 下单
- 服务离线时不保证执行
- 明确标记 `本地条件单（服务在线触发）`

API：

```text
GET    /api/trading/v1/conditional?account_id=...
POST   /api/trading/v1/conditional
DELETE /api/trading/v1/conditional/{id}
```

支持方向 `above/below`、市价/限价触发、Reduce Only。

实测 paper 条件单：

```text
trigger_price=1, direction=above
status: ARMED -> TRIGGERED
linked_order: ord-...
```

### 交易所原生条件单

OKX 原生已接入：

- 触发单 `trigger`：`triggerPx` + `orderPx`（限价或 -1 市价）
- 移动止损 `move_order_stop`：`callbackRatio`
- 同步：pending 列表 + algo history 判断 `effective`/`canceled`/`order_failed`

API 仍为：

```text
POST /api/trading/v1/conditional
```

请求加：

```json
{"native": true, "kind": "trigger"}
```

或：

```json
{"native": true, "kind": "trailing", "trailing_percent": "0.01"}
```

原生条件单不依赖本地监控；本地条件单仍标明“服务在线触发”。
交易所不支持时后端返回明确错误，不静默模拟。

### 原生移动止损实测

OKX 模拟盘：

```text
开仓 0.01 BTC-USDT-SWAP
创建 move_order_stop
side=sell / reduceOnly=true / callbackRatio=0.01
algo 状态 live
撤销成功
```

Capability 矩阵：

```text
okx: native_trigger=true, native_trailing=true
binance: native_trigger=false, native_trailing=false
```

### 移动止损触发实测

OKX 模拟盘：

```text
开仓 0.01
创建 move_order_stop：sell / reduceOnly / callbackRatio=0.0001
algo 从 pending 消失
history.state=effective
条件单状态同步为 TRIGGERED
账户持仓归零
```


## 部分平仓

`POST /api/trading/v1/close` 支持：

```json
{"account_id":"paper","symbol":"BTC/USDT:USDT","qty":"0.001"}
```

- 省略 qty 或 fraction=1 -> 全部平仓
- qty 必须 0 < qty <= 当前持仓
- 仍使用 Reduce Only 市价单
- 部分平仓后剩余持仓保留

实测 paper：开 0.002，平 0.001，剩余 0.001，再全平归零。


## 保证金风险字段

账户快照现在保留：

- total_equity
- available_balance
- used_margin
- maintenance_margin（OKX mmr / Binance totalMaintMargin）
- margin_ratio（若交易所返回）

风险预览额外返回：

- estimated_taker_fee
- estimated_stop_loss
- available_balance / used_margin / maintenance_margin / margin_ratio
- liquidation_price

强平价：

- 逐仓 + OKX：读取 `position-tiers` 的 mmr，按档位估算
- 计算方法明确标注 `isolated-tier-mm-estimate (fees/funding excluded)`
- 全仓无其它持仓时，按账户权益做单仓估算，明确标注 fees/funding/其它仓位未计入
- 全仓已有其它持仓/缺少档位时返回 null 和 unavailable 原因
- 不使用简单杠杆倒数冒充真实强平价

实测 10x 逐仓多单 40000：估算强平约 36,144.58，mmr=0.004。
全仓公式已单元测试；实盘只对无其它持仓的单仓场景给估算。


## 外部成交同步

`sync_fills` 对不在本地的成交自动创建外部订单占位：

```text
strategy_tag=external
status=FILLED
exchange_order_id=<交易所订单号>
```

- 通过 `(account_id, exchange_order_id)` 去重
- 成交写 fills，带 contract_size/notional
- 参与交易统计/标签归因
- UI 订单表标记“外部”

实测 OKX 历史成交导入 100 笔成交，并生成外部订单占位。


## 每日亏损风控

`_risk_context` 会从当日 fills 计算已实现盈亏，并交给 RiskEngine：

- 已实现亏损 <= -max_daily_loss 时拒绝新开仓
- 风控预览返回 `realized_pnl_today` 和 `max_daily_loss`
- 仅统计已平仓腿，不含未实现盈亏


## 多账户资产聚合

`GET /api/trading/v1/portfolio`：

- 并行读取各账户账户快照（20s 超时）
- 保留每个账户的原始交易所/模式/余额/保证金/持仓
- 返回全账户合计权益、可用、已用保证金、未实现盈亏、持仓数
- 单个账户失败不阻塞其它账户，整体 quality=partial

当前实测：

```text
paper   99999.79
okx     5380.16
binance 14.69
total   105394.65
```

OMS 顶部同时显示当前账户权益与全账户权益。


## 凭证连接测试与权限检查

`POST /api/trading/v1/credentials/{account_id}/test`：

- 实际读取账户余额/权益
- OKX 返回 `perm/acctLv/posMode`
- Binance 返回 read/futures/withdraw 权限
- 不返回任何 Secret/Passphrase
- 发现提现权限、无合约权限等会返回 warning

实测：

```text
OKX: perm=read_only,trade acctLv=2 posMode=net_mode
Binance: enableReading=true enableFutures=false enableWithdrawals=false
```


## 组合维持保证金

`GET /api/trading/v1/risk/portfolio/{account_id}`：

- 读取当前持仓和 mark price
- 按 OKX position tiers 计算每个仓位的维持保证金
- 汇总维持保证金与权益保证金率
- 缺 tier 时 quality=partial 并列出缺失品种
- 明确不包含手续费/资金费率

无持仓时返回 0 / margin_ratio=0。


## 紧急停止开仓

API：

```text
GET  /api/trading/v1/risk/emergency-stop
POST /api/trading/v1/risk/emergency-stop  {"enabled": true}
```

- 持久化到 `trading_meta`
- 服务重启后保持
- 开启时拒绝所有新开仓
- **允许 Reduce Only 平仓/减仓**
- OMS 面板提供紧急停止按钮

实测开启后 paper 新开仓返回 `quality=rejected/status=REJECTED`。


## 盘口与成交

`GET /api/trading/v1/market/{account_id}/depth?symbol=...&limit=15`：

- 使用账户 adapter 的公共行情接口
- 返回 bids/asks 前 N 档和最近成交
- Paper/不支持账户返回 `quality=unsupported`
- OMS 面板每 2 秒刷新盘口/最新成交

实测 OKX demo：5 档买卖价 + 最新成交正常。


`/api/trading/v1/chart` 也返回当前 symbol 的 ARMED 条件单，图表绘制触发线。
实测本地条件单 trigger_price=100000 显示在图表，撤销后移除。


## 可展开交易工作区

OMS 面板头部提供展开/恢复按钮：

- 展开为固定全屏工作区
- 左侧下单表单，右侧订单/持仓/条件单/成交/标签/盘口
- 保留账户、全账户权益、紧急停止、全部撤单
- 不重建页面，仅切换布局

浏览器实测展开/恢复无 console 错误。


## OMS 快捷键与订单筛选

OMS 面板：

```text
B   做多/买入
S   做空/卖出
C   平第一笔持仓
Esc 收起展开工作区/关闭面板
```

订单筛选：

```text
全部 / 未完成 / 已成交 / 已撤销 / 外部
```

筛选为前端展示过滤，不改变后端查询。


## 审计与风控事件查询

```text
GET /api/trading/v1/audit?limit=...
GET /api/trading/v1/risk-events?account_id=...&limit=...
```

- 审计日志按 action 前缀过滤
- 风控事件可按账户过滤
- 只返回事件/规则/详情，不返回密钥


## Windows 打包

`win-build-53` 已包含 Trading V1 模块（默认仍由 `FINPULSE_TRADING_V1_ENABLED` 控制）。
PyInstaller spec 显式收集 `ccxt.pro`/`aiohttp`。打包后 CI smoke 验证 health/frontend/storage/重启数据保留。


## 保证金模式 UI

OMS 下单支持：

- 全仓 `cross`
- 逐仓 `isolated`

下单与风险预览都传入 `margin_mode`；逐仓时风险预览走 OKX position-tier 强平估算。
条件单创建也携带杠杆/保证金模式。


## 合约持仓名义敞口

PositionState 增加 `contract_size`：

- CCXT 持仓读取 `contractSize`
- Paper 为 1
- RiskEngine 计算持仓名义敞口时使用 `abs(qty) * contract_size * mark/entry`
- 避免把 OKX 合约张数直接当作币数量，导致敞口放大 100 倍

示例：100 张 BTC-USDT-SWAP（contractSize=0.01）在 100 USDT 时名义为 100 USDT，而非 10,000 USDT。


## Windows 凭据后端

Windows 构建包含 `keyring`，CredentialManager 优先使用：

```text
Linux: Secret Service (secret-tool)
Windows/macOS: keyring / Windows Credential Manager
```

`keyring` 仅 win32 依赖，PyInstaller spec 收集其 backend。当前 Linux 环境无法验证 Windows
Credential Manager 实际写入/读取，标记为待 Windows 11 真机验证。


## Binance 权限状态

用户当前明确暂不开通 Binance 合约权限；交易模块将 Binance 保持为只读账户，
不会发起合约下单，也不依赖该权限完成 OKX/Paper 功能。


## 杠杆设置

OMS 在风控通过后、下单前调用交易所 `set_leverage`：

- 先风控，避免被拒订单仍修改杠杆
- OKX 传 `marginMode`
- Binance 只读账户不会调用
- 失败则本地订单 REJECTED，不继续下单

实测 OKX demo 平仓后设置 10x，开仓后持仓 leverage=10（此前可能仍是账户默认 30x）。


## 凭证管理 UI

OMS 头部“凭证管理”：

- 选择账户（okx-demo/binance-readonly/binance-testnet）
- 输入 API Key / Secret / OKX Passphrase
- 保存到系统凭据存储
- 测试连接（余额/权限/warning）
- 密钥输入不回显，不写入 localStorage，不返回浏览器


杠杆必须为整数；非整数在 RiskEngine 阶段拒绝，避免 UI 输入 10.5 但交易所只接受整数。


## 冒烟检查

```bash
.venv313/bin/python scripts/trading_smoke.py
```

不提交交易所订单；只创建/撤销一笔本地 paper 条件单。


## 原生条件单风控

原生 trigger/trailing 创建前也经过 RiskEngine：

- 数量/杠杆/名义/保证金/紧急停止
- 拒绝写 risk_events
- 不把触发价当作 stop_loss 方向校验
- 通过后才调用 OKX order-algo

实测 OKX 原生 trigger 50000 创建后撤销成功。


本地条件单触发后如果 OMS 风控拒绝，条件单状态为 FAILED，并记录触发订单状态；
不会再误报 TRIGGERED。


## UI 回归注意

OMS 中所有依赖 state 的派生值必须放在对应 useState 之后。`orderFilter` 派生值曾放在其
useState 之前，生产构建后表现为 opening OMS 时 ReferenceError（TDZ）。


## 持仓名义/ROE

账户持仓接口新增：

- notional = abs(qty) * contract_size * mark/entry
- margin = notional / leverage
- roe = unrealized_pnl / margin

OKX demo 实测 0.01 张 BTC-USDT-SWAP：notional≈4.78 USDT，margin≈0.478 USDT，ROE 正常。


## 实盘就绪审计

`GET /api/trading/v1/live-readiness`：

- 明确返回 `ready: false`
- 列出 live adapter、显式授权 flag、紧急停止、对账、凭据等检查
- 当前阻塞：未构造 live adapter、未设置 `TRADING_LIVE_AUTHORIZED`
- 该接口只审计，不会开启实盘，也不会提交订单

当前本机输出：`ready:false`，reconciliation/credentials 检查通过。


## 执行一致性检查

`GET /api/trading/v1/consistency/{account_id}`：

- 本地未完成订单交易所订单号
- 交易所当前未完成订单
- 差集：local_not_on_exchange / exchange_not_local
- 只读比较，不修改订单；修复仍走 ReconciliationEngine

OKX/Binance 实测均为 consistent=true。


## 多仓组合强平估算（单品种冲击）

`/api/trading/v1/risk/portfolio/{account_id}` 对每个持仓返回：

- `liquidation_estimate`
- `liquidation_method=cross-portfolio-shock`

假设：

- 只有目标品种价格变动
- 其它持仓价格/维持保证金保持不变
- 不含手续费/资金费率

如果账户权益足以覆盖该冲击，返回 null（当前仓位无强平风险）。
这不是完整同时强平模型，方法字段明确标注。


OMS 盘口行支持点击，自动切换为限价单并填入该档价格，减少手动输入错误。


## 批量撤销条件单

```text
POST /api/trading/v1/conditional/cancel-all/{account_id}
```

- 撤销该账户所有 ARMED/TRIGGERING 条件单
- 原生条件单调用交易所撤单
- 本地条件单标记 CANCELED
- OMS 面板显示“撤销条件单”按钮

实测 paper：canceled=1，本地条件单状态 CANCELED。


## 快捷下单默认值

OMS 快捷下单：

- 全仓 `cross`
- 30x
- 限价
- 委托价 = 对手价1（买用卖一、卖用买一）
- 数量 = 可用保证金 × 杠杆 × 98% / (价格 × contractSize)，按整数张
  （预留 2% 手续费/维持保证金，避免交易所 Insufficient margin）
- 止损 = 本金（账户总权益）的 -10%，按 `亏损金额 / (数量 × 合约面值)` 换算成价格距离
- 多单止损价 = 入场价 - 距离；空单止损价 = 入场价 + 距离
- 提交前显示确认和风险预览

快捷按钮会强制使用上述默认值，不受用户临时修改影响；普通“提交到 OMS”使用当前表单值。
交易所拒单原因会写入本地订单 `reason` 并显示在 OMS。


## 交易工作区布局重构

- 左侧：自选列表 + 交易面板
- 右侧：K 线工作区
- 交易面板默认 OMS
- 左栏宽度可拖动（拖动方向已按左侧栏修正）
- OMS 高度默认 480，最小 560（左侧工作区），支持拖拽和全屏
- 默认工作区宽度 440、交易高度 480；布局仍写入 `finpulse_workspace_v1`
- 1920×1080、2560×1600、1440×900 浏览器验证：左侧与图表不重叠，OMS 正常

截图：

- `docs/trading-ui/after-left-layout-1920.png`
- `docs/trading-ui/after-left-layout-2560.png`

## 实时买一价（OKX public books5）

OMS 下单面板不把 2 秒 REST 盘口当作执行价格。它直接连接 OKX 公共
`wss://ws.okx.com:8443/ws/v5/public` 的 `books5` 频道：

- 买一价 = OKX books5 的 best bid；默认限价使用买一价
- 页面显示 `WS 实时` 或 `REST` 来源标记与数据时间
- WS 超过 3 秒无数据或断开时，前端拒绝使用滞后 REST 价格下单
- 点击开多/开空时使用当前 WS 快照；同一浏览器内下单面板与 K 线头部共用
  同一 `useLiveBook` 状态，避免两个不同步的价格
- 这是与 OKX 网页同一个公共行情源，但独立连接仍存在毫秒级网络/刷新延迟，
  不能承诺与网页在同一毫秒完全相同；界面明确显示时间和来源

后端仍然独立做行情新鲜度校验（ticker 时间戳/风控），并只用限价单提交用户
确认的价格。
