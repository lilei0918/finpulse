# K 线故障注入报告（2026-12-03）

## 结论

状态：**FAULT_INJECTION_VERIFIED（本地 Mock + 真实生产调用链）**。

- 没有向真实 Binance IP 注入 418/429/451，避免封禁。
- 本轮新增 `tests/test_kline_production_mock.py`，不是简单 FakeClient：
  启动本地 `ThreadingHTTPServer`，通过真实 `httpx.AsyncClient` →
  `BinanceRequestGateway` → `FuturesKlines` → `KlineRepairQueue` → SQLite
  走完整生产链路。
- 故障注入过程中发现并修复一个真实缺陷：网关自动 `raise_for_status()`
  吞掉归档 404，导致 ZIP 404 后 REST 回填永远不会触发。

## 1. 生产调用链 Mock 故障注入

文件：`tests/test_kline_production_mock.py`

### 1.1 REST 429 → 空响应 → 部分数据 → 成功

脚本序列：`["429", "empty", "partial", "ok"]`

| 阶段 | 注入 | 期望 | 结果 |
|---|---|---|---|
| 1 | HTTP 429 + `Retry-After: 0.02` | 修复失败并退避，不标记 done | 通过 |
| 2 | HTTP 200 + `[]` | 复核仍缺，把剩余区间拆成新任务 | 通过 |
| 3 | HTTP 200 但只返回一半 | `missing_ranges()` 拆分后半段继续修复 | 通过 |
| 4 | HTTP 200 完整数据 | 复核 missing=0，任务 done | 通过 |

验证点：

- `queue.stats["failed"] >= 1`（429 首次失败）
- `queue.stats["partial"] >= 1`（部分成功拆分）
- 最终 `db.missing_in_range(...) == 0`
- Mock 实际收到至少 3 次 REST 请求

### 1.2 ZIP 404 → REST 回填

`MockBinance` 对所有 `.zip` 返回 404，`FuturesKlines.history()` 使用真实
网关读取归档，随后 `_fill_via_rest()` 通过网关请求 REST，数据写入 SQLite。

断言：

- `rows` 非空
- `archive_calls >= 1`
- `rest_calls >= 1`
- `db.load_bars()` 能读到回填数据

### 1.3 网关行为

`tests/test_binance_gateway.py`：

- scope 隔离（futures / spot / futures_data / archive）
- 相同并发 GET 去重
- 封禁期拒绝发请求
- 优先级队列：高优先级先执行
- 队列上限：满队列直接拒绝，不无限增长
- `raise_for_status=False` 时保留原始 404

`tests/test_binance_ratelimit.py`：

- 418/429 进入封禁
- 451 只记区域限制，不进入权重封禁
- 请求前权重预留，超预算等待/拒绝
- 响应头 `X-MBX-USED-WEIGHT(-1M)` 校正 used weight

## 2. 修复队列故障

`tests/test_kline_faults.py` 覆盖：

- 独立失败重试与指数退避
- 封禁期间暂停，解禁后自动继续
- running 任务快照不可变，pending 合并
- 进程重启恢复 pending/running
- 单根缺口入队
- 部分成功拆分剩余缺口直到 missing=0
- 队列容量满时拒绝，容量释放后可重新入队
- 修复完成后用 verifier 重新扫描实际区间

## 3. WS 故障

- 3 秒 / 30 秒 / 5 分钟 / 1 小时断线回补
- 跨收盘边界断线
- 重连后按 `last_closed_ts` 计算缺口
- 迟到/乱序消息：保留内存供完整性分析，但不广播、不落库
- 订阅上限：32 个活跃 feed，LRU 淘汰
- 空闲 120 秒后 maintain 自动退出并释放连接

## 4. 线上低频只读验证

- `/api/health`、`/api/kline-health` 正常
- BTCUSDT 15m 本地库 20,022 根，missing=0，quality=ok
- Spot BTCUSDT 15m 落库 5,000 根，二次命中 `binance-spot-local`
- 删除 1 根近期 Spot K 线后，自动生成 `spot/integrity` 修复任务并补回

## 5. 意外触发的真实 418（重要）

T7 真实自选 60 分钟回放中，约第 52 分钟触发了真实币安 418 封禁。原因不是
故障注入脚本直接请求封禁，而是生产网关的权重估算错误：

```text
K 线 1,001–1,500 根请求实际权重 = 10
网关原先按每个请求 weight = 1 预留
```

高压回放中历史请求被拆成多个 1500 根请求，权重被严重低估，最终触发 IP 级
封禁。事件、时间线和资源数据见 `docs/KLINE_T7_60MIN_RESULT.md`。

已修复：

- `kline_request_weight()` 按 1/2/5/10 分档；
- 所有 K 线 REST/归档回填/修复请求传入真实权重；
- 418/429 同步到所有 scope 并持久化，重启后不会立即再请求；
- 长封禁快速失败，不再阻塞启动；
- 归档 scope 120/min、futures 900/min、spot 1500/min。

事故后已停止后端，写入持久化封禁状态并重启；网关显示 `banned=true`、
`requests=0`，封禁期内没有继续请求币安。

## 6. 未执行

- 不主动触发真实 Binance 418/429/451（T7 意外触发一次，已记录）
- 不做真实长时间断网（拉网线/断路由）测试
- 不验证真实多 IP / 共享出口 IP 的权重竞争
- 不做真实磁盘写满测试（只实现了磁盘剩余空间告警）
