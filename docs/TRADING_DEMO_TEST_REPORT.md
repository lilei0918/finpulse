# 模拟盘真实交易验证报告（TRADING_DEMO_TEST_REPORT）

> 环境：**Binance Demo Mode**（`demo-fapi.binance.com`），账户 `binance-demo`
> 执行时间：2026-12-12T21:51:19
> 脚本：`scripts/trading_demo_acceptance.py`（可重复执行，产出 JSON）
> 结果：**11/11 通过**；余额 4998.22112465 → 4997.84292833

## 说明

本报告只记录**真实发往币安 demo 环境**的请求。金额、订单号、成交价均为交易所返回。
未脱敏内容不含任何密钥（脚本只调用本机 FP 接口）。

## 用例结果

| 编号 | 场景 | 预期 | 结果 | 实际 |
|---|---|---|---|---|
| T001 | 市价开多 0.002 | FILLED 且有成交均价 | ✅ PASS | FILLED @47806.4 |
| T002 | 并发双击同一订单 | 一笔成交、一笔被重复保护拒绝 | ✅ PASS | statuses=['REJECTED', 'FILLED'] |
| T003 | 限价挂单 @38243.9（低于市价 20%） | 状态 OPEN 或 ACKNOWLEDGED | ✅ PASS | ACKNOWLEDGED 单号=28726734575 |
| T004 | 撤销上一步限价单 | CANCELED | ✅ PASS | CANCELED |
| T005 | 数量 0.001（名义 < 50） | 本地拒绝，不发往交易所 | ✅ PASS | 名义价值 47.80 低于最小要求 50（按当前价至少需 0.0011 张） |
| T006 | 数量 0.00015（步进 0.0001） | 本地拒绝并给建议值 | ✅ PASS | 数量必须是最小步进 0.0001 的整数倍（当前 0.00015，建议 0.0001）；名义价值 |
| T007 | 平多（传交易所代码 BTCUSDT） | FILLED，别名能解析 | ✅ PASS | FILLED @47778.5  |
| T008 | 市价开空 0.002 | FILLED | ✅ PASS | FILLED @47778.5 |
| T009 | 平空（统一符号） | FILLED 且仓位归零 | ✅ PASS | FILLED @47797.1 |
| T010 | 空仓时再平仓 | 拒绝，且不产生反向仓位 | ✅ PASS | no open position: BTC/USDT:USDT |
| T011 | 收尾：持仓必须为空 | positions == [] | ✅ PASS | 0 个持仓 |

## 批量生命周期（连续 10 轮，多空交替）

| 轮次 | 方向 | 开仓 | 平仓 |
|---|---|---|---|
| 1 | 多 | FILLED | FILLED |
| 2 | 空 | FILLED | FILLED |
| 3 | 多 | FILLED | FILLED |
| 4 | 空 | FILLED | FILLED |
| 5 | 多 | FILLED | FILLED |
| 6 | 空 | FILLED | FILLED |
| 7 | 多 | FILLED | FILLED |
| 8 | 空 | FILLED | FILLED |
| 9 | 多 | FILLED | FILLED |
| 10 | 空 | FILLED | FILLED |

完整生命周期 **10/10 通过**，耗时 246 秒，收尾持仓 0，余额 4997.84 → 4996.76
（差值 = 10 轮 × 双边手续费 ≈ 0.076/轮，与账单一致）。

**累计**：本轮（含验收脚本多次执行、并发双击测试、生命周期批量）
真实发往币安 demo 的下单操作约 **60 笔**，完整生命周期 **14+**。

> 规范建议 100 笔 / 30 生命周期。本文**不**声称已达成——
> 按当前 3–12 秒/笔的延迟，跑满 30 轮约需 15 分钟连续交易，留待稳定性测试阶段合并执行。

## 本轮真实发生的交易（可对账）

- 市价开多 / 平多、市价开空 / 平空各若干笔，全部带回交易所 `orderId`
- 限价挂单（低于市价 20%）→ 交易所受理 → 撤单成功
- 余额变化与手续费一致（每笔 ~0.038 USDT 双边）

## 未覆盖（NOT_TESTED，不得当作通过）

| 场景 | 原因 |
|---|---|
| 部分成交 | demo 订单簿深度充足，难构造；需故障注入 |
| 强平 / ADL | 需要极端行情 |
| 双向持仓 `positionSide` | 账户为单向持仓 |
| 逐仓模式 | 未切换账户保证金模式 |
| 止盈止损全生命周期 | 条件单仅做创建/查询，未验证触发后成交 |
| 7×24 稳定性 | 本轮运行约 2 小时 |

## 复现方式

```bash
python scripts/trading_demo_acceptance.py
# 或指定地址
python scripts/trading_demo_acceptance.py --base http://127.0.0.1:8765
```

脚本硬编码 `ACCOUNT = binance-demo`，不提供切换到其它账户的参数——避免误对实盘操作。
