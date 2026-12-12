## c36ad6b 复审状态

异源 WS 过滤与供应商行保留复验通过。“全部”请求跨过来源切换时可将图表和缓存切回旧来源，见 REVIEW.md 顶部和仓库内浏览器复现。

## 64a1c88 复审状态

三条原始缓存路径完成复核。实际挂载发现异源 WS 进入当前图的缓存，不同历史长度也可被异源尾部覆盖。行情来源隔离需要修复，复现与验收见 REVIEW.md 和 TASKS.md 顶部。

## 10444f7 复审状态

Gallery 两项通过。缓存新鲜度需要修复，见 REVIEW.md 与 TASKS.md 顶部。

## 2026-12-12 · UI Kit 与布局缓存复审

已审查 1c9d124 / 2e6b6ee，结论需要修复：120 秒缓存覆盖尾部轮询及补洞路径；gallery 缺少生产字体/字号基础变量；gallery 截图命令入口及主题初始化不匹配。pytest 909 passed / 1 skipped，前端类型、静态、交易、指标及构建通过。返工输入见 TASKS.md 顶部，证据见 REVIEW.md。整体 UI 专项未验收。

## 2026-12-12 UI 组件升级专项

当前前端起点 HEAD 1bba5bd。最终主题要求为明、暗两套，已实施迁移与测试；其余 UI 组件、工作区与研究视图仍按 docs/TASKS.md 顶部继续，不将现有未提交组件视为完成。审查依据与验证结果见 docs/REVIEW.md。指标/采集/真实交易只读边界保持。

# 指标系统开发进度

## 2026-12-07 收藏页紧凑布局修订

三大期指名称与各自涨跌幅已成组居中，间距复核通过。

按反馈将三大期指收回为单行涨跌幅，个股列表由 48px 恢复为 34px。盘前盘后价格及涨跌幅分别对齐主报价各列，历史读数保留日期。

## 2026-12-07 收藏行情布局

收藏列表与常规尺寸卡片已区分主报价、扩展时段及合约溢折价；顶部展示道指、纳指、标普 500 期指的点位与涨跌幅。详见本轮 REVIEW.md。

## 默认监控页视觉交付

截至 161abea，日历重试修复已提交。普通桌面四图页尚未完成专项视觉改版，下一项由 DeepSeek 实现默认顶栏、图头、自选与资讯的层级调整。见 TASKS.md 顶部的截图对照与验收条件。

## 专业金融工作台 · bb71f96 复审

备注键盘操作与截断日历返工通过，Linux Chrome 正常重启后侧栏宽度恢复通过。日历配置保存失败后的重试操作需要修复，见 REVIEW.md 与 TASKS.md 顶部。

## 专业金融工作台 · 160d4a8 复审

凭证脱敏、报价列宽、日历缓存窗口及大文件解析心跳已复验。仍需修复备注按钮键盘激活与截断日历的错误状态，见 TASKS.md 与 REVIEW.md 顶部条目。

## 专业金融工作台 · b59ec00 复审

数字列、窄栏与只读日历已提交，结论为需要修复。下一项为日历凭证脱敏及 320px 扩展时段列修复，验收输入见 TASKS.md 和 REVIEW.md 顶部。分市场配色、资讯状态、四档分辨率、跨平台与长稳待验收。

## 2026-12-05 专业金融工作台专项

设计及执行单已就绪，详见 PLAN.md、TASKS.md 与 REVIEW.md 顶部同日条目。本专项下一项为 DeepSeek 记录四图基线并实施面板与行列调整；当前为设计交付阶段。

最后更新：2026-12-02 08:15
当前阶段：I6 最终回归与交付
工作模式：Autonomous Development Mode（见 `AGENTS.md`）

---

## 1. 总体目标

在只读终端内交付完整的指标系统：技术指标、成交量/波动率、永续资金面（OI/CVD/Liquidation/Funding/Premium）、SMC 市场结构、指标管理 UI、组合模板、多周期配置、Snapshot API 与 Event Engine，并保持 A0/A1 性能优化。

