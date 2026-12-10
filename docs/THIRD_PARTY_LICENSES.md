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
