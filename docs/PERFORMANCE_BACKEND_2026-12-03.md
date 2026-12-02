# 后端消息量与内存优化（2026-12-03）

范围：`app/sources/binance_futures.py`、`app/store.py`。未改 API 形状、WebSocket 协议、指标公式与任何业务数据。

## 1. 问题定位

用 `cProfile` 在独立端口 + 独立数据目录下跑 75 秒（`FINPULSE_DATA_DIR/CACHE_DIR/NEWS_DIR` 全部指向临时目录，不影响用户数据），热点如下：

| 位置 | 调用次数 / 75s | 结论 |
|---|---:|---|
| `_on_public` → `_on_book_ticker` | 99,062 | 占全部 `update_tick` 的 **75.7%** |
| `store.update_tick` | 130,878 | 每秒 1,745 笔，其中四分之三来自盘口 |
| `_update_five_minute` | 114,611 | 逐笔入历史，高频品种 6 分钟窗口涨到十万条量级 |
| `websockets.frames.parse` + `permessage_deflate.decode` | 129,791 | 与消息条数一一对应 |

单独测流：订阅 `btcusdt@bookTicker` + `ethusdt@bookTicker` 两条流，20 秒收到 19,619 条（**981 条/秒**）。
而 `web/src` 全量搜索 `bid` / `ask` **零命中** —— 前端从不渲染买一卖一。也就是说七成以上的 WS 消息、解压、JSON 解析、Tick 构造与合并，全部服务于没有任何消费方的字段。

## 2. 改动

### 2.1 bookTicker 改为默认不订阅

`app/sources/binance_futures.py`

- 新增 `book_ticker_enabled()`，读 `FINPULSE_BOOK_TICKER`（默认 `0`，兼容 `TBOARD_BOOK_TICKER`）。
- 关闭时 `book_symbols` 为空集合 → 不再建立 `/public` 连接，`markPrice` / `aggTrade` / `ticker` 全部保留在 `/market` 上。
- 需要盘口时设 `FINPULSE_BOOK_TICKER=1`，订阅与解析路径原样恢复。
- 顺带修掉一处隐患：`book_symbols` 原先直接引用模块级常量 `PERP_SYMBOLS`，`add_item` / `remove_item` 里的 `discard()` 会永久改写这个常量。现在一律 `set(...)` 拷贝。

订阅流构造抽成 `_market_streams()` / `_public_streams()`，`start()` 与 `_resubscribe()` 共用，避免两处重复且容易走偏。

### 2.2 五分钟涨跌幅历史按 1 秒采样

`app/store.py`

`_update_five_minute` 原先每笔成交都 `append` 一个样本。BTC/ETH 的 `aggTrade` 每秒数百笔，6 分钟保留窗口因此堆积到 `速率 × 360` 条。

现在同一个采样桶（1 秒）内只保留最新一笔，桶起点记在 `_price_sample_ts`：

- 桶内后续成交用 `hist[-1] = (ts, price)` 覆盖，不再追加；
- 桶满 1 秒后追加新样本；
- 时钟回拨（`ts < 上一笔`）时仍然追加，保持原有乱序语义。

对 `change_5m` 无可见影响：基准点容差本来就是 ±30 秒，基准样本现在最多老 1 秒。

### 2.3 `update_tick` 去掉生成器

`any(getattr(tick, f) is not None for f in _PRICE_FIELDS)` 改成直接属性判断。这是全仓调用最频繁的函数（每秒上千次），省掉一次生成器创建 + 5 次 `getattr`。

## 3. 实测

同一套代码、同一个测量脚本（`/tmp/measure_finpulse.py`：独立端口、临时数据目录、预热 15 秒后挂 1 个 WS 客户端、采样 40 秒读 `/proc/<pid>/stat`），只切换 `FINPULSE_BOOK_TICKER`：

| 指标 | bookTicker 开（改前） | bookTicker 关（改后） | 变化 |
|---|---:|---:|---:|
| 后端 CPU（占单核） | 10.89% | 5.06% | **-54%** |
| WS 消息总数（55 秒窗口） | 54,990 | 18,321 | **-67%** |
| 快照频率 | 1.00 /s | 1.00 /s | 不变 |
| 快照带宽 | 128.4 KB/s | 128.4 KB/s | 不变 |
| 进程 RSS（短跑） | 101 MB | 98 MB | 基本持平（长跑差异见下） |