---

## 2. 任务板

| 状态 | 任务 | 说明 |
|---|---|---|
| ✅ | I0 源码审计与设计 | `docs/INDICATOR_AUDIT.md`、`docs/INDICATOR_DESIGN.md`（已按审核修订） |
| ✅ | I1 基础指标引擎 | SMA/EMA/RSI/ATR/VolumeMA/VWAP/RVOL 双实现 + fixture + 测试 |
| ✅ | I1 遗留修复 | 归档 taker 列截断、VWAP 交易日历与标准差带、RSI 兼容模式 UI 开关 |
| ⛔ | v5 spike | 环境无浏览器/Electron 截图，无法做可视化验证 → 保留 v4，采用方案 A（已记录） |
| ✅ | I2 指标 UI | 选择器、图例、副图、预设、持久化、参数编辑、多周期配置、结构指标覆盖、状态栏 |
| ✅ | I3 衍生品 | OI / Funding / Liquidation + SQLite 采集；CVD K 线口径双实现 |
| ✅ | I4 SMC | Swing / BOS / CHoCH / FVG（Python + TS，防未来数据） |
| ✅ | I5 Snapshot + Event | `/api/indicators/snapshot` 含 state/events、`/api/indicators/events`、事件去重与冷却 |
| ✅ | I6 回归与交付 | 性能回归、长稳、最终报告 `docs/INDICATOR_FINAL_REPORT.md` |

---

## 3. 已完成（可复用资产）

### Python `app/indicators/`
`types.py` / `base.py`（状态机）/ `trend.py` / `momentum.py` / `volatility.py` / `volume.py` / `vwap.py` / `registry.py` / `cache.py` / `engine.py`

### TypeScript `web/src/indicators/`
`types.ts` / `base.ts` / `compute/*` / `registry.ts` / `engine.ts` / `index.ts`

### 测试
- `tests/test_indicators_accuracy.py`（16）
- `tests/test_indicators_incremental.py`（26）
- `tests/test_indicators_engine.py`（9）
- `web/scripts/indicator-tests.cjs`（20，node:test）
- `tests/fixtures/indicator_golden.json`（10 组行情 / 130 序列）

### 脚本
`scripts/gen_indicator_fixture.py`、`scripts/indicator_bench.py`、`scripts/indicator_soak.py`、`web/scripts/dump-ts-series.cjs`

---

## 4. 关键决策记录

| 决策 | 结论 | 依据 |
|---|---|---|
| 副图方案 | 先 v5 spike；不通过则方案 A（单 Chart 分区，上限 2 副图） | v4 无原生 Pane；方案 B 多 Chart 成本高 |
| 计算分工 | 可见图表在 TS，快照/衍生品/事件在 Python | 调参即时性 vs 全市场覆盖 |
| 双实现一致性 | 共用 fixture，Python/TS 交叉校验（实测最大偏差 2.27e-13） | 防公式漂移 |
| RSI 横盘 | 取 50（TA-Lib 取 0），保留兼容模式开关 | 语义更合理，需显式声明 |
| 缓存 key | 完整身份 + 参数 + 版本 + 会话 | 防跨市场污染 |
| 数据保留 | OI 5m 365 天 / 聚合长期 / 强平原始 365 天 / 事件 365 天 | 容量可控 |

---

## 5. 当前阻塞

无。

---

## 6. 已知问题

| 问题 | 状态 |
|---|---|
| ~~归档解析截断 taker 列~~ | ✅ 已修复（保留 12 列，缺失补 None） |
| ~~前端 Candle 映射只取 0–5 列~~ | ✅ 已修复（带出 quoteVolume / takerBuyBase） |
| ~~VWAP `session` 模式无交易日历~~ | ✅ 已修复（内置 us/hk/cn/jp/tw/kr/crypto 日历） |
| ~~VWAP 标准差带未输出~~ | ✅ 已修复（输出 upper_1/2/3、lower_1/2/3） |
| ~~RSI 兼容模式 UI 开关~~ | ✅ 已修复（flatMode: finpulse/talib） |
| 无 TA-Lib | 不阻塞，用独立参考实现 |
| `/api/indicators/*` | ✅ 已实现 meta/series/snapshot/events |
| 指标 UI | ✅ 主图/副图/选择器/参数编辑/状态栏 已实现 |

