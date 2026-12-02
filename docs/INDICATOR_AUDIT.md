# I0 指标引擎源码审计

审计日期：2026-12-02
审计对象：`/home/lilei/Documents/finpulse`（提交基线见 `git log`，本次未修改任何业务代码）
依赖版本：lightweight-charts **4.2.3**、React 19.1.1、Vite 7.1.3、Zustand 5.0.8、Electron 38.2.0、Python 3.12

> 说明：`AGENTS.md` / `CLAUDE.md` 不存在。已阅读 `docs/UI_DESIGN.md`、`docs/PERFORMANCE_BASELINE.md`、`docs/PERFORMANCE_OPTIMIZATION.md`、`docs/UI_AUDIT.md`、`docs/WORKSPACE_AND_CHART.md`、`docs/AUDIT-2026-12-01.md`。

---

## 一、结论速览（对应 10 个问题）

| # | 问题 | 结论 |
|---|---|---|
| 1 | 现有指标 | **仅 SMA 一种**（前端硬编码 MA5/10/20/60），成交量柱仅画不做均线，其余全部缺失 |
| 2 | 可复用 | K 线数据管道、`series.update()` 增量渲染、`KlineCache`、Tick `extra` 通道、`/api/klines` 原始 12 列、涨跌色板 |
| 3 | 需新增 | RSI/ATR/VWAP/RVOL/EMA/SMA 参数化、OI/CVD/Liquidation/Funding/Premium 序列、SMC 结构、指标 UI 与预设 |
| 4 | 交易所原始数据 | Binance 覆盖 OI/资金费率/主动成交/强平；OKX 覆盖 K 线但**无 taker 买卖量**；股票仅有 OHLCV |
| 5 | 需本地长期采集 | OI 历史（交易所仅 30 天）、强平事件（无历史）、CVD 累计（若走逐笔）、资金费率历史 |
| 6 | 副图支持 | **v4 无原生 Pane**。当前用独立 priceScale + scaleMargins 模拟。可做 2 个以内副图，或多 Chart 同步 |
| 7 | 前后端分工 | 可见图表指标在 **TS** 算；多标的快照/扫描/衍生品在 **Python** 算；两侧共用 golden fixture 交叉校验 |
| 8 | 不破坏 A0/A1 | 指标状态不进 `ticks`、不进 App 根订阅；每个 ChartPanel 自持指标实例；不新增 WS 连接 |
| 9 | 与 UI 计划协调 | 指标按钮挂到 ChartPanel 工具栏；设置项复用 `storage.ts`；不改工作区布局结构 |
| 10 | 阶段交付 | 见文末「阶段拆分与验收」 |

---

## 二、Q1 现有指标实现（逐条证据）

### 2.1 唯一的指标：SMA

`web/src/Chart.tsx:77`

```ts
const MA_DEFS = [
  { key: "ma5", period: 5, color: "#ffb020" },
  { key: "ma10", period: 10, color: "#5ab8ff" },
  { key: "ma20", period: 20, color: "#8f6bff" },
  { key: "ma60", period: 60, color: "#50d2c1" },
] as const;
```

- 周期固定 5/10/20/60，不可配置。
- 颜色硬编码，不随主题变化（与主题系统脱节）。
- 计算在 `updateMaSeries()`（`Chart.tsx:230`）：历史全量 O(n·period)，实时更新时对最后一根重算 O(period)。
- 本质是 **SMA**（`sum / period`），不是 EMA。

### 2.2 成交量

`Chart.tsx:296` 用 `addHistogramSeries({ priceScaleId: "vol" })` 叠加在**同一 pane** 的独立价格轴上，靠 `scaleMargins` 压到下方 24% 区域：

```ts
chart.priceScale("vol").applyOptions({
  autoScale: true,
  scaleMargins: { top: VOLUME_TOP_MARGIN, bottom: VOLUME_BOTTOM_MARGIN }, // 0.76 / 0.02
});
```

颜色跟随涨跌（`Chart.tsx:475`），无成交量均线、无 RVOL、无放缩量状态。

### 2.3 其它

- 无 RSI / ATR / VWAP / MACD / BOLL / KDJ / OBV。
- 无绘图工具、无指标图例、无指标选择器。
- 后端 `app/` 目录下无任何指标计算模块（`grep -ri "rsi\|atr\|vwap" app/` 无命中）。

---

## 三、Q2 可复用资产

