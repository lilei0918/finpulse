# 开源 K 线系统对比与 FP 复用决策

> 方法：**读源码**，不读 README。Freqtrade / Hummingbot / Klinehouse 为浅克隆后逐函数阅读；
> 其余项目只核对了 LICENSE 与整体架构，**未逐行审计**（文中明确标注）。
> 所有许可证结论均取自仓库内的 LICENSE 文件原文。

## 一、结论先行

| 结论 | 依据 |
|---|---|
| **Freqtrade 不能复用代码**（GPL-3.0），只能借鉴设计 | `freqtrade/LICENSE` 首行 "GNU GENERAL PUBLIC LICENSE Version 3" |
| **Hummingbot 可以复用**（Apache-2.0），是最值得抄的实时 K 线实现 | `hummingbot/LICENSE` "Apache License Version 2.0" |
| **Klinehouse 可以复用**（MIT），缺口补齐的写法最贴近 FP 需求 | `klinehouse/LICENSE` "MIT License" |
| **⚠️ cryptofeed 是 AGPL-3.0，FP 已经依赖它 —— 这是当前最大的合规风险** | `cryptofeed/LICENSE` "GNU Affero General Public License ... version 3" + 附加署名条款 |
| NautilusTrader 是 LGPL-3.0，直接拷贝代码需 LGPL 化，只适合借鉴架构 | `nautilus_trader/LICENSE` |
| Jesse / binance-public-data / wickdata / gapless / stonky 均 MIT，可用 | 各自 LICENSE |

## 二、逐项目评估

| 项目 | 许可 | 规模（实测） | 与 Binance USDT 永续 | 对 FP 的价值 |
|---|---|---|---|---|
| **Freqtrade** | **GPL-3.0** ⚠️ | 150,097 行 Python，tests 37 个文件 | ccxt 全支持，`ohlcv_candle_limit` 按交易所适配 | 设计借鉴：time-jump 检测、增量刷新、since 分页 |
| **Hummingbot** | **Apache-2.0** ✅ | 399,935 行 Python | `binance_perpetual` 专用 CandlesFeed（125 行） | **可直接复用**：deque + WS 先到 + 向左回补 |
| **Klinehouse** | **MIT** ✅ | 55,120 行 Python，tests 65 个 | 原生 Binance REST，写 Postgres+Redis | **可直接复用**：重连即补、游标分页 |
| **NautilusTrader** | LGPL-3.0 ⚠️ | Rust 内核 + Python | 支持，但重心是撮合/回测 | 架构借鉴：统一数据引擎、Parquet catalog |
| **Jesse** | MIT ✅ | 中 | 支持 | 借鉴：多周期聚合与 `import-candles` |
| **cryptofeed** | **AGPL-3.0** ⚠️⚠️ | 中 | 支持 | FP 已在用；**需评估迁移** |
| **cryptostore** | AGPL-3.0 ⚠️ | 小 | 支持 | 不引入（同 AGPL 风险 + 功能我们已有） |
| **binance-public-data** | MIT ✅ | 脚本 | 官方归档 | 我们已用同一套 S3 路径 |
| **wickdata / gapless-crypto-data / StonkyLab** | MIT ✅ | 小工具 | 支持 | 参考数据完整性校验口径 |
| **gapless-crypto-data** | MIT ✅ | 小 | 支持 | 参考"零缺口"验证思路 |

## 三、源码级细节（这三个是我逐函数读的）

### 3.1 Hummingbot `CandlesBase`（`hummingbot/data_feed/candles_feed/candles_base.py`，608 行）

**核心设计：WS 先到，历史向左补。**

```python
self._candles = deque(maxlen=max_records)          # L57 有界环形缓冲

async def fill_historical_candles(self):           # L413
    while not self.ready:
        await self._ws_candle_available.wait()      # 等第一根 WS K 线
        end_time = self._round_timestamp_to_interval_multiple(self._candles[0][0])
        missing_records = self._candles.maxlen - len(self._candles)
        candles = await self.fetch_candles(end_time=end_time, limit=missing_records)
        candles = candles[candles[:, 0] < end_time]  # 严格早于 WS 起点
        self._candles.extendleft(candles[-records_to_add:][::-1])
```

