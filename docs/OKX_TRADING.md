# OKX 模拟盘交易接入

参考：[OKX V5 API 中文文档](https://www.okx.com/docs-v5/zh/)

## 当前范围（第一版）

- 环境：**模拟盘**（`x-simulated-trading: 1`）
- 品种：USDT 现货 + USDT 永续
- 默认永续：`BTC-USDT-SWAP`
- 保证金模式：永续 `cross`（全仓）；现货 `cash`
- 默认杠杆：**30x 全仓**
- 价格：**对手价1**（买入取卖一 askPx，卖出取买一 bidPx）
- 数量：**100% 最大可开**
- 止损：**ROE -10%**（按 30x 换算为价格触发，附在限价单上）
- 止盈：**不设置**
- 订单类型：**仅限价单**
- 单笔名义金额上限：`OKX_MAX_ORDER_USDT`，默认 `100`；设为 `0` 表示不限制（需谨慎）
- 不提供：提币、划转、修改持仓模式、实盘下单

实盘下单在代码层被拒绝，直到另行显式启用。

## API Key

在 OKX 创建模拟盘 API Key：

- 权限：**Read + Trade**
- 关闭：**Withdraw**
- 建议绑定 IP
- 模拟盘 Key 与实盘 Key 分开

不要把 Key/Secret/Passphrase 发到聊天或提交到 Git。

## 本地配置

在项目根目录 `.env`（不要提交）填写：

```dotenv
OKX_TRADING_ENABLED=1
OKX_TRADING_ENV=demo
OKX_API_KEY=...
OKX_API_SECRET=...
OKX_API_PASSPHRASE=...
OKX_MAX_ORDER_USDT=100
OKX_DEFAULT_SPOT=BTC-USDT
OKX_DEFAULT_SWAP=BTC-USDT-SWAP
```

`OKX_API_PASSPHRASE` 是创建 API Key 时设置的 Passphrase，不是登录密码。

## 签名

私有 REST 请求头：

```text
OK-ACCESS-KEY
OK-ACCESS-SIGN
OK-ACCESS-TIMESTAMP
OK-ACCESS-PASSPHRASE
```

签名原文：

```text
timestamp + method + requestPath + body
```

使用 HMAC-SHA256 后用 Base64 编码。模拟盘额外发送：

```text
x-simulated-trading: 1
```

实现见 `app/okx_trading.py`。

## 后端端点

```text
GET  /api/okx/status
GET  /api/okx/instruments?inst_type=SWAP
GET  /api/okx/account
GET  /api/okx/orders
GET  /api/okx/quick-plan
POST /api/okx/order
POST /api/okx/quick-order
POST /api/okx/cancel
```

- 私钥只存在于后端进程环境变量；任何 API 响应都不返回 Key/Secret/Passphrase。
- 下单前由后端再次校验最小下单量、lot/tick 步长和 `OKX_MAX_ORDER_USDT`。
- 永续 `sz` 的单位是**张**，名义金额 = `sz × ctVal × px`；现货名义金额 = `sz × px`。
- `/api/okx/quick-plan` 只读生成 30x 全仓、对手价、100%、ROE -10% 止损计划。
- `/api/okx/quick-order` 必须带 `confirm=true`；执行前才设置杠杆为 30x。

## UI

顶栏“交易”按钮打开交易面板后，在面板顶部切换：

```text
币安 / OKX
```

OKX 面板支持：

- 账户余额/权益
- 当前持仓
- 未成交限价单
- 现货/永续限价下单
- 撤单
- 每笔订单二次确认
- 预估名义金额与 100 USDT 上限提示

## 代码位置

- 客户端：`app/okx_trading.py`
- 后端路由：`app/main.py` 的 `/api/okx/*`
- UI：`web/src/components/OkxTradingDock.tsx`
- 入口：`web/src/components/TradingDock.tsx`

## 安全边界

- 实盘（`OKX_TRADING_ENV=live`）调用下单会被拒绝，返回 403。
- 不实现提币/划转/杠杆调整。
- 不记录密钥日志。
- 所有订单需要前端人工确认；后端只做参数与金额校验。

## 当前账户状态（2026-12-08）

模拟盘 API 已验证可读取：

```text
account: 5000 USDT 可用
positions: 0
orders: 0
perms: read_only+trade
```

账户已切换为合约模式：`acctLv=2`，`posMode=net_mode`。

`OKX_MAX_ORDER_USDT=0` 已设置，因此 100% 不再受名义金额上限拦截。

## 模拟盘实测（2026-12-08）

第一笔快捷计划已提交到 OKX 模拟盘并成交：

```text
产品：BTC-USDT-SWAP
方向：买入/做多
保证金模式：cross
杠杆：30x
价格模式：对手价1（askPx）
数量：100% 最大可开 = 311.29 张
名义金额：约 147,524 USDT
成交均价：约 47,391.3
止损触发：47,233.3（ROE -10%）
止盈：未设置
```

保护委托已在 OKX 查询到：

```text
ordType: conditional
side: sell
slTriggerPx: 47233.3
slOrdPx: -1（触发后市价平仓）
state: live
```

账户查询显示该持仓杠杆 `30`、`mgnMode=cross`。这是**模拟盘**，不涉及真实资金。

## 启动默认

- 资讯面板默认隐藏
- 交易面板默认打开
- 交易面板默认 OKX 模式（可切回币安）

## 验证状态

- 客户端签名、模拟盘 header、100 USDT 上限、ctVal 名义金额、实盘拒绝等单元测试通过。
- API Key 已配置在本地 `.env`，`.env` 已被 `.gitignore` 忽略。
- 已实际发出并通过 OKX 模拟盘完成一笔 100% 快捷限价单，止损保护 live。
- 验证顺序已完成：账户余额 → 快速计划 → 下单 → 持仓 → 止损保护查询。


## K 线图快速下单

图表头部对 Binance 加密标的显示：

```text
买 / 卖
```

点击后：

1. 打开交易面板并切换到 OKX；
2. 把图表标的映射为永续产品（如 `BTCUSDT` → `BTC-USDT-SWAP`）；
3. 做多/做空方向同步到面板；
4. 自动生成固定默认计划：全仓 30x、对手价1、100%、ROE -10% 止损、无止盈；
5. 仍需人工二次确认后才提交。

实盘测试中已从图表快捷入口打开 OKX 面板，无 console 错误。

## 与 CCXT 的关系

当前实现分两层：

```text
行情数据：CCXT REST + Cryptofeed
OKX 执行：原生 OKX V5 REST 客户端
```

CCXT 4.5.50 已确认支持 OKX 交易：

```python
exchange = ccxt.okx({...})
exchange.set_sandbox_mode(True)   # 自动加 x-simulated-trading: 1
await exchange.fetch_balance()
await exchange.fetch_positions()
await exchange.set_leverage(30, "BTC/USDT:USDT", {"marginMode": "cross"})
await exchange.create_order(
    "BTC/USDT:USDT", "limit", "buy", amount, price,
    {"marginMode": "cross", "stopLoss": {"triggerPrice": ...}},
)
```

统一执行层的建议：

- 增加 `ExecutionAdapter` 接口：
  `account / positions / open_orders / plan / place / cancel / close`
- 当前 OKX 原生客户端实现一个 adapter；
- 再增加 CCXT adapter，用 `ccxt.okx` 做统一下单/撤单/账户查询；
- 用同一组合约测试对比成交、手续费、止损保护、错误码；
- 通过后再把 UI 从原生客户端切到 CCXT adapter，行情图表层不变。

不要直接替换当前可用的原生下单链路；CCXT 的 amount 单位是基础币，永续需要
按 `contractSize` 转换，附加快捷止损参数也要逐项验证。

## 当前模拟盘持仓

```text
BTC-USDT-SWAP 多单 311.29 张
30x cross
止损保护 live @ 47,233.3
```


## 订单方向说明

面板“订单/保护单”里的 `卖` **不是持仓方向**，而是保护单的执行方向：

- 持仓是 **多** -> 止损保护一定是 **卖**（平多）
- 持仓是 **空** -> 止损保护一定是 **买**（平空）

持仓表会显示真实方向“多/空”；保护单表显示“平多止损/平空止损”，避免混淆。

## 平仓与撤销保护

新增：

```text
POST /api/okx/close        # 市价全平指定 instId
POST /api/okx/cancel-algo  # 撤销指定止损保护
```

UI：

- 持仓行“平仓”
- 顶部“全部平仓”
- 保护单行“撤销”
- 平仓后自动刷新持仓和保护单

实测：已通过 `/api/okx/close` 平掉 BTC-USDT-SWAP 311.29 张模拟多单，
持仓归零，保护单同步消失，余额恢复。

## 快捷键

交易面板打开且焦点不在输入框时：

```text
B  做多 / 买入
S  做空 / 卖出
C  市价平掉第一笔持仓（二次确认）
Esc  关闭面板
```

面板底部已显示快捷键提示。

## 仍待补充的网页级功能

- 编辑已有止损/止盈
- 部分平仓 / 分批下单
- 市价单、Post Only、IOC/FOK
- 杠杆和保证金模式切换 UI
- 订单簿/成交明细
- 与 Binance 交易面板统一的快捷键层


## 交易面板产品过滤与快捷键

### 产品列表

OKX 下拉只展示：

- `-USDT-SWAP` 永续
- 且基础币存在于 FinPulse Binance 加密自选/合约列表中

已过滤掉：

- `-USD-SWAP` 币本位
- 代币化股票/盘前永续（例如 AAPL-USDT-SWAP、ANTHROPIC-USDT-SWAP）
- 现货产品（快捷计划只支持永续）

这样可避免选择到当前账户/模式不支持的 Instrument ID，出现：

```text
Instrument ID, Instrument ID code, or Spread ID doesn't exist
```

### 快捷键（OKX 与币安面板一致）

```text
B      买入 / 做多
S      卖出 / 做空
C      市价平掉第一笔持仓
Esc    关闭交易面板
```

输入框聚焦时快捷键不会触发。

### 平仓

- OKX：持仓行“平仓”、顶部“全部平仓”
- 撤销止损保护：保护单行“撤销”
- 平仓后自动刷新持仓与保护单


## 实时价线与历史订单

### 图表价格线

K 线图有两种水平线，含义不同：

- **提醒线**：带“提醒 ≥/≤”标签，是用户设置的静态价格提醒，不应该随价格移动。
- **现价线**：带“现价”标签，现在由实时 `tick.price` 驱动，每个行情 tick 更新，
  同时末根 K 线的 close/high/low 也会跟随实时价临时更新，不修改历史数据或指标状态。

如果看到的红色虚线带“提醒”文字，那是价格提醒，不是现价线。

### 历史订单

`GET /api/okx/orders` 现在返回：

```text
orders       当前未成交委托
algo_orders  当前止损保护
history      近 7 天历史订单
```

UI 订单页增加“历史订单（近 7 天）”，显示时间、产品、买卖方向、限价、
数量、成交量/成交均价、状态。已实际查询到 4 笔模拟盘历史订单。