| 资产 | 位置 | 复用方式 |
|---|---|---|
| K 线管道 | `GET /api/klines`（`app/main.py:524`） | 指标直接消费，不新增行情请求 |
| 原始 12 列 | 后端透传 Binance 数组（含 taker buy base/quote） | 索引 9/10 已在前端被丢弃，扩展映射即可得 CVD |
| 增量渲染 | `candleRef.current.update()` / `volRef.current.update()` | 指标 series 沿用同一模式 |
| 有界缓存 | `app/kline_cache.py`（LRU + TTL + 根数上限） | 新增指标缓存时沿用同款实现，勿另造 |
| Tick `extra` | `app/models.py` `Tick.extra` | 资金费率/OI/多空比已在此通道，指标快照可直接扩展 |
| 涨跌色板 | `Chart.tsx` `palette(theme)` | 所有新指标统一取色，禁止硬编码 |
| 存储约定 | `web/src/storage.ts` | 指标配置/预设按既有 key 规范持久化 |
| 虚拟滚动 | `@tanstack/react-virtual` | 指标选择器列表直接复用 |

---

## 四、Q3 需新增（按模块）

- **趋势**：SMA(n)、EMA(n)、VWAP（Session/Daily/Weekly/Anchored + 标准差带）
- **动量**：RSI(Wilder)、背离检测
- **波动率**：ATR(Wilder)、ATR%、ATR 分位、ATR 倍数通道
- **成交量**：Volume MA、RVOL、放缩量状态、CVD（K 线口径 + 逐笔口径）
- **衍生品**：OI 序列与多周期变化率、Liquidation 统计、Funding 历史与结算倒计时、Premium 扩展
- **结构**：Swing H/L、BOS、CHoCH、FVG
- **框架**：指标注册表、参数校验、指标实例缓存、指标事件、快照 API、指标 UI

---

## 五、Q4 数据源能力矩阵（已核对现有代码）

### 5.1 当前已接入

| 数据 | 来源 | 代码位置 | 频率 |
|---|---|---|---|
| 标记价 / 指数价 / 资金费率 / 下次结算 | WS `<sym>@markPrice@1s` | `binance_futures.py:215` | 1s |
| 最新成交价 | WS `<sym>@aggTrade` | `binance_futures.py:242` | 实时（**qty 与 buyer-is-maker 被丢弃**） |
| 买一卖一 | WS `<sym>@bookTicker` | `binance_futures.py` | 默认不订阅（`FINPULSE_BOOK_TICKER=1` 才开）；前端无 bid/ask 消费方 |
| 当前 OI | REST `/fapi/v1/openInterest` | `binance_futures.py:347` | 轮询 |
| 多空账户比 / 大户持仓比 / 主动买卖比 | REST `/futures/data/*` `period=5m&limit=1` | 同上 | 5m |
| 24h 涨跌 / 成交额 | WS `@ticker` 或 REST `/fapi/v1/ticker/24hr` | `_emit_price_meta` | 1s / 轮询 |
| K 线 | REST `/fapi/v1/klines` → 归档 → 实时流 → OKX → 现货 | `main.py:524` | 按需 |
| 现货基差 | `store.py:307` `_compute_basis` | 快照时派生 | 1s |
| TradFi 正股溢价 | `GET /api/premium`、`/api/premium-batch` | `app/premium.py` | 按需 |

### 5.2 尚未接入但官方提供

| 数据 | Binance 接口 | 历史范围 | 备注 |
|---|---|---|---|
| OI 历史 | `/futures/data/openInterestHist` | period ∈ {5m,15m,30m,1h,2h,4h,6h,12h,1d}，**仅最近 30 天**，limit ≤ 500 | 现有代码只取当前值，未取历史 |
| 强平事件 | WS `!forceOrder@arr` 或 `<sym>@forceOrder` | **无历史接口** | 单合约 1000ms 内最多 1 条快照，非全量 |
| 资金费率历史 | `/fapi/v1/fundingRate` | 分页可取多年 | 结算周期因合约而异 |
| 主动买卖量 | K 线第 9/10 列（taker buy base/quote） | 随 K 线 | **当前被前端与归档解析丢弃** |
| 逐笔主动方向 | `aggTrade.m`（buyer is maker） | 实时 | 当前被丢弃；需自行累计 |

### 5.3 其它市场

