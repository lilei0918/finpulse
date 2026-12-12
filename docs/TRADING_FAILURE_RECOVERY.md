# 故障恢复（TRADING_FAILURE_RECOVERY）

## 1. 进程崩溃后的恢复顺序

```
启动
 ├─ reset_stale_running()      把 SUBMITTING 的残留标记为 UNKNOWN（不当作失败）
 ├─ 账户恢复：凭据 → 适配器 → 权限 → 对账 → READY
 ├─ UNKNOWN 订单按 client_order_id 向交易所反查
 └─ 查无此单且超过宽限 → EXPIRED
```

**关键原则**：不确定就 UNKNOWN，**绝不重发**。

## 2. 网络与状态未知

| 情况 | 处理 |
|---|---|
| 请求超时 / 连接中断 | `SubmitUnknown` → UNKNOWN，等待对账 |
| HTTP 5xx | 同上 |
| 明确业务拒绝（如 `-2010`） | REJECTED，可安全重下 |
| WS 断线 | 私有流自动重连；REST 对账兜底 |
| 账户数据过期 | 状态降 DEGRADED，禁止开仓、允许平仓 |

## 3. 本轮验证

| 项 | 结果 |
|---|---|
| 重启后读取既有持仓与订单 | ✅ 实测 |
| 重启后 REPAIR/对账状态 | ✅ `sync_status=ready` |
| WS 断线重连 | ✅ 修正地址后 0 次异常重连 |
| 下单中断电（进程被杀） | ❌ NOT_TESTED |
| SQLite 写失败/被锁 | ❌ NOT_TESTED |

## 4. 已知风险

- **UNKNOWN 单在 2s 占位窗口外不参与风控敞口**。极端情况下（大量 UNKNOWN）
  可能超额下单。实盘前需把 UNKNOWN 计入敞口。
- 恢复过程依赖账户 `READY`；若交易所长期不可达，账户停在 `DEGRADED`，
  只能平仓，无法开新仓——这是**有意的安全默认**。
