# 第三方依赖许可证登记

> 结论来自各仓库 `LICENSE` 原文，不是 README 或包元数据（PyPI 的 `License` 字段常有缺失，
> 例如已安装的 cryptofeed 3.0.5 的 metadata 里 `License` 就是 `None`）。

## 一、直接依赖（随 FP 分发）

| 依赖 | 版本约束 | 许可证 | 风险 | 处置 |
|---|---|---|---|---|
| **cryptofeed** | `==3.0.5`（Python ≥3.13） | **AGPL-3.0** + §7(b) 附加署名条款 | **高**：AGPL 对网络服务同样生效，若 FP 对外提供服务，可能被要求公开源码 | 见第三节：降低为可选 + 逐步替换 |
| ccxt | `==4.5.50` | MIT | 无 | 保留（统一 REST 接口） |
| fastapi / uvicorn / starlette | ≥0.115 / ≥0.30 | MIT / BSD-3 | 无 | 保留 |
| httpx | ≥0.27 | BSD-3 | 无 | 保留 |
| websockets | ≥12 | BSD-3 | 无 | 保留 |
| yfinance | ≥1.8.0 | Apache-2.0 | 无 | 保留（美股） |
| exchange-calendars | ≥4.13 | Apache-2.0 | 无 | 保留（交易日历） |
| lightweight-charts（前端） | — | Apache-2.0 | 无 | 保留 |

## 二、参考但未引入的开源项目

| 项目 | 许可证 | 能否拷代码 | 我们怎么用 |
|---|---|---|---|
| freqtrade | **GPL-3.0** | ❌ 不能 | 只借鉴设计（time-jump 检测、增量刷新） |
| hummingbot | Apache-2.0 | ✅ 可以（需保留 NOTICE/署名） | 借鉴并可按需移植 CandlesFeed 结构 |
| klinehouse | MIT | ✅ 可以（保留版权声明） | 借鉴重连即补、游标分页 |
| nautilus_trader | **LGPL-3.0** | ⚠️ 拷贝需 LGPL 化 | 只借鉴架构（统一数据引擎） |
| jesse | MIT | ✅ | 借鉴多周期聚合口径 |
| cryptostore | **AGPL-3.0** | ❌ 视同 cryptofeed | 不引入 |
| binance-public-data | MIT | ✅ | 我们已用同一套 S3 归档路径 |
| gapless-crypto-data / wickdata / crypto-data-downloader | MIT | ✅ | 参考完整性校验口径 |

## 三、cryptofeed 的 AGPL 处置计划

**现状**：`app/market_data/quote_source.py` 与 `market_data/cryptofeed_feed.py`
用 cryptofeed 订阅 `trades` / `funding` / `open_interest` / `liquidations`。

**已经发生的收敛**：技术指标全关后，只用到 `trades` 与 `ticker`；
行情 K 线走的是**自有 Binance WS**（`app/sources/futures_klines.py`），不经 cryptofeed。

### 迁移第二步的实测结论（2026-12-10，未完成，已回退）

目标：关掉 cryptofeed，报价走自有 Binance WS。

**现象**：`FINPULSE_CRYPTOFEED=0` 后，`binance_futures` 连上、收到约 5,000 条消息，
随后 `msg_count` 与 `last_msg_ts` **完全冻结**（20 秒 0 增量、last_msg 停在 24 秒前），
但 `connected=true`、`reconnects=0`、`error_count=0`、**没有任何关闭/异常日志**。

**排除法**（全部实测）：

| 假设 | 实验 | 结果 |
|---|---|---|
| 归档/路由不通 | 逐路由探测 | `/market/stream` 对 `@ticker`/`@markPrice@1s`/`@aggTrade` **都正常**；根路径与 `/public` 在本机网络下不通 |
| 流名大小写 | `@markPrice@1s` vs `@markprice@1s` | camelCase 正确，全小写无效 |
| 订阅过多被踢 | 用应用真实列表（46 标的 / 138 流 / URL 2,599 字符）独立跑 25s | 3,014 条，**未断开** |
| 运行时 SUBSCRIBE 不可用 | `/market/stream` + SUBSCRIBE | ack `{"result": null}`，数据正常 |
| 分批订阅被拒 | 完全复刻应用做法（100 条/批 + 0.2s 间隔）跑 30s | 每秒 90~300 条，**稳定** |
| 报价其实还在走 | WS 观察价格变化 | BTC 10 秒内 4 个价位 → **行情经 chart feed 仍在更新**，掩盖了报价源冻结 |

**结论**：币安侧、订阅方式、流名都没问题；冻结发生在**应用内部**的
`BinanceWSConnection._run` 循环里（既没有 `async for` 退出日志，也没有异常日志），
且由于图表 K 线 feed 仍在推送价格，故障被"看起来正常"掩盖了。

**回退**：为避免线上报价质量下降，已恢复 cryptofeed，`health=ok`、K 线 193/193 全绿。

**已落地的修复（本轮）**：`binance_ws._run` 用 `asyncio.wait_for(ws.recv(), timeout=...)`
取代 `async for raw in ws`，并新增静默看门狗（默认 90s，`FINPULSE_WS_SILENCE_S` 可调）。
实测把阈值调到 25s 后，原生源的"永久冻结"变成"每约 20 秒一批、每批约 4,100 条"，
不再卡死；但吞吐仍只有 cryptofeed 的 1/9（约 200 msg/s vs 1,800 msg/s），
离切换到原生还差一步吞吐分析。

**下一步（已定的调试方案）**：
1. 在 `binance_ws._run` 里加帧级日志（每 100 帧一行：条数/最后事件类型/连接时长）；
2. 捕获 `ws.close_code`/`close_reason` 并在 `except` 分支落 INFO；
3. 单独用 `FINPULSE_CRYPTOFEED=0` 跑 10 分钟，确认冻结时刻的最后一帧是什么事件；
4. 修好后再切开关，并要求：`msg_count` 连续增长 ≥ 5 分钟 + 价格 ts 新鲜度 < 2 秒 才验收。

**三步走**：

1. **本阶段（已做）**：把 cryptofeed 的使用面缩到最小（`DERIVATIVES=0` 后只剩 trades/ticker），
   并在本文件登记 AGPL 风险与署名要求。
2. **下一阶段**：用自有 WS（已在用，`binance_futures` 的 kline/trade 流）覆盖 trades 一路，
   把 cryptofeed 变成 `FINPULSE_CRYPTOFEED=1` 才启用的可选依赖，默认关闭。
3. **可选终态**：若需要多交易所统一归一化，再评估 Hummingbot 的 CandlesFeed（Apache-2.0）。

> 注意：AGPL 的 §13 要求"通过网络提供服务时提供源码"。只要 FP 只是本机自用工具，
> 风险可接受；一旦对外提供服务或分发二进制，必须先完成第 2 步。

## 四、署名要求（cryptofeed §7(b) 附加条款）

若继续使用 cryptofeed，衍生作品必须保留：版权声明 + 作者署名（Bryant Moscon）
+ 指向上游仓库的说明。这条**比纯 AGPL 更严格**，不能只写"使用了 cryptofeed"就算完。
