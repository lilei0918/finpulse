# 交易风控（TRADING_RISK_CONTROL）

## 1. 位置与时机

```
submit()
  ├─ _parse_intent()          参数解析（Decimal）
  ├─ _claim_intent()          并发占位（防双击）★在风控之前
  ├─ _risk_context()          取账户/持仓/挂单/价格 + 当日亏损
  ├─ risk.check()             规则判定
  ├─ _check_trading_rules()   交易规则（tick/step/minNotional）
  └─ OrderManager.submit()    真正发送
```
关键点：**占位在风控之前**。否则两笔并发会同时通过风控（实测过）。

## 2. 已实现的规则

| 规则 | 实现位置 | 实测 |
|---|---|---|
| 单笔最大名义 | `risk.py` | ✅ 触发过 |
| 最大杠杆 | `risk.py` | ✅ |
| 每日最大亏损 | `_risk_context.daily_loss` | ✅ 有数据通道 |
| reduce_only 方向/数量校验 | `risk.py` | ✅ 空仓平仓被拒 |
| 数量步进 / 最小名义 / 市价单上限 | `rules.py` | ✅ 0.001 被拒 |
| 重复下单（内容级 2s 窗口） | `_claim_intent` + `_check_duplicate` | ✅ 并发双击 1 成交 1 拒绝 |
| 存储降级禁止开仓 | `_require_trading` | ✅ 既有测试 |

## 3. 并发保护的真实边界

`_claim_intent` 是**进程内**锁。多进程/多实例部署时不生效（靠 DB UNIQUE 兜底）。
桌面单实例场景够用；若将来多开，需要把占位改为 DB 行锁（`INSERT ... ON CONFLICT`）。

## 4. 紧急控制

| 功能 | 状态 |
|---|---|
| 紧急停止（只允许平仓） | ✅ `emergencyStop` 已接入下单校验 |
| 全部撤单 | ✅ `/api/trading/v1/cancel-all/{account}` |
| 全部平仓 | ✅ 独立接口，不与撤单合并 |
| 自动全部平仓 | ❌ **禁止实现**（规范要求） |

## 5. 缺口（实盘阻断）

- **风控不感知"在途但未确认"的意图**：UNKNOWN 订单占用额度靠 `open_orders` 近似，
  `_claim_intent` 只有 2s，超过窗口的 UNKNOWN 单不计入敞口。
  实盘前应把 UNKNOWN 单纳入敞口计算。
- **白名单未启用**：`TRADING_SYMBOL_WHITELIST` 未配置时不做限制。
- **滑点/价格偏离未校验**：限价单偏离盘口过大时无提示。