| 市场 | 可用 | 不可用 |
|---|---|---|
| OKX | K 线（12 列但 taker 列补 0，见 `okx_klines.py` `_parse_rows`） | taker 买卖量、OI、强平 |
| 腾讯（A 股） | OHLCV | 主动买卖、OI |
| Yahoo（美股/港股） | OHLCV | 主动买卖、OI、实时性差 |

> 关键结论：**CVD 在 OKX / 腾讯 / Yahoo 路径上必须标记为 Unsupported**，不能用涨跌颜色伪造。

---

## 六、Q5 需要本地长期采集的数据

| 数据 | 原因 | 存储建议 |
|---|---|---|
| OI 历史 | 官方仅 30 天，且只提供 5m 起的最小粒度 | SQLite，按 (symbol, ts) 5m 粒度，保留 90 天 |
| 强平事件 | 无历史接口，只能从本地开始积累 | SQLite 追加表，永久保留，带 `coverage_start` |
| 资金费率历史 | 便于回看与极值判断 | SQLite，按结算点存储 |
| CVD 逐笔累计 | 若要做 Session CVD 的精确版本 | 内存滚动 + 收盘落盘，不逐笔写库 |
| 指标计算结果 | **不建议**全量落盘 | 内存 LRU，参数变更即失效 |

原则：**只持久化难以重新获取的原始数据**，派生指标一律按需计算。

---

## 七、Q6 lightweight-charts 副图能力（兼容性分析）

当前版本 `4.2.3`。

| 能力 | v4.2.3 | v5.x |
|---|---|---|
| 原生 Pane（`addPane` / `panes()`） | **不支持** | 支持 |
| 多 priceScale 叠加 | 支持（当前成交量用法） | 支持 |
| scaleMargins 分区 | 支持 | 支持 |
| `addLineSeries` / `addHistogramSeries` | 支持 | **移除**，改为 `addSeries(LineSeries)` |
| 自定义 Primitive（区域绘制） | 支持（v4.1+） | 支持 |

### 三条可选路线

**路线 A：单 Chart + 多 priceScale + margins 分区（推荐先做）**

- 主图占 0–0.60，成交量 0.61–0.72，RSI 0.73–0.95，各用独立 priceScale。
- 优点：零升级风险、十字光标/时间轴天然同步、改动局限在 `Chart.tsx`。
- 缺点：副图高度不可拖拽、折叠需重算 margins、坐标轴标签会挤在右侧同一列（需隐藏非必要轴）。

**路线 B：多 Chart 实例 + timeScale 同步**

- 每个副图一个 `createChart`，用 `subscribeVisibleLogicalRangeChange` 双向同步。
- 优点：高度可自由拖拽、可折叠。
- 缺点：4 图 × 3 副图 = 16 个 canvas，内存与同步成本高；与 A0/A1 的性能目标冲突。

**路线 C：升级 v5 使用原生 Pane**

- 优点：架构最干净，长期最优。
- 缺点：`addLineSeries` 等 API 全量迁移，`Chart.tsx` 810 行需重写图表初始化；需重跑四图性能基线；Electron 打包需回归。

### 建议

I2 采用 **路线 A**（上限 2 个副图：成交量 + 1 个可切换的动量/衍生品面板），把「副图高度可拖拽」降级为「预设三档高度」。

同时单开一个 **I2-spike** 任务：在独立分支升级 v5 跑通四图渲染 + 性能对比，产出 go/no-go 结论后再决定是否迁移。**不在 I2 内擅自升级核心图表库。**

---

## 八、Q7 计算分工（Python vs TypeScript）

| 类别 | 放在哪 | 理由 |
|---|---|---|
| 可见图表的 SMA/EMA/RSI/ATR/VWAP/RVOL/Volume MA | **TS** | 数据已在浏览器内；调参要即时反馈，不能每次打后端 |
| BOS/CHoCH/FVG/Swing | **TS** | 纯 K 线派生，与图表视口强相关 |
| OI 序列、CVD、Liquidation、Funding 历史 | **Python** | 只有后端有数据源与采集能力 |
| 多标的 Indicator Snapshot（扫描用） | **Python** | 需要 255 标的 × 9 周期，前端不可能全量算 |
| 指标事件（EMA 交叉、RSI 背离等） | **Python**（扫描）+ **TS**（当前图即时提示） | 两侧都要，但事件定义必须同一份 JSON schema |

**防止双实现漂移**：建立 `tests/fixtures/indicator_golden.json`（固定 OHLCV + 期望输出），Python 与 TS 各有一组用例读同一份 fixture，CI 两边都跑。任一侧公式改动导致 fixture 失败即阻断。

