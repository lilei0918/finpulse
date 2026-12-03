# OpenBar 可借鉴点评估（面向 FinPulse）

评估对象：[margbug01/OpenBar](https://github.com/margbug01/OpenBar)（MIT，Go + MyGo 原生桌面，v0.12.11）
评估日期：2026-12-04
结论先行：**OpenBar 的代码不能直接搬进 FinPulse**（Go/MyGo vs React/FastAPI），但它的**图表交互、信息层级、几处数据逻辑**很值得抄作业。FinPulse 的数据底座（本地 K 线、跨市场、指标双实现、告警、模拟交易）比 OpenBar 强；短板集中在**图表操作层**：画图、回放、图例、区间预设、多布局。

---

## 1. 最值得整合（P0，低风险快赢）

| # | OpenBar 能力 | FinPulse 现状 | 整合方式 | 预估 |
|---|---|---|---|---|
| 1 | 顶部 **内联指标图例**（每根线名 + 当前值，副图同款） | 只有 `指标` 菜单的 tooltip，图上无线名 | 在 chart 左上角加 HTML overlay：`EMA9 51,7xx  EMA21 52,0xx`，颜色跟随 series；`指标` 菜单的值直接复用 `indicatorValues` | 0.5 天 |
| 2 | 底部 **区间预设** `1D 5D 1M 3M 6M YTD 1Y All` | 只有「全部」按钮 | 用时间戳换算 `setVisibleLogicalRange`；YTD 取当年 1 月 1 日 | 0.5 天 |
| 3 | **图表设置** 分区（Scales / Canvas / Status line）：收盘倒计时、显示指标末值、高低点标签、日期格式 | 无图表级设置；只有全局设置 | 在设置弹层加「图表」分区，持久化到 `prefs.ts`；收盘倒计时用 interval 边界本地计算 | 1 天 |
| 4 | **K 线收盘倒计时** + 时间轴星期/时区 | 无倒计时；时间轴用本地时间 | 复用 `INTERVAL_MS` 与 `server_ts` 偏移，显示在状态栏 | 0.5 天 |
| 5 | **更多周期**（30m/2h/6h/12h/3d 已在 OpenBar 菜单） | 后端 `KL_INTERVALS` 已支持，前端 `INTERVALS` 漏了 30m/2h/6h/12h/3d | 只改 `Chart.tsx` 的 `INTERVALS` + `INTERVAL_LABEL`，无需后端 | 0.2 天 |
| 6 | 自选 **5 色旗标 + 过滤** | 有分组/收藏，无颜色旗标 | 在 `types`/store 加 `flag?: 0..5`，localStorage 持久化；列表头加过滤点 | 1 天 |
| 7 | **标的详情卡**（今开 / 24h 额 / 24h 量，贴在自选底部） | 头部有价格/涨跌，「详情」才有量/OI/费率 | 复用 `tick.extra`，在自选栏底部加可折叠卡 | 0.5 天 |
| 8 | 图表 **2× PNG 截图** | 无 | `chart.takeScreenshot()` + canvas 2x；Electron 可另存 | 0.5 天 |
| 9 | 全局 **UI 缩放**（⌘= / ⌘- / ⌘0） | 有 `--font-scale` 设置，无快捷键 | 加快捷键改 `fontScale`，与现有设置共用 | 0.2 天 |

> 第 5 条是当前最明显的“已有能力没暴露”：`app/main.py` 的 `KL_INTERVALS` 与 `INTERVAL_MS` 都包含 30m/2h/6h/12h/3d，但前端下拉只有 11 个周期。

---

## 2. 值得做，但需要专门排期（P1）

### 2.1 画图工具 + 风险收益尺（最高价值）

OpenBar 的左侧绘图栏、趋势线/水平线/矩形/斐波那契、Shift 测量尺、长/短仓 R:R 工具（TP/SL 标签、R:R、账户权益与风险 % 计算）是 FinPulse 目前完全缺失的能力，而且**能和现有模拟交易直接联动**：用 `paperAccount.equity` + 风险百分比算出数量、止损/止盈价。

落地建议（按增量做，不要一次全上）：

1. 水平线/垂直线：用 `series.createPriceLine`（已有报警线经验）。
2. 测量尺（Shift+拖拽）：HTML overlay 显示 Δ价格、根数、时长、成交量；纯前端。
3. 趋势线/矩形/斐波那契：lightweight-charts v4 无原生绘图，需要 canvas overlay + 坐标换算（`timeToCoordinate`/`priceToCoordinate`），按 (symbol, interval) 存 localStorage。
4. R:R 工具：在 3 之后接 `TradingDock` 的权益/风险设置，输出数量与 TP/SL；不自动下单。

预估：测量尺 0.5 天；水平/垂直 0.5 天；趋势线/矩形 2–3 天；斐波那契 1–2 天；R:R 1–2 天。

### 2.2 K 线回放（Bar Replay）

OpenBar 的“截断历史 + 播放/单步 + 未来 K 线缓冲但不污染回放”逻辑很适合 FinPulse：

- FinPulse 已把 5000 根 K 线放在 `candleListRef`，回放可以**纯前端切片**：`visible = candles.slice(0, cursor)`，指标用切片重算，逐根前进。
- 回放期间暂停告警/模拟交易撮合（避免误触发）；退出后恢复真实末根。
- 与指标引擎的 `apply_correction`/checkpoint 机制不冲突，但需要每次切片重建 layer 数据（5000 根重算约几十 ms）。

预估：1.5–2 天（含 UI 控制条与快捷键）。

### 2.3 多布局与十字线同步

OpenBar 41 种布局、2–8 图、十字线/时间/周期同步。FinPulse 目前固定 4 槽 + 单图/四图。

- 先做 **2×3 / 1×3 / 3×1** 三种（槽位从 4 扩到 6）需要改 `App.tsx` 的 `chartKeys/slotPeriods/activeChart` 固定长度、`workspace` 持久化与 `ChartPanel` 的 `slot` 类型。
- 十字线同步：`chart.subscribeCrosshairMove` + 其它图 `setCrosshairPosition`（v4.2 支持）；周期同步已有。

预估：6 图 2 天；十字线同步 1 天；8 图与命名布局再加 2 天。

### 2.4 指标库升级

OpenBar 的指标弹层有搜索、分类、`1 added`、模板、Pine 导入。FinPulse 的 `IndicatorPicker` 已有预设/参数编辑，但缺：

- 搜索与分类（均线/通道/震荡/波动/成交量/SMC）；
- “已添加”状态与一键添加；
- 指标模板（把当前图配置存为命名模板，跨标的复用）。

Pine Script **不建议**整合：FinPulse 的公式唯一来源是 `docs/INDICATOR_FORMULAS.md`，双实现（Python/TS）已一致；引入 Pine 解析器会绕开版本/缓存/状态机约束，成本远大于收益。

预估：搜索/分类 0.5 天；模板 1 天。

### 2.5 会话与数据源逻辑（后端）

- **A/HK 双源 failover**：OpenBar 用东方财富主源 + 腾讯备用，host 级冷却。FinPulse 目前 A 股/港股只走腾讯（`stock_cn.py`），可加 Eastmoney 主源、腾讯兜底，显著降低单源限频/断供风险。
- **ETH/RTH 会话**：OpenBar 对 CME 期货切换常规/延长时段。FinPulse 的 TradFi 永续是 24/7，但可给美股正股/ETF 加 RTH 阴影与 `session VWAP`，与现有 `MARKET_SESSIONS` 复用。
- **自定义周期聚合**（6m/90m/2D）：OpenBar 从最长可整除的基础周期合成。FinPulse 已有 `aggregate_rows` 与 `period_start`，可把任意周期作为后端聚合参数，前端支持输入。

预估：Eastmoney 3–4 天（含测试）；RTH 阴影 1 天；自定义周期 2–3 天（后端 + 缓存 key + 测试）。

---

## 3. 不建议整合

| OpenBar 特性 | 原因 |
|---|---|
| Go + MyGo / 原生二进制 / 5.5MB 包体 | 技术栈完全不同；FinPulse 的 React/Electron 已定型，重写不现实 |
| Pine Script v5/v6 引擎 | 与 FinPulse 双实现指标体系冲突，且无策略回测需求；维护成本极高 |
| 41 种布局 / 8 图 | FinPulse 固定 4 槽是性能与状态设计的一部分；先做 6 图即可，8 图收益低 |
| 自更新（Ed25519 delta） | FinPulse 是本地源码 + systemd，无发布通道需求 |
| CME/中国期货/外汇等新市场 | 数据源、合约规则、交易日历都是新工程；与当前“加密 + TradFi 股票”定位不符 |
| 后台桌面告警 | FinPulse 已有后端告警 + 浏览器通知 + Telegram，重复 |
| 云端账号/同步 | FinPulse 明确定位本地只读/个人使用 |

---

## 4. 视觉/布局上可以直接借鉴的细节

1. **左 rail + 顶部工具条**：把绘图、指标、告警、回放做成图标 rail，图表区域更干净；FinPulse 可只在单图/分析模式显示左 rail。
2. **价格轴标签体系**：最新价、告警线、TP/SL 都用彩色小标签贴在轴上（FinPulse 已有最新价/告警虚线，可补 TP/SL 与“+ 添加告警”按钮）。
3. **副图内联标题**：`RSI 14 25.15`、`KDJ 9 3 3 K 19.46 D 15.65 J 27.08` 这种“参数 + 当前值”一行，替代 FinPulse 现在的空白副图顶部。
4. **底部信息带**：左侧区间预设、右侧时区/时钟；FinPulse 状态行已很满，可做成可折叠的第二行。
5. **设置弹层分区**（Symbol/Status line/Scales/Canvas/About）：FinPulse 设置目前偏全局，图表级设置可独立成“图表”页。
6. **紧凑但可读的密度**：OpenBar 用 10–12px 字体 + 细分隔线 + 半透明浮层；FinPulse 可以借鉴浮层（tooltip/legend）而不是改整体密度。

---

## 5. 建议实施顺序（FinPulse）

| 周 | 内容 | 产出 |
|---|---|---|
| W1 | 第 1 节 9 个 quick win（图例、区间预设、图表设置、倒计时、补 5 个周期、旗标、详情卡、截图、缩放） | 体验立刻接近 TradingView |
| W2 | 测量尺 + 水平/垂直线 + 指标库搜索/分类/模板 | 图表可操作性 |
| W3 | 趋势线/矩形/斐波那契 + R:R 工具（接模拟账户） | 分析闭环 |
| W4 | K 线回放 + 6 图布局 + 十字线同步 | 接近 OpenBar 的核心体验 |
| 后续 | Eastmoney failover、RTH 阴影、自定义周期、多日 intraday | 数据与专业度 |

> 许可证：OpenBar 为 MIT，可参考实现；但本项目建议**只借鉴交互与算法思路，不直接复制 Go 代码**，避免引入无法维护的跨语言依赖。

---

参考：[OpenBar README（功能/截图/快捷键）](https://github.com/margbug01/OpenBar)

---

## 6. 实施进度（2026-12-04）

P0 中除 **PNG 截图** 与 **全局 UI 缩放快捷键**（用户明确不导入）外，已全部落地：

| 项 | 状态 | 文件 |
|---|---|---|
| 图上内联指标图例 | ✅ | `web/src/Chart.tsx`、`styles.css` |
| 底部区间预设 1D/5D/1M/3M/6M/YTD/1Y/全部 | ✅ | `Chart.tsx` `chart-ranges` |
| 图表设置（图例/倒计时/区间/高低点/日期格式） | ✅ | `web/src/chartPrefs.ts`、`App.tsx` 设置弹层 |
| K 线收盘倒计时 | ✅ | `Chart.tsx` `CloseCountdown` |
| 周期补齐 30m/2h/6h/12h/3d（共 16 个） | ✅ | `Chart.tsx` `INTERVALS`、`prefs.ts` |
| 5 色旗标 + 过滤 | ✅ | `web/src/flags.ts`、`FlagButton.tsx` |
| 自选底部标的速览卡 | ✅ | `web/src/components/SymbolDetails.tsx` |
| PNG 截图 | ⏭ 按用户要求跳过 | — |
| UI 缩放快捷键 | ⏭ 按用户要求跳过 | — |

提交：`3395ccd`（七项快赢）+ 本轮补充（高低点/日期格式）。静态门禁新增 `web/scripts/test-quick-wins.cjs`，共 4 条断言。