---

## 7. 测试与性能基线

- `pytest -q` → 368 passed
- `tsc --noEmit` → 0 error
- `node --test web/scripts/indicator-tests.cjs` → 22 passed
- `vite build` → 成功（index.js 747.97 kB / gzip 223.99 kB）
- 批量 5000 根 × 8 指标：Python 29.3ms / TS 14.4ms
- 单根增量：Python 0.0147ms / TS 0.0233ms
- 四图 24 序列内存：Python 3.66MB / TS 0.58MB（保留序列）
- 60s 长稳：599 ticks，p50 0.060ms，p95 0.105ms，RSS +0.44MB

---

## 8. Git

| Commit | 内容 |
|---|---|
| `831a538` | docs: 外部功能候选 |
| `45ab397` | feat(indicators): I1 基础指标引擎 |
| `77ea290` | docs(indicators): I0 修订 |

---

## 9. 下一项任务

1. v5 spike 环境具备后，评估 lightweight-charts 5.x 多副图方案。
2. 接入真实 OI / funding / liquidation 数据源并验证事件触发。
3. Windows 11 / Electron 实机端到端性能测试。
4. 与 TA-Lib 做一次离线数值比对（依赖环境）。

## 10. 本轮新增

- 真实币安账户强制只读：`/api/real/*` 仅查询账户/持仓/订单，真实下单/撤单/平仓固定返回不可用；testnet 仅作模拟练习。
- 新增每张 K 线图的「判读」按钮与 `/api/indicators/judge`：一次汇总 1D / 4H / 1H / 15m / 3m / 1m 的 EMA/SMA/RSI/VWAP/RVOL/ATR/CVD/BOS/CHoCH/FVG 方向，并统计各周期与总体的做多/做空/中性指标数量；附 OI / Funding / Liquidation 资金面信息。
- 指标选择器补上 Swing High / Swing Low；CVD 能力判定修复：CVD 已从 `PLANNED` 移除，Binance 合约/现货返回 `SUPPORTED`；OKX/腾讯/Yahoo/股票返回 `UNSUPPORTED`，`registry_payload()` 不再重复输出 CVD。
- 指标选择器补上已实现的 **Swing High / Swing Low** 结构覆盖线。
- `app/indicators/cvd.py` + `web/src/indicators/compute/cvd.ts`：K 线口径 CVD（base/quote），缺失值 null。
- `app/indicators/events.py`：事件引擎 + cooldown + state 汇总；`main.py` snapshot 返回 state/events，新增 `/api/indicators/events`。
- `app/indicators/__init__.py` / `engine.py`：导出 EventEngine，修正指标 label（`vwap:day_utc`、`cvd:base`）。
- 前端：`config.ts` 支持多周期/模式独立 key + 旧 key 迁移；`IndicatorPicker.tsx` 支持参数编辑（周期/模式/颜色/输出线/市场日历/横盘模式）与结构指标添加；`chartIndicators.ts` 改用 registry CVD 实例，支持结构覆盖线渲染。
- 实测 snapshot：返回 EMA/RSI/VWAP/RVOL/BOS/CHoCH/FVG/CVD，触发 FVG_CREATED / LIQUIDATION_SPIKE 事件。
- VWAP：`session` 模式内置 us/hk/cn/jp/tw/kr/crypto 日历；输出 1σ/2σ/3σ 标准差带。
- RSI：`flatMode` UI 开关（finpulse=50 / talib=0）。
- 新增测试：`tests/test_indicators_vwap.py`、`web/scripts/indicator-tests.cjs` 扩展 VWAP 与 RSI 兼容模式用例。