cProfile 侧同样印证：75 秒内函数调用总数从 15,056,443 降到 4,957,614（**-67%**），`update_tick` 调用次数从 130,878 降到 29,081。

五分钟历史样本数（`300 笔/秒 × 360 秒` 模拟，用于说明机制）：

| 版本 | 单标的 6 分钟窗口样本数 |
|---|---:|
| 改前（逐笔） | 108,000 |
| 改后（1 秒采样） | 324 |

**但这个 300 笔/秒 是刻意取的偏高值，不能当成真实收益。** 实测 BTCUSDT 的 `aggTrade` 在安静时段只有约 7.5 条/秒（2026-12-03 07:56 CST，15 秒窗口），活跃时段才到百条量级。按实测速率换算：

| BTC `aggTrade` 速率 | 改前样本数 | 改前量级 | 改后 |
|---|---:|---:|---:|
| 7.5 条/秒（安静） | 2,700 | 约 0.3 MB | 约 360 条 |
| 100 条/秒（活跃） | 36,000 | 约 4 MB | 约 360 条 |

即 BTC + ETH 合计节省在 **几 MB** 量级。内存不是这次优化的主战场，消息量与 CPU 才是；这一项的价值更多是去掉 `while` 指针推进和 `del hist[:head]` 压缩随样本数增长的无效开销。

## 4. 线上验证（重启后 35 分钟）

`systemctl --user restart finpulse-backend`，进程 8511，启动于 2026-12-03 07:24:15。

| 指标 | 重启前（旧代码） | 重启后 | 变化 |
|---|---:|---:|---:|
| 后端 CPU（占单核，60 秒窗口） | 15.2% | 8.1% ~ 8.3% | **-46%** |
| WS 消息速率 | 约 990 条/秒 | 484 条/秒 | **-51%** |
| 进程 RSS | 245 MB（运行 7 分钟） | 265 MB（运行 35 分钟后走平） | 见下 |

RSS 说明：启动时 111 MB，随后涨到约 265 MB 并在 45 秒/80 秒两次采样中保持不动（不是持续泄漏）。`smaps_rollup` 显示 Anonymous 215 MB、VmData 预留 763 MB，属于 pymalloc arena 峰值驻留（大 K 线响应解析后的瞬时峰值不会归还 OS），与 5 分钟历史无关——这一项本来也只值几 MB。旧版 245 MB 是运行 7 分钟的数字，两者不可直接比较。

功能回归（同一快照内核对）：

- `change_5m` 覆盖 **296/296** 个标的，采样改动没有让 5 分钟涨跌幅失效。
- 24h 涨跌幅 / 成交额 / 标记价 / 资金费率 / 持仓量 / 基差全部正常（BTC 基差 -0.059%、资金费率 0.0073%）。
- `data_status=live` 284/296（其余为休市或延迟，符合当时时段）。
- K 线缓存命中率 98.7%（1,200 hit / 16 miss），Electron 窗口重启后自动重连（`websocket_clients=1`）。
- 五个源全部在线，`binance_futures` 的 detail 为 `market:up`，已无 `public:up`。

## 5. 验证

```bash
.venv/bin/python -m pytest -q          # 257 passed
```

新增测试：

- `tests/test_source_subscriptions.py`：默认不订阅 bookTicker、`FINPULSE_BOOK_TICKER=1` 可恢复、`book_symbols` 不别名模块常量。
- `tests/test_store.py::test_high_frequency_ticks_are_sampled_not_appended`：0.8 秒 400 笔只留 1 个样本，跨秒新增样本，`change_5m` 仍按最新价与基准价计算。

## 6. 未做（有意）

- 未从快照里删掉 `bid` / `ask` 字段：需要同步改 `web/src/types.ts` 与结构共享比较，收益只有约 6.5 KB/s，不值得动协议。
- 未动 `@ticker`（296 条流 ≈ 300 条/秒）：它是 24h 涨跌幅与成交额的主来源，REST 批量兜底只有 20 秒粒度。
- 未动前端渲染：Electron 渲染进程另有约 15% 单核占用，但当前环境无法对渲染进程做可信剖析，不做猜测性改动。
