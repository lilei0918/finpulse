# Trading V1 API

默认关闭，需启动环境：

```bash
FINPULSE_TRADING_V1_ENABLED=1
```

可选本机 token：

```bash
FINPULSE_TRADING_API_TOKEN=...
```

请求头：

```text
X-Trading-Token: ...
```

## Endpoints

### `GET /api/trading/v1/status`

返回 adapter、风险限额、SQLite health、事件总线状态。

### `GET /api/trading/v1/account/{account_id}`

读取账户余额/权益/持仓。已注册账户默认：

```text
paper
okx-demo
binance-readonly
```

`paper` 使用本地行情和本地撮合，不发送到交易所。

### `GET /api/trading/v1/positions/{account_id}`

读取并写入持仓快照。

### `GET /api/trading/v1/orders/{account_id}`

读取本地订单（含状态历史来源）。

### 凭证连接测试

```text
POST /api/trading/v1/credentials/{account_id}/test
```

读取账户/权限并返回 warning，不返回任何密钥。

### 凭证管理

```text
GET    /api/trading/v1/credentials/status
POST   /api/trading/v1/credentials/{account_id}
DELETE /api/trading/v1/credentials/{account_id}
```

只返回 backend/available；不接受/不返回列表化密钥。写入后需重启交易服务重新加载
adapter。

### 批量撤销条件单

```text
POST /api/trading/v1/conditional/cancel-all/{account_id}
```

### 本地条件委托

```text
GET    /api/trading/v1/conditional?account_id=...
POST   /api/trading/v1/conditional
DELETE /api/trading/v1/conditional/{id}
```

本地执行，服务离线时不保证触发。

`native=true` 时使用 OKX 原生 trigger/move_order_stop；`kind=trigger|trailing`，
移动止损用 `trailing_percent`。

### 逐笔成交标签

```text
GET  /api/trading/v1/fill-notes
GET  /api/trading/v1/fill-notes/{exchange_fill_id}
POST /api/trading/v1/fill-notes/{exchange_fill_id}
```

成交级标签优先于订单级标签。

### 策略标签绩效

```text
GET /api/trading/v1/tags/performance?account_id=...
```

### 交易备注

```text
GET  /api/trading/v1/notes
GET  /api/trading/v1/notes/{local_id}
POST /api/trading/v1/notes/{local_id}
```

### `GET /api/trading/v1/stats/{account_id}`

订单/成交统计、名义、手续费、权益快照和持仓数。权益变化未做充提现金流调整。

### `GET /api/trading/v1/capabilities`

返回各账户、交易所支持的改单/批量撤单/订单类型等能力；只读账户的能力为 false。

### `POST /api/trading/v1/orders/{account_id}/{local_id}/modify`

限价单改价/改量，后端重新风控后调用交易所 `edit_order`。

### `POST /api/trading/v1/cancel-all/{account_id}`

批量撤单；交易所不支持时逐笔撤单。

### `POST /api/trading/v1/reconcile?account_id=...`

立即执行账户/持仓/委托对账；不传 account_id 对全部账户对账。服务启动后也会每
30 秒自动执行。

### `GET /api/trading/v1/export/{account_id}`

`kind=orders|fills`，`format=csv|json`，支持 `symbol/since/until`，返回附件。

### `GET /api/trading/v1/fills/{account_id}`

同步并返回账户成交记录（交易所成交 ID 去重）。

### `GET /api/trading/v1/chart?symbol=...`

返回本地 OMS 中该 symbol 的持仓和未成交订单，供 K 线绘制交易线。

### `POST /api/trading/v1/risk-preview`

只做风控预览，不下单。返回 `decision`、预估手续费、止损亏损、可用/已用/维持保证金、
保证金率和强平可用性说明。

### `POST /api/trading/v1/close`

按 `account_id + symbol` 市价 Reduce Only 平仓；`qty` 可指定部分数量，省略则全平。

### `POST /api/trading/v1/order`

请求示例：

```json
{
  "account_id": "okx-demo",
  "symbol": "BTC/USDT:USDT",
  "side": "buy",
  "type": "limit",
  "qty": "0.01",
  "price": "40000",
  "leverage": "10",
  "margin_mode": "cross",
  "reduce_only": false
}
```

- 数量单位由 CCXT 市场决定；合约是张/合约数。
- 请求必须经过 RiskEngine。
- 重复 `client_order_id` 幂等返回。
- 返回 `quality=unknown` 时绝对不能重试提交，应先 reconcile。

### `POST .../{local_id}/cancel`

撤单；网络结果未知时本地进入 UNKNOWN，等待对账。

### `POST .../{local_id}/reconcile`

查询交易所订单并推进本地状态。

## WebSocket

```text
ws://127.0.0.1:8765/ws/trading
```

- 本机限制；如设置 token：`?token=...`
- 首帧 `snapshot`
- 后续 `order.created`、`order.status`、`order.external` 等事件
- 20 秒无事件发送 `heartbeat`

## 响应

所有交易响应带 `quality`。错误：

- `400` 参数/风控拒绝
- `401` token 无效
- `403` 非本机
- `502` 交易所/网络错误
- `503` 交易服务未启用