## 2026-12-04 联合审查

本次实测后端 451 项通过，前端指标 fixture 与生产构建通过。指标测试已加入 CI；系统时段、图卡市场身份和 Windows 端到端验收见 TASKS.md 最新执行单，证据见 REVIEW.md。

## 2026-12-04 工作区界面改进

工作区界面与交互改进通过 Chromium 验收。图表、列表过滤与行情源选择验收见 REVIEW.md 本日记录；前后端回归通过。

## 2026-12-04 按钮与图标

指标管理、图卡工具栏与其他终端按钮完成视觉统一，浏览器与回归验收见 REVIEW.md。

## 2026-12-05 扫描器热力图复审

提交 1daf54b 已复审，需要修复统计窗口、报价状态、市场筛选、隐藏页计算和说明文案。执行项见 TASKS.md 同日复审清单。

## 2026-12-05 热力图第二轮复审

cdd2d14 已通过常规回归。断流恢复后的 5m 样本、浏览器断线覆盖和收盘状态展示仍需修复。见 TASKS.md 与 REVIEW.md 对应提交记录。

## 2026-12-05 热力图第三轮复审

1eddd44 五分钟有效性和收盘计数通过，尚需处理重连时增量先于首个完整帧的缓存误计。复现和验收标准见同次 REVIEW.md、TASKS.md。

## 2026-12-05 扫描器热力图验收通过

3754b40 通过独立消息重放和项目回归。热力图本轮修复清单已关闭，详见 REVIEW.md 同提交记录。

## 2026-12-05 下一批看盘功能

热力图已通过验收。下一项为扫描器正股与永续对照卡，随后是置顶自选近五分钟迷你走势；两项待 DeepSeek 实现，方案及验收样例见 PLAN.md、TASKS.md 同日条目。

## 2026-12-05 对照卡与迷你走势复审

52511ac、454a4b3、fcc094f 已复审，两项需要修复。涉及报价单位/时间、预热与布局、断线分段与采样开销。验收输入记录在 REVIEW.md 和 TASKS.md 对应条目。

## 对照卡与迷你走势修复验收

对照卡通过。迷你走势仍需处理同一采样间隔内断线重连与空历史引用。新增板块的分类及主题取色需修复。复现和回归见 REVIEW.md 的 f9c9861 与 1ae5309 独立复审。

## 2026-12-05 热力图与置顶迷你走势通过

7af8563 的复审通过。复验连接状态监听、断线后的分段及 CAT 板块归类。全量回归和构建通过，详见 REVIEW.md。

## 2026-12-12 UI 复审返工（DeepSeek）

- P1 修复 `klineCache`：仅布局恢复复用历史；5 秒尾部、retry、补洞走 fresh；
  尾部合并进历史快照；WS 末根优先于旧 REST。新增 9 项假时钟/并发/取消/新鲜度测试。
- P2 Gallery 加载 `styles.css` 生产基础样式；Chrome 实测 10px Inter、`--font-scale=1`。
- P2 `ui-harness gallery` 改 `/ui.html`，等待 `.gallery`，断言主题/字体并捕获 pageerror；
  明暗截图已重生成。
- 证据：`layoutSwitch.klineHistoryRequests=0`、`klineTailRequests=1`；后端 910 passed，
  test:static 154、test:trading 66、指标测试与生产构建通过。

## 2026-12-12 UI 复审第二轮 P1

- 修复无 WS 首柱时尾部刷新访问 `liveNow.receivedAt`；同根 WS 更新后的有效
  历史写回缓存，并以 `cachedAt` 判断重挂；换源/断流恢复使用 `force` 绕过缓存。
- 缓存测试 12 项；年线 `limit=300` 归为历史计数。复测 `klineHistoryRequests=0`。

## 2026-12-12 UI 复审第三轮：来源隔离

- WS 消息与前端 liveKline 增加来源身份；仅 Binance 合约标的合并 WS，
  OKX 回退/现货不串源。