---

## 九、Q8 如何不破坏 A0/A1 性能优化

已确认的现有约束（`docs/PERFORMANCE_OPTIMIZATION.md`）：

1. App 根组件不订阅 `ticks`；行级用 `useTick(key)` / `useWatchTick(key)`。
2. `ChartPanel` 为 `memo`，只比较 `item.key/symbol/label`、`interval`、`height` 等。
3. 列表虚拟滚动；排序用 `quoteClock` 低频时钟。
4. 图表用 `series.update()`，不重建实例。

指标引擎必须遵守：

| 约束 | 做法 |
|---|---|
| 不把指标塞进 `ticks` | 指标状态放独立的 `indicatorStore`，按 `chartId` 分片订阅 |
| 不新增 WS 连接 | 衍生品指标复用现有 `/ws` 快照的 `extra`，或走独立 REST 轮询 |
| 不为每个指标重复拉 K 线 | 一个 ChartPanel 一次 `fetchKlines`，所有指标共用同一 `Candle[]` |
| 不每次更新重算全历史 | 递归指标保存状态，未收盘 K 线用「已确认状态 + 临时值」 |
| 不阻塞事件循环 | Python 侧重计算放 `asyncio.to_thread`（沿用归档解析的做法） |
| 缓存有上限 | 指标实例缓存按 `chartId` 生命周期管理，切换标的即释放 |
| 计算优先级 | P0 可见图表 → P1 用户关注 → P2 扫描 → P3 历史回补（默认关） |

---

## 十、Q9 与现有 UI 计划的协调

- 指标入口挂在 **ChartPanel 工具栏**（与现有周期、币安入口同一行），不新增全局工具栏按钮。
- 指标选择器用现有弹层模式（参考 `ScannerModal.tsx`、`HealthDashboard.tsx`），复用 `.modal` 系列样式。
- 配置持久化复用 `web/src/storage.ts` 的 key 规范，新增 `finpulse_indicators_v1`、`finpulse_indicator_presets_v1`。
- 不改 `workspace.ts` 的布局结构；副图高度作为图表内部状态，不进入工作区配置。
- 四图监控模式默认只开 EMA9/21 + Volume（符合任务书要求），分析模式默认全套。

---

## 十一、Q10 阶段拆分、改动面与验收

| 阶段 | 主要改动文件 | 新增依赖 | 风险 | 验收 |
|---|---|---|---|---|
| I0 | `docs/INDICATOR_AUDIT.md`、`docs/INDICATOR_DESIGN.md` | 无 | 无 | 本文档 + 设计文档通过确认 |
| I1 | `app/indicators/*`、`tests/test_indicators_*.py`、`web/src/indicators/*` | 无（numpy 已在） | 公式口径不一致 | golden fixture 双侧通过；SMA/EMA/RSI/ATR/VWAP/RVOL 误差 < 1e-6 |
| I2 | `web/src/Chart.tsx`、新增 `IndicatorPanel.tsx`、`styles.css` | 无 | v4 副图布局限制 | 指标可增删改参；四图渲染不退化（对比 A1 基线） |
| I3 | `app/sources/binance_futures.py`、新增 `app/derivatives.py`、`app/storage.py` | 无 | 限频、强平数据不完整 | OI 多周期变化正确；CVD 口径标注；强平带覆盖率标记 |
| I4 | `app/indicators/structure.py`、`web/src/indicators/structure.ts` | 无 | 未来数据泄漏 | 逐根回放验证：历史信号不使用未来 K 线 |
| I5 | `app/indicators/events.py`、`GET /api/indicator-snapshot` | 无 | 事件风暴 | 去重 + 冷却生效；快照字段齐全 |
| I6 | 全量回归 | 无 | 跨平台差异 | pytest / tsc / build / Electron 实机 / 性能对比 |

**I1 之前必须先确认的三件事**（需你拍板）：

1. 副图方案选 A / B / C（建议 A）。
2. 指标默认集合是否按任务书执行（四图只 EMA + Volume）。
3. 是否接受「TS 渲染 + Python 快照」的双实现，并以 golden fixture 防漂移。

---

## 十二、已知缺口与风险清单

