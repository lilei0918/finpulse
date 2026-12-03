# K 线故障注入报告（2026-12-03）

## 已执行（Mock / 故障注入）

`tests/test_kline_faults.py` 通过本地 `FaultClient`、假 ZIP、假 REST 和可控 WS 状态覆盖：

- 3 秒 / 30 秒 / 5 分钟 / 1 小时断线
- WS 跨 K 线收盘边界断线
- ZIP 404
- REST 429
- REST 418
- ZIP 404 + REST 418 + WS 断线组合
- 限频解除后的自动执行（测试用可控时间/状态）
- 进程重启恢复（同一 SQLite 文件重新打开）
- 重复、乱序、迟到数据
- 多标的并发
- 前端缓存与数据库一致性
- 修复后指标重新计算

另有 `tests/test_binance_gateway.py` 覆盖网关切分 scope、并发去重、封禁守卫；`tests/test_kline_db.py` 覆盖 running 任务不可变、容量背压、done 任务重新入队。

## 已执行（低风险线上只读）

- 启动真实后端，低频请求 `/api/health`、`/api/kline-health`、单标的 K 线
- 连接 `/ws` 并观察到真实 Binance K 线 `type=kline` 广播（1m/15m）
- 发送 25 秒页面运行样本，统计 `recv_ts → applyKline`：p95 24ms

## 未执行 / 不可宣称

- 没有向真实 Binance IP 注入 418/429/451，避免封禁
- 没有通过真实生产调用链完成 3s/30s/5min/1h 断网；这些仍是 Mock
- 没有完成 Spot/Futures 迁移故障注入
- 没有完成 60 分钟长稳
- 没有证明所有多标的并发与真实自选规模下的恢复时间

因此状态为：**FAULT_INJECTION_VERIFIED（Mock）**，不是 **LIVE_VERIFIED**。
