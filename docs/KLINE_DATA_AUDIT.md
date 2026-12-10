# K 线数据链路审计报告（第一轮）

> 原则：只写有证据的结论。凡是"推断"都标注，未验证的不当作已解决。

## 一、当前架构（实测，非文档推断）

```
                     ┌──────────────┐
  前端 Chart ──► /api/klines ──► V2 engine.bars()  ── 命中本地且新鲜 ──► kline.db
                     │                │
                     │                └─ 缺失/陈旧 ──► 【已删除】ccxt 现拉现写
                     │
                     └─► V1 管线：本地库 → 币安 REST（限频器）→ Vision 归档 → WS 尾部
                                                   │
                                                   └─► 缺口检测 → repair_tasks 队列
                                                          └─ REST 被封 → 归档（新增）
```

**权威 K 线库只有一个**：`~/.local/share/finpulse/kline.db`（`bars` 表 265 万行）。
`market_data_v2.db` 只存 OI/资金费率/多空比/强平，不含 K 线。

## 二、发现的问题（按影响排序）

| # | 问题 | 证据 | 状态 |
|---|---|---|---|
| 1 | REST 被封时修复队列只 `skipped_banned`，缺口在封禁期完全停摆 | `health.repair.skipped_banned: 175`；日志 `binance-limit HTTP 418 全局冷却至 …`（12-09 15:19、12-10 17:21） | 已修：归档兜底 |
| 2 | **ccxt 是第二条 K 线生产路径**，绕过全局限频器，且写入的行缺 `quote_volume/trades/taker_buy` | `bars.source='ccxt'` 有 BTCUSDT 5,432 行 / ETH 1,753 行；`engine.py` 直接 `stage_bars(source="ccxt")` | 已修：删除该写库路径 |
| 3 | 高周期（1h/4h/1d）无人开图就不更新，尾部滞后 11–40 小时 | BTC 1h 末根 12-09 20:00（滞后 668 min）、ETH 4h 滞后 9,303 min | 已修：`kline_tail_watch` 每 10 分钟把尾部入队 |
| 4 | 缺"某标的某周期缺什么"的查询口径 | 之前只能靠肉眼/临时脚本 | 已加 `GET /api/kline-health` |
| 5 | 归档未发布与"真没数据"混为一谈，会反复重试 404 | 一度 3 分钟 718 条 `归档未发布` | 已修：`ArchiveNotPublished` + 1 小时长退避 |
| 6 | 部分周期从未入库（SOL 1m/1h/4h/1d、XAU 5m 缺失） | 库内 `bars` 无对应行 | 打开图表时 V1 自动拉；未做批量预热（试过自动种子：97×6=1341 个任务、几十万次下载，已回退） |
| 7 | 美股交易日历（夏令时/提前收盘/停牌）未建模，预期根数按 24/7 算 | `api/kline-health` 对 TradFi 只能标注 `session_based` | **未完成** |
| 8 | 多周期聚合引擎未落地：`source=rebuild` 只有 3 千行，且不校验原生 K 线 | `bars` 中 rebuild 仅 ANT/BTC 等少数 | **未完成** |
| 9 | 前端补齐历史缺口后是否 `setData` 而非 `update`，未逐路径验证 | 未做 | **未完成** |
| 10 | 健康中心 UI | 已加：设置 →「打开数据健康中心」，含概览/筛选/单条修复；截图 `docs/shots/kline-health-center.png` | **已完成** |
| 11 | `/api/kline-health` 路由冲突导致图表白屏 | 每个面板 `TypeError ... reading 'find'` | 已修（详见下节） |

### 第二轮新增：图表白屏的真正根因（我引入的）

**症状**：每个图表面板都显示 `TypeError: Cannot read properties of undefined (reading 'find')`，
K 线整块白屏。

**定位**：用 sourcemap 把压缩后的 `34:246856` 映射回 `Chart.tsx:357 ChartPanelImpl`，
再逐层查 `.find(`，锁到 `web/src/klineHealth.ts:pickIntegrity`：

```ts
if (!payload) return null;
return payload.items.find(...)      // payload 有值但 items 缺失 → 崩
```

**根因**：我新增的「单序列体检」用了 `/api/kline-health`，而这个路径**已被聚合版占用**。
FastAPI 先注册者胜出，健康徽标拿到的是单序列对象（没有 `items`），
`payload.items.find` 抛错 → React 错误边界接住 → 整个 ChartPanel 白屏。

**修法**：
1. 新端点改名 `/api/kline-health/series`（聚合版 `/api/kline-health` 原样保留）
2. `pickIntegrity` 加 `Array.isArray(payload.items)` 保护——接口口径再变也不会崩图表
3. 新增 `tests/test_kline_health_routes.py`：断言三个健康路径互不相同、
   且全应用没有重复注册的 `/api/*` 路由
4. 前端门禁加断言：`pickIntegrity` 必须先校验 items 是数组