- 缓存尾部合并按来源家族过滤，换源失效同标的不同长度旧快照；
  5000/20000 档不再互相写入。
- `candleToBar` 保留供应商原始行，只替换 OHLCV；原始收盘时间/成交笔数/尾列保持。
- 缓存回归 14 项；布局历史 0 / 尾部 1；后端 910 passed。

## 2026-12-12 UI 复审第四轮：迟到“全部”响应

- 全部历史请求改为先取原始响应，`sourceStillValid` 校验请求/响应/当前来源后
  才写缓存和更新图表；loader 支持 noWrite 延迟写入。
- 独立 Playwright 竞态用例通过：OKX 105 不被迟到 Binance 20000 响应覆盖，
  5000 档继续命中 OKX 缓存。布局历史 0 / 尾部 1，后端 910 passed。

## 2026-12-12 UI Kit 主界面接入：设置页

- SettingsModal 从自定义 modal 改为共享 Dialog/Button/Segmented/Select；
  ui.css 进入生产主入口，设置页不再是 UI Kit 孤岛。
- 15 行设置、2 个 Select、12 个 Segmented；明暗切换、关闭、无 pageerror 已实测；
  截图 docs/shots/ui-kit/settings-{dark,light}-1920.png。

## 2026-12-12 布局 canvas 生命周期

- ui-harness 增加布局前后 canvas 计数与同一节点断言；4→1→4 活动图
  `sameNode=true`，历史请求 0、尾部 1。WS 订阅数受回放路由接管，未据此声称。

## 2026-12-12 迟到尾部轮询

- 来源校验拒绝迟到尾部响应时不再提前 `return` 跳过后续定时轮询；
  换源后可恢复 5 秒尾部更新。source-race 基础与 `--delay-tail` 均通过。

## 2026-12-12 Binance 451 重连治理

- 根因：cryptofeed 启动请求 fapi exchangeInfo 返回 HTTP 451 地域限制，旧 supervisor
  每 15 秒重启，累计 275 次重连/6348 错误。
- 451 改为每 15 秒轻量 CCXT ticker 探测；真实 WS 消息立即清 legal；普通断线 5 秒巡检 + 5/10/20/40/60 退避；
  路由回切观察期 90s→30s；451 期间 ticker 不再撞 fapi。
- 新增 legal_blocked/退避测试；没有伪装成短断线或宣称已恢复。

## 2026-12-12 UI Kit 主界面接入：工具栏

- 工作模式、多图布局、四图联动周期改用共享 Segmented；保留原类名供布局脚本。
- 1920×1080 实测 3/5/9 项、无横向溢出、无 pageerror；截图 toolbar-segmented。

## 2026-12-12 UI Kit：Toast/Price/Menu/命名布局

- App 挂 UiProvider；Chart 图头价格/涨跌与导出 Toast 接入共享组件。
- 工具栏「布局」Menu 提供四图/单图/研究/热力/恢复默认；实测单图 slot=1。
- 1920 截图更新 toolbar-segmented；静态门禁覆盖组件 import 与预设名称。

## 2026-12-12 Data Studio（Table/ECharts 按需）

- `DataStudio` 通过 React.lazy 从「数据表」打开；TanStack Table 固定列定义，
  ECharts modular + 单实例 + rAF resize + dispose；独立 chunk 509 kB/gzip 167 kB。
- 实测表格 12 行、ECharts canvas 1、关闭/重开无 error；缺数据显示空状态。

## 2026-12-12 顶栏工具 Menu

- 扫描器/日历/数据表/设置改由共享 Menu 触发；实测 4 项、设置 Dialog 正常。

## 2026-12-12 Chart 菜单与 Select 收敛

- Chart 指标面板和右键 OMS 菜单改为共享 Menu；移除自定义 pointerdown 关闭监听。
- AlertModal 4 个 select、KlineHealthModal 周期筛选改为共享 Select。
- 前端静态 160、交易 72、后端 915；构建通过。
