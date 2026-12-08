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

但 OKX API 返回：

```text
acctLv = 1
posMode = net_mode
max-size: You can't complete this request under your current account mode
```

因此当前模拟盘账户仍是**简单模式**，不能开永续合约。需要先在 OKX 模拟盘
网页/App 切换到合约/多币种保证金模式（`acctLv >= 2`），再验证下单。

另外，`100%` 数量 + 30x 全仓会按账户最大可开计算。若保持
`OKX_MAX_ORDER_USDT=100`，计划会被名义金额上限拦截；要真正 100% 必须将
`OKX_MAX_ORDER_USDT=0` 或设成实际可接受的上限。

## 启动默认

- 资讯面板默认隐藏
- 交易面板默认打开
- 交易面板默认 OKX 模式（可切回币安）

## 验证状态

- 客户端签名、模拟盘 header、100 USDT 上限、ctVal 名义金额、实盘拒绝等单元测试通过。
- 当前尚未填入真实模拟盘 API Key，因此**尚未对 OKX 模拟服务器发出真实下单请求**。
- 填入 Key 后第一步应验证：
  1. `/api/okx/account` 返回模拟盘余额；
  2. `/api/okx/orders` 返回空列表；
  3. 小额限价单（例如 0.01 张 BTC-USDT-SWAP），确认后立即撤单。