**为什么这个顺序比我现在的实现好**：FP 是"先拉历史、再订阅 WS"，两者之间有一个时间窗，
窗内产生的 K 线既不在历史里、也没被 WS 收到 —— 这就是**接缝缺口**。
Hummingbot 让 WS 先落一根，再**以这根为锚点向左回补**，接缝在构造上就不存在。

**数据质量闸门**（L276）：

```python
def check_candles_sorted_and_equidistant(self, candles):
    if not np.all(np.diff(timestamps) >= 0):
        self._reset_candles()                       # 非单调 → 全丢重来
    if not np.all(timestamp_steps == interval_in_seconds):
        self._reset_candles()                       # 不等距 → 全丢重来
```

对交易机器人合理（宁可重来），对看盘不合适（会白屏）——**FP 应保留缺口并标注，不能丢**。

**分页锚点**（L244 `get_historical_candles`）：`current_end_time = candles[0][0]`，
即按"实际返回的最旧一根"回退，不按 `cursor -= limit*step` 推算。
交易所少给几根时，后者会**跳过数据**，前者不会。

### 3.2 Freqtrade `refresh_latest_ohlcv`（`freqtrade/exchange/exchange.py` L3006 起）

**Time jump 检测**（L2846）：

```python
min_ts = dt_ts(date_minus_candles(timeframe, candle_limit - 5))
if min_ts < self._pairs_last_refresh_time.get(key, 0):
    not_all_data = False          # 一次请求够覆盖 → 用缓存 + 单次补尾
else:
    logger.info("Time jump detected. Evicting cache for ...")
    del self._klines[key]         # 跳空 → 丢缓存重新拉
```

这段代码直接对应 FP 的一个真实缺陷：**增量帧的前进方向跳空没有任何检测**。
FP 只在"旧根晚到"时标记 backfill，服务器回来的新帧若与本地末根之间有空洞，
就静默拼上去了（缺口被画出来但没人知道）。本轮已按这个思路修（见第五节）。

**分批并发**（L3032）：`for dl_jobs_batch in chunks(ohlcv_dl_jobs, 100)` ——
一次最多 100 个品种并发，避免打爆 ccxt 限频。FP 是逐标的排队，天然更保守。

### 3.3 Klinehouse `GapFiller`（`src/ingester.py` L60-135）

```python
last_ms = await self._latest_open_time_ms(symbol)   # 库里最后一根
start_ms = last_ms + interval_ms                    # 从它之后开始
while start_ms < now_ms:
    params = {"startTime": start_ms, "limit": _REST_PAGE_SIZE}
    rows = resp.json()
    start_ms = rows[-1][0] + interval_ms            # 按实际最后一根推进
    if len(rows) < _REST_PAGE_SIZE: break           # 不足一页 = 已追平
```

**关键点**：补数在**启动和 WS 重连时触发**（`_fill_all_gaps` L207 / 注释 L2
"fills gaps via REST on (re)connect"）。FP 的同类逻辑挂在 API 请求和 10 分钟定时器上，
**WS 重连本身不触发补数** —— 重连后如果没人看这张图，缺口就一直留着。

## 四、FP 当前实现 vs 成熟实现的逐项对比