**验证**：修复后 `canvases: 28, errBanners: [], errors: []`，四图正常。

> 教训：给 `chart` 面板供数的任何接口改形状，都必须同时加前端兜底；
> 一个 `find` 就能让整个图表消失，而数据其实是好的。

## 三、本轮实际改动

1. `app/kline_archive.py`（新）：`data.binance.vision` 按 UTC 日取数。
   - 时间戳归一（微秒/秒/毫秒），避免同一根 K 线两种 ts
   - `ArchiveNotPublished` 区分"尚未发布"与"该日无数据"
2. `fetch_repair_range`：REST 被封或中途限频 → 自动走归档
3. `kline_repair`：封禁时不再跳过任务；归档未发布用 1 小时长退避
4. `kline_tail_watch`（main.py）：10 分钟一轮 + 启动先跑，尾部自动入队（优先级 0）
5. `GET /api/kline-health`：覆盖/缺口/尾部延迟/来源/待修复任务
6. `MarketDataEngine.bars`：删除 ccxt 拉取与写库，缺失返回空由 V1 接管

### 第三轮：聚合交叉校验 + 又一个真 bug（来源优先级漏登记）

**新增能力**
- `app/kline_consistency.py`：用 1m 聚合出 5m/15m/1h，与原生逐桶比对。
  三类结论分开算：`mismatch`（两边都有但对不上）、`base_incomplete`
  （基础 1m 缺根 → 不可验证）、`unfinished`（当前未走完的桶，不参与）。
- `GET /api/kline-consistency?symbol&interval&days`
- `POST /api/kline-source-repair`：把 `source in (ccxt,ws,local)` 占用的区间重拉，
  靠 upsert 的 rank 守卫让归档覆盖
- 健康中心每行新增「校验」按钮（1m 会直接提示"没有更细的基础周期"）

**实测（BTCUSDT，近 2 天）**

| 周期 | 可比桶 | 一致率 | 基础不全 | 不一致 |
|---|---|---|---|---|
| 5m | 457 | 99.1% | 107 | 4 |
| 15m | 152 | 100% | 39 | 0 |
| 1h | 37 | 97.3% | 3 | 1 |

**顺带查出的第二个真 bug**：那 4 个不一致桶里，`source=ccxt` 的 1m 与 5m
**自相矛盾**（同一桶成交量差 30%，收盘价差一根）——ccxt 历史行本身不可靠。

而我新加的归档来源 `vision` 在 `SOURCE_RANK` 里**没有登记**，
`stage_bars` 取到 rank 0，upsert 守卫 `excluded.rank > bars.rank` 永不成立：
归档"写入成功"但桶里的旧值纹丝不动。已登记 `vision: 30`，
并补单测锁住"归档必须能覆盖 ccxt 行"。

### 第四轮：交易日历 + 界面自愈演练 + 低可信来源批量重拉

**1. 交易日历（item 2）**
- 实测结论：币安 TradFi 永续（NVDAUSDT/XAUUSDT）**24 小时都有 K 线**，
  所以预期根数按 24/7 算；只有美股正股（Yahoo/腾讯源）需要日历。
- `app/market_calendar.py`：`is_session_open` / `expected_slots` / `classify_gap`
  （缺口定性为 `market_closed` / `real` / `unknown`）
- `GET /api/market-calendar?market=us&date=`：实测 12-24 判为提前收盘（02:00 收）、
  12-25 判为休市、12-05（周六）休市
- 单序列体检对 `session_based` 序列按交易时段算预期，并给每段缺口打标签

**2. 界面自愈演练（item 3，真机）**
- 删掉 BTCUSDT 1h `12-08 16:00` 一根 → 打开界面，健康徽标显示「缺 12 根」
- 界面内调用修复接口 → 徽标 5 秒内变「缺 11 根」（无刷新、无报错）
- 该根从归档补回，值完全一致：`close 47781.4 / vol 13555.807 / source=vision`
- 剩下的 11 根缺口是 `12-09 21:00 → 12-10 07:00`，属于**尚未发布的当日归档**，
  不是修复失效

**3. 低可信来源批量重拉（item 4）**
- `GET/POST /api/kline-source-audit`：实测 **18,197 行 / 288 个序列** 是
  ccxt/ws 写的（早期 CCXT 现拉现写留下的）
- 后台 `kline_source_watch` 每 20 分钟分批（20 个序列）重拉，
  靠 `vision: 30` 的 rank 覆盖

**4. 又一个真 bug：合并任务会清掉退避**
`enqueue_repair` 合并重叠区间时写死 `attempts=0, next_ts=0` ——
任务因"归档未发布"退避到次日零点后，**用户每打开一次图表就把它重新点火**，
于是 404 空转、退避失效（实测 attempts 在 0/1 之间反复跳）。
已改为只扩大区间/抬优先级，只有显式 `force`（用户点修复）才清零。

