# 币安 API 兼容性矩阵（TRADING_API_COMPATIBILITY）

> 依据：Binance 官方文档（2026-12 版）+ 本项目实测。
> 实测环境：**Demo Mode**（`demo-fapi.binance.com`）。
> 图例：✅ 已支持并实测 ｜ ⚠️ 部分支持 ｜ ❌ 未支持 ｜ 🚫 模拟环境不支持 ｜ 🕐 已废弃

## 1. 环境地址

| 能力 | Demo Mode（本项目使用） | 老 Testnet | 实盘 |
|---|---|---|---|
| U 本位 REST | `https://demo-fapi.binance.com/fapi` | `testnet.binancefuture.com/fapi` | `fapi.binance.com/fapi` |
| 现货 REST | `https://demo-api.binance.com/api` | `testnet.binance.vision/api` | `api.binance.com/api` |
| 行情 WS | `wss://demo-fstream.binance.com`（官方文档） | — | `fstream.binance.com` |
| 现货 WS | `wss://demo-stream.binance.com/ws` | — | `stream.binance.com/ws` |

**实测**：`demo-fapi` `/fapi/v1/ping` 与 `/fapi/v1/time` 均 200；
盘口价格与实盘同源（BTCUSDT 47701.9 vs 实盘同一时刻）。
`ccxt.enable_demo_trading(True)` 在 4.5.50 已正确指向 Demo 域名（**不是** testnet）。

**密钥**：Demo 密钥在 `demo.binance.com` 单独创建，与实盘不通用。
本项目凭据前缀：`BINANCE_DEMO_API_KEY` / `BINANCE_API_KEY`（严禁混用）。

## 2. 接口覆盖

| 功能 | 接口 | 状态 | 备注 / 实测 |
|---|---|---|---|
| 服务器时间 | `GET /fapi/v1/time` | ✅ | 用于时钟偏差检查 |
| 交易规则 | `GET /fapi/v1/exchangeInfo` | ✅ | 已接入 `rules.py`（tickSize/stepSize/MIN_NOTIONAL/MARKET_LOT_SIZE） |
| 账户余额 | `GET /fapi/v2/balance` | ✅ | 5000 USDT 读到 4999.9（含手续费） |
| 账户总览 | `GET /fapi/v2/account` | ✅ | `canTrade` 用于权限判定；`/fapi/v1/account` 在 demo 已不可用，必须用 v2 |
| 持仓 | `GET /fapi/v2/positionRisk` | ✅ | v1 路径报 `-5000`，必须 v2 |
| 挂单 | `GET /fapi/v1/openOrders` | ⚠️ | **必须带 symbol**，不带会报错（ccxt 直接抛） |
| 下单 | `POST /fapi/v1/order` | ✅ | 市价/限价均实测成交 |
| 撤单 | `DELETE /fapi/v1/order` | ✅ | 实测 CANCELED |
| 改单 | `PUT /fapi/v1/order` | ⚠️ | 代码有路径，本轮未实测 |
| 历史订单 | `GET /fapi/v1/allOrders` | ✅ | 对账使用 |
| 成交明细 | `GET /fapi/v1/userTrades` | ✅ | 对账使用 |
| 杠杆 | `POST /fapi/v1/leverage` | ⚠️ | 代码有路径，本轮未实测 |
| 保证金模式 | `POST /fapi/v1/marginType` | ⚠️ | 未实测（账户为全仓单向） |
| 条件单（Algo） | `POST /fapi/v1/algoOrder` 系列 | ⚠️ | 现有实现走条件单，demo 未完整验证 |
| 私有 WS | `wss://demo-fstream.binance.com/ws/<listenKey>` | ✅ | 已接入（ccxt.pro）；实测收到 ORDER_TRADE_UPDATE（一笔单 2 个事件） |
| listenKey 续期 | `PUT /fapi/v1/listenKey` | ✅ | ccxt.pro 自动续期；断线后重连（实测 0 次异常重连） |
| API 权限查询 | `GET /sapi/v1/account/apiRestrictions` | 🚫 | **Demo 无 sapi**，ccxt 抛 NotSupported；已改用 `fapi/v2/account.canTrade` |

## 3. 关键差异与坑（实测）

1. **`/fapi/v1/account` 与 `/fapi/v1/positionRisk` 在 demo 返回 `-5000 Path invalid`**，
   必须用 v2 版本。ccxt 高层方法默认已用 v2，手写路径时容易踩。
2. **盘口 limit 只接受 5/10/20/50/100/500/1000**，传 3 报 `-4021`。
3. **市价单单笔上限**受 `MARKET_LOT_SIZE.maxQty`（BTCUSDT=120）限制，与 `LOT_SIZE.maxQty`(1000) 不同。
4. **最小名义 50 USDT**（`MIN_NOTIONAL`），且市价单按**标记价**计算。
5. `quantityPrecision=4` 是**小数位**，`stepSize=0.0001` 是**步进**，不可互相替代。
6. **`enable_demo_trading(True)` 只把现货 WS 换到 demo 域名**，
   合约 WS 仍指 `wss://fstream.binancefuture.com/ws`（老 testnet）。
   demo 密钥在 testnet 上认证必然失败，私有流会无限重连。
   必须显式覆盖为 `wss://demo-fstream.binance.com/ws`（已在 `streams.py` 修复）。

## 4. 签名与时序

- 签名：HMAC-SHA256，`query string + timestamp + recvWindow`（ccxt 已处理）。
- `timestamp` 偏差超过 1000ms 会被拒（`-1021`）。当前未实现主动校时，
  **建议**在实盘前置检查 `/fapi/v1/time` 与本机差。
- Demo 环境同样校验签名与时间窗。

## 5. 本轮未覆盖

- IP 白名单、代理出口 IP 变化（demo 未启用白名单）
- 429/418 权重封禁的真实触发（不主动制造封禁）
- 条件单全生命周期（触发→成交追踪）
