# 交易模块：下一步计划与接手状态

> 最后更新：2026-12-12 22:32
> 状态：**READY_FOR_LIVE_REVIEW**（实盘代码路径硬锁，未开启真实资金）
> 本文是"重启电脑后从这里继续"的交接单，按顺序执行即可。

## 0. 当前基线（重启后先核对）

```bash
systemctl --user status finpulse-backend.service --no-pager | head -5
curl -s localhost:8765/api/trading/v1/status | jq '.accounts[] | {account_id,status,connection_status}'
# 期望：binance-demo READY / connected；当前持仓应为 []
curl -s localhost:8765/api/trading/v1/account/binance-demo | jq '.total_equity, .positions'
```

- 账户：`binance-demo`（Binance Demo Mode），余额约 4996.7 USDT
- 私有 WS：已打通（`orders_connected=true`，零重连）
- 数据库：`~/.local/share/finpulse/trading.db`
- 累计真实下单约 60 笔，完整生命周期 14+

## 1. 用私有 WS 替代轮询确认（最高优先）

**目标**：下单确认延迟 10s → < 1s。

**现状**：
- 私有流已能收 `ORDER_TRADE_UPDATE`（一笔单 NEW + FILLED 两个事件）
- 但 `submit()` 仍走同步路径：`_risk_context()`（3–5s）+ `create_order` + 轮询确认（4s）

**做法**：
1. `_on_private_order` 里已有事件入口，增加"按 `client_order_id` 归集等待者"的
   `dict[str, asyncio.Future]`；
2. `submit()` 在调用 `create_order` 前注册 future，拿到 ACK 后
   `await asyncio.wait_for(future, timeout=3)`，WS 事件先到就直接返回；
3. 超时则退回现有 REST 对账（保持现在这条兜底路径不动）；
4. 冷启动/WS 未就绪时（`orders_connected=false`）自动禁用该加速，只用 REST。

**风险点**：WS 事件可能先于 REST 响应到达（规范 §7 已列出）。
用 `client_order_id` 关联可避免错配；事件先到时不要覆盖 REST 返回的 `exchange_order_id`。

**验收**：连续 10 笔市价单，P95 确认延迟 < 1s；断网模拟下自动退回 REST 且不重复下单。

## 2. 止盈止损全链路（实盘阻断项）

**现状**：条件单能创建/查询/撤销，但**未验证"触发 → 成交 → 关联仓位正确"**。

**做法**：
1. demo 上开 0.002 多仓，挂止损在距市价 0.5% 处（用 `MARK_PRICE` 触发）；
2. 手动用市价单把价格压到触发区（或反向开仓制造穿越）；
3. 验证：触发后生成真实订单、成交、仓位归零、保护单自动清理；
4. 验证 FP 关闭后止损仍有效（提交后 kill 服务，观察交易所侧状态）。

**验收**：触发→成交→清仓全链路可复现；FP 离线时交易所侧保护单仍在；
止盈止损同时触发不产生反向仓位。

## 3. 对账日报脚本

**现状**：对账逻辑有，但**无可交付的报告产出物**（规范 §19 要求）。

**做法**：
1. `scripts/trading_reconcile_report.py --date YYYY-MM-DD`
2. 输出 `data/reports/reconcile_YYYYMMDD.json`：本地订单/成交 vs 交易所、
   差异项（金额、单号、发现时间、处理动作）、quality
3. 挂 systemd timer 每日一次

**验收**：存在无法解释的差异时脚本退出码非 0，并列出具体单号。

## 4. 其余待办（按收益排序）

| 事项 | 说明 |
|---|---|
| 下单延迟（TR-18/22） | 直接调接口 100–250ms，服务内 1–2s，判断为 ccxt 客户端限速累积；可考虑为交易路径独立 client 或改用 WS 确认后彻底绕开 |
| 前端最小名义预校验 | 后端已拦，但前端可以更早提示（调 `/api/trading/v1/rules/{account}/{symbol}`） |
| 冷启动 WS 状态提示 | `orders_connected=false` 期间 UI 应显示"连接中"，不要显示"实时" |
| 100 笔 / 30 生命周期 | 并到稳定性测试执行，不要为凑数量连续刷单 |
| Windows 11 | 未验证（打包 + 下单冒烟） |
| 72h 稳定性 | 未开始；建议先用 systemd 常驻 + 每小时采样延迟写 CSV |
| 部分成交后撤单 | demo 难构造，用事件回放（L2）覆盖 |

## 5. 不要做的事

- 不要把 `allow_live` 改成 True；实盘必须走独立账户 `binance-live` + 用户明确授权
- 不要为了通过测试放宽断言或删测试
- 不要在 demo 上连续刷单凑数量（会污染账户且无验证价值）
- 不要用 testnet 冒充 demo（行情不同源，见 `streams.py` 注释）

## 6. 已知坑（省得重踩）

1. `enable_demo_trading(True)` **只换现货 WS**，合约 WS 要手动指 `demo-fstream`。
2. `/fapi/v1/account`、`/fapi/v1/positionRisk` 在 demo 返回 `-5000 Path invalid`，必须用 v2。
3. `fetch_open_orders()` 必须带 symbol，不带直接报错。
4. 盘口 limit 只接受 5/10/20/50/100/500/1000，传 3 报 `-4021`。
5. 最小名义 50 USDT；市价单另有 `MARKET_LOT_SIZE.maxQty`（BTCUSDT=120）。
6. `quantityPrecision` 是小数位，`stepSize` 是步进，别混。
7. 项目读 `FINPULSE_` 前缀的环境变量，不是裸 `TRADING_*`。