### 第五轮：SKHYNIX/NVDA 1m·3m 仍缺 → 查清是哪一天、什么时候补

**用户反馈**：SKHYNIXUSDT、NVDAUSDT 的 1m/3m 还缺 K 线。

**实测定位**（直接查库，不猜）：

| 序列 | 缺口 | 根数 |
|---|---|---|
| SKHYNIXUSDT 1m | 12-09 08:00 → 12-10 08:00 | 1441 |
| SKHYNIXUSDT 3m | 12-09 07:57 → 12-10 08:00 | 480 |
| NVDAUSDT 1m | 12-09 07:59 → 12-10 06:04 | 1324 |
| NVDAUSDT 3m | 12-09 07:57 → 12-10 06:03 | 441 |

**全部落在同一个区间：12-09 UTC 这一天**（= 北京时间 12-09 08:00 → 12-10 08:00）。
不是修复失败，是这一天两个源都没有：
- 币安 REST 被封到 **17:21**（418，我们的 IP）
- 归档**还没发布**

**归档到底几点发布？**查 S3 的 Last-Modified（真实数据）：

| 数据日 | 实际发布（UTC） | 滞后 |
|---|---|---|
| 12-05 | 12-06 09:08 | 33.1h |
| 12-06 | 12-07 08:13 | 32.2h |
| 12-07 | 12-08 08:27 | 32.5h |
| 12-08 | 12-09 18:35 | 42.6h |

**结论：不是零点，也不是固定时刻，滞后 32–42 小时。**
所以"等到次日零点"这种推测是错的（我上一轮就是按零点算的，已改掉）。

**本轮改动**
1. `kline_archive.probe_day()`：HEAD 探测 + 300s TTL 缓存。
   未发布的日子**先探再决定要不要下载**，不再"下 40KB zip 再吃 404"。
2. `kline_publish_watch`：每 5 分钟强制重探"昨天"，一旦发布 →
   `unpark_deferred()` 把所有"等待归档发布"的任务立刻解锁（不必等 15 分钟）。
3. 退避从"次 UTC 零点"改成 15 分钟（探测很便宜，密集重探更划算）。
4. 健康中心直接显示**为什么还缺**：`等待归档发布（当日数据尚未生成）` /
   `归档已有，等待修复任务` / `已入队待修复`；单序列体检给出精确到哪一天 UTC。
5. 修掉自己引入的 500：概览里 `days = list(day_slices(...))` 遮蔽了外层的
   `days`（窗口天数，int），响应序列化时报 `Object of type date is not JSON serializable`。
   变量改名 `gap_days`，并补测试覆盖。

**验证**：pytest 736（新增 3 条探测 + 1 条解锁）、前端门禁 269。

## 四、验证证据

**故障注入（可重复）**
```
删除 BTCUSDT 1h 2026-11-20 12:00~14:59（3 根）
→ repair_tasks 入队（reason=fault-injection）
→ 执行器走归档（REST 当时处于封禁）
→ 3 根补回，source=vision，任务 status=done
```

**健康接口与独立测量一致**

| 序列 | 覆盖 | 缺根 | 尾部延迟 | 缺口段 |
|---|---|---|---|---|
| BTCUSDT 1m | 81.9% | 516 | 36 min | 1（12-09 21:54 → 12-10 06:29） |
| NVDAUSDT 1m | 53.9% | 1,327 | 4 min | 2 |
| BTCUSDT 1h | 100% | 0 | 669 min | 0（纯尾部滞后） |
| NVDAUSDT 15m | 100% | 0 | 9 min | 0 |

**测试**：`pytest` 723 passed（新增 6 条归档测试）、前端门禁 268 pass。

## 五、尚未解决的限制（明确写入，不掩盖）

1. **今天的归档必然拿不到**：币安日归档在 UTC 次日 08:00（北京时间）发布。
   所以 12-09/12-10 的数据必须等发布或等 REST 解封（17:21）。
2. **SOL 1m 等空序列**未触发首次回补（没有 coverage，尾部同步会跳过）。
   需要"发现空序列 → 拉最近 N 天"的入口，本轮未做。
3. **美股交易日历**未接入 `exchange_calendars`，TradFi 的预期根数只能按跨度估算。
4. **聚合引擎**未统一：`1w/1M` 由 1d 重建，但与交易所原生值未做交叉校验。
5. **健康中心 UI** 未实现，只有 API。
6. 尾部任务在封禁期会累积（当前 236 条 pending，已排到 1 小时后），
   解封或归档发布后会自动消化，但期间 `pending` 数字偏大。

## 六、下一轮建议顺序

1. 空序列首次回补（SOL 1m 等）——直接补数据，用户可见
2. 健康中心 UI 面板（复用 `/api/kline-health`）
3. `exchange_calendars` 接入 + TradFi 预期根数
4. 聚合引擎交叉校验（1m→3m/5m/15m 与原生对比，偏差超阈值标记不完整）
5. 前端 `setData` 路径审计与修复
