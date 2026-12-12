# 交易测试矩阵（TRADING_TEST_MATRIX）

> 严格区分四类，**不得混报**：
> L1 本地 Mock ｜ L2 协议事件回放 ｜ L3 Binance Demo 真实接口 ｜ L4 实盘特有（本轮一律 NOT_TESTED）

## 状态机与幂等

| 场景 | 层级 | 结果 | 证据 |
|---|---|---|---|
| 非法状态迁移被拒 | L1 | ✅ | `test_state_machine_rejects_illegal_edges` |
| 相同 clientOrderId 不二次发单 | L1 | ✅ | `test_oms_idempotent_submit_does_not_send_twice` |
| 提交超时 → UNKNOWN 且不重试 | L1 | ✅ | `test_oms_timeout_is_unknown_and_not_retried` |
| 重启后靠 client id 找回订单 | L1 | ✅ | `test_unknown_after_restart_recovers_by_client_id` |
| 部分成交只增不减 | L1 | ✅ | `test_partial_fills_persist_and_never_decrease` |
| 撤单需交易所确认 | L1 | ✅ | `test_cancel_requires_exchange_confirmation` |
| **并发双击只成交一笔** | L3 | ✅ | `trading_demo_acceptance.py` T002 |
| 重复提交（2s 内相同内容） | L1+L3 | ✅ | `_claim_intent` + T002 |
| 幽灵单收敛为 EXPIRED | L1 | ✅ | `tests/trading/test_phantom_unknown.py` |

## 交易规则

| 场景 | 层级 | 结果 |
|---|---|---|
| 步进不符（0.00015） | L3 | ✅ 本地拒绝 |
| 名义不足（0.001 → 47.8U） | L3 | ✅ 本地拒绝 |
| 市价单超上限（121 张） | L1 | ✅ |
| 价格非 tick 整数倍 | L1 | ✅ |
| 交易所未给限制时不误拦 | L1 | ✅ |

## 账户与环境

| 场景 | 层级 | 结果 |
|---|---|---|
| 实盘构造被拒 | L1 | ✅ |
| `binance-demo` 只接受 demo mode | L1 | ✅ |
| 凭据前缀隔离 | L1 | ✅ |
| 密钥环锁定 → 恢复 READY | L1 | ✅ |
| Demo 私有 WS 收 ORDER_TRADE_UPDATE | L3 | ✅ `orders: 2`（NEW+FILLED） |

## 交易生命周期（L3 实测）

| 场景 | 结果 |
|---|---|
| 市价开多 / 平多 | ✅ |
| 市价开空 / 平空 | ✅ |
| 限价挂单 / 撤单 | ✅ |
| 空仓再平仓不反向开仓 | ✅ |
| 用交易所代码平仓（别名） | ✅ |
| 限价改单 | ❌ NOT_TESTED |
| 部分成交后撤单 | ❌ NOT_TESTED |
| 止盈止损触发→成交 | ❌ NOT_TESTED |

## 故障注入

| 场景 | 层级 | 结果 |
|---|---|---|
| HTTP 408/503 语义 | L1 | ✅（`SubmitUnknown` 路径） |
| 网络错误后不盲目重试 | L1 | ✅ |
| WS 断线重连 | L3 | ✅ 实测 0 次重连（修正地址后） |
| 进程被杀后恢复 | L1 | ⚠️ 部分（重启读到既有持仓与订单） |
| SQLite 写失败 | L1 | ❌ NOT_TESTED |
| 服务器时间偏差 | L1 | ❌ NOT_TESTED |

## 说明

- L1 覆盖不等于 L3 通过。本表刻意分列。
- 未通过/未测项均标注，**不参与**"验收通过"计数。
