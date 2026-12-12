# 交易对账（TRADING_RECONCILIATION）

## 1. 原则

**交易所是唯一事实来源**；本地库是可审计副本，不用于证明仓位。

## 2. 数据模型（现有表）

| 表 | 用途 |
|---|---|
| `orders` | 订单（含 `client_order_id` UNIQUE、状态、成交数量） |
| `fills` | 成交明细（按 `exchange_trade_id` 去重） |
| `positions` | 持仓快照 |
| `balances` | 权益快照（对账与日亏损基线） |
| `risk_events` | 风控事件（放行/拒绝 + 规则名） |
| `reconcile_runs` | 对账批次记录 |

## 3. 对账流程

```
reconcile(account)
  ├─ fetch_open_orders(symbol)      交易所挂单
  ├─ fetch_my_trades(symbol)        成交（按 id 去重）
  ├─ fetch_positions()              持仓
  ├─ 比对本地 orders（按 client_order_id / exchange_order_id）
  ├─ 本地缺失 → 导入（外部下单）
  ├─ 交易所缺失且本地 UNKNOWN → 宽限后收敛 EXPIRED
  └─ 记录 quality=ok/partial + 差异明细
```

## 4. 已知差异场景（已处理）

| 场景 | 处理 |
|---|---|
| 用户在币安网页下单 | 对账导入为本地订单（`external` 标记） |
| 本地 UNKNOWN 但交易所查无此单 | 60s 宽限后 EXPIRED（防"幽灵单锁死账户"） |
| 部分成交 | 成交数量单调递增，重复事件幂等 |
| 成交与撤单竞态 | 以交易所最终状态为准 |

## 5. 本轮实测

- 11 笔模拟盘订单，成交价/数量/手续费与交易所返回一致
- 余额差 = 手续费之和（4998.22 → 4997.84，两次往返）
- 收尾持仓为 0，无残留挂单

## 6. 缺口

- **未有自动化对账差异报告产出物**（目前靠接口 + 日志）。实盘前应每日落一份
  `reconcile_report_YYYYMMDD.json`（差异项、发现时间、修复动作）。
- 资金费率流水未纳入对账（demo 持仓时间短，未产生）。