| 风险 | 影响 | 缓解 |
|---|---|---|
| OKX / 股票无 taker 买卖量 | CVD 在备用源上不可用 | Capability Registry 显式标记 Unsupported，UI 显示 N/A |
| 强平数据不完整 | 不能声称「全市场清算总额」 | 标注 `coverage_start` 与「仅统计本地观测到的强平」 |
| OI 最小粒度 5m | 1m 图上的 OI 变化只能是 5m 插值（禁止插值） | 1m 周期下 OI 面板标注「5m 原始粒度」 |
| v4 副图能力有限 | 副图高度不可拖拽 | 三档预设高度 + I2-spike 评估 v5 |
| 双实现漂移 | 前后端指标值不一致 | golden fixture 双侧 CI |
| 参数组合爆炸 | 缓存膨胀 | 缓存 key 含 params hash + 版本，LRU 上限 |
| SMA200 预热不足 | 新合约显示错误值 | 不足时返回 Insufficient Data，不伪造 |

---

## 十三、审核后修订（2026-12-02）

I0 有条件通过。以下为按审核意见对本文结论的修订，已同步进 `docs/INDICATOR_DESIGN.md`。

| 项 | 原结论 | 修订后 |
|---|---|---|
| 副图 | 建议方案 A | 长期目标 v5 原生 Pane；I1 不升级；I2 前独立 spike，通过用 C、否则用 A；**不采用 B** |
| 计算分工 | 建议 TS + Python 双实现 | **确认**双实现，并补：公式规范、参数 Schema、公式版本、数据口径、初始化、预热规则、缺失值、Golden Fixture；不依赖单一数据集 |
| 默认指标 | 四图 EMA+Volume | 四图 EMA9/21 + Volume MA20；单图全套；SMC 默认关闭；用户配置优先 |
| 旧均线 | 未明确 | 保留 MA5/10/20/60 → 迁移为 SMA5/10/20/60，新增「经典均线」预设，配置版本化迁移 |
| 状态机 | 伪代码含重复计算风险 | 重写为 confirmed / provisional / checkpoint 三态，见设计文档 §3 |
| 缓存 key | `symbol\|interval` 共享 | 完整身份 + 参数 + 版本 + 会话，见设计文档 §4 |
| Capability | 5 态 | 7 态（SUPPORTED / NOT_IMPLEMENTED / UNSUPPORTED / INSUFFICIENT / PARTIAL / STALE / ERROR） |
| CVD | I3 待定 | 优先 K 线第 9/10 列口径；三处截断必须修；OKX/股票标 UNSUPPORTED |
| 数据保留 | 90 天 | OI 5m 365 天、聚合长期、Funding 长期、强平原始 365 天、聚合长期、事件 365 天，均可配 |
| 事件时间 | 未定义 | 六个时间字段 + 确认时间不得回填，见设计文档 §9 |

### 13.1 需更正的两处原文

1. 原文 §八「Q7 计算分工」中「TS 渲染 + Python 快照」的表述保留，但补充：两侧必须共用 `docs/INDICATOR_FORMULAS.md` 与同一份 fixture，且 fixture 的期望值不得由待测实现生成。
2. 原文 §七「路线 C」措辞由「缺点：需重写初始化」升级为「必须先做 I2-spike 验证，未经确认不得合并」。

### 13.2 交易所能力复核（不得以"代码未接入"判定不支持）

| 数据 | Binance USD-M | OKX | 结论 |
|---|---|---|---|
| OI 当前值 | `/fapi/v1/openInterest` | 有（`/api/v5/public/open-interest`） | 两家均支持，项目只接了币安 |
| OI 历史 | `/futures/data/openInterestHist`（5m 起，30 天） | 有（`open-interest-history`） | 支持，I3 接入 |
| 强平 | WS `!forceOrder@arr`（无历史） | 有 `liquidation-orders`（需权限） | 币安支持，I3 接入 |
| 资金费率历史 | `/fapi/v1/fundingRate` | 有 | 支持 |
| K 线主动成交量 | 第 9/10 列 | **不提供** | 币安支持，OKX 标 UNSUPPORTED |
| TradFi 永续（`binance_us_perps`） | 与加密永续同一套 fapi 接口 | — | OI/Funding 可用；Liquidation 未验证，接入前需实测 |

### 13.3 结论

I1 按修订后的设计执行，已交付：7 类基础指标（SMA / EMA / RSI / ATR / Volume MA / VWAP / RVOL，另含 ATR%）、Python 与 TS 双实现、Golden Fixture、增量与修正测试、性能基准。详见 `docs/INDICATOR_I1_REPORT.md`。