| 维度 | Freqtrade | Hummingbot | Klinehouse | **FP 现状** | 判定 |
|---|---|---|---|---|---|
| 历史下载 | `since_ms` + 多次调用 | 按最旧一根回退分页 | 按最后一根推进分页 | 按 `last_ts + step` 推进 | ✅ 等价 |
| 增量更新 | time-jump 检测 → 丢缓存 | WS 为主 | 重连即补 | 4s 轮询 + WS，**无前进跳空检测** | ❌ 本轮修 |
| 分页边界 | `limit` 由交易所适配 | `_is_last_candle_not_included` 显式处理 | `len(rows) < page` 判结束 | 显式处理闭区间 | ✅ |
| 缓存 | 内存 `_klines` + 有效期 | deque + 就绪标志 | Redis | 本地 SQLite + 内存 LRU | ✅ 更强（持久化） |
| WS 断线重连 | ccxt.pro | `listen_for_subscriptions` 无限重试 | 重连即补 | 有重连，**不触发补数** | ⚠️ 见下轮 |
| 历史+实时衔接 | 单次请求覆盖 + 缓存 | **WS 先到、向左回补** | 从末根补到 now | 先历史后 WS，**有接缝风险** | ⚠️ 借鉴 Hummingbot |
| 持久化 | 文件 / SQL | 内存 | Postgres | SQLite（唯一权威库） | ✅ |
| 完整性检测 | 无（只判跳空） | 等距校验（不合格就丢） | 无 | `missing_ranges` + 健康接口 | ✅ 最强 |
| 缺口修复 | 无 | 无 | 有（仅尾部） | 有（内部+尾部+归档兜底） | ✅ 最强 |
| 多周期聚合 | 按需重采样 | 不支持 | 不支持 | `aggregate_rows` + 交叉校验 | ✅ 更强 |
| 限频 | ccxt 内建 + 分批 100 | 共享 throttler | 无 | 全局 `binance_ratelimit` + 权重 | ✅ |
| 前端更新 | 不涉及 | 不涉及 | 不涉及 | 增量 `update` + 全量 `setData` | ⚠️ 跳空漏检，本轮修 |
| 许可证 | GPL-3.0 | Apache-2.0 | MIT | — | 前者不可抄 |

## 五、本轮据此做的改动

### 5.1 前端：补上"前进方向跳空"检测（Freqtrade 的 time-jump 思路）

新增 `web/src/klineMerge.ts`（纯函数，可单测）：

```ts
export function hasForwardGap(prevTime, incomingTimes, stepSec): boolean {
  let expected = prevTime + stepSec;
  for (const time of incomingTimes) {
    if (time <= prevTime) continue;
    if (time > expected) return true;   // 中间缺根
    expected = time + stepSec;
  }
  return false;
}
```

`Chart.tsx` 的增量分支改用它：发现跳空 → `requestBackfill()` → 走 `setData` 整段重建，
不再用 `update` 拼出"假连续"。测试 `web/scripts/test-kline-merge.cjs`（4 条）。

### 5.2 合规：登记 AGPL 依赖（cryptofeed）

新增 `docs/THIRD_PARTY_LICENSES.md`：列明 cryptofeed 为 AGPL-3.0 + 附加署名条款，
给出"可替换路径"（自有 Binance WS / Hummingbot Apache-2.0 CandlesFeed 设计）。

## 六、下一步（按价值排序）

1. **接缝改造**：把历史加载改成"WS 先落一根 → 以它为锚向左回补"（Hummingbot 模式）。
   现状是历史先到、WS 后到，接缝靠 30 秒冷却的重载兜底，不优雅。
2. **WS 重连触发补数**：仿 Klinehouse，在服务端 K 线 feed 的 reconnect 回调里
   直接 enqueue 尾部修复，而不是等 10 分钟定时器。
3. **cryptofeed 迁移评估**：AGPL 风险 + 我们其实只需要 `klines`/`trades` 两路。
   建议先用自有 WS 覆盖这两路，再把 cryptofeed 降级为可选依赖。
4. 多标的长时间压测（BTC/ETH + 随机 2 个永续 × 7 周期 × 24h），产出完整率曲线。

## 七、明确不做的事

- 不引入 freqtrade 的策略/回测/技术指标（GPL + 与需求无关）
- 不引入 nautilus 的撮合/订单引擎（LGPL + 体量过大）
- 不引入 cryptostore（AGPL，且它的"把 WS 存成 parquet"我们已有等价能力）
- 不用插值/前值填充补缺口（会污染回测与画线）
