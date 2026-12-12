# 双主题迁移回放验证（2026-12-12）

范围仅为主题收敛，不是整体 UI 重构交付。使用既有真实行情录像（228 帧、40 秒），headless Chrome，1920×1080；单轮前后对照，不据此宣称统计显著性能提升。录制时间及测量时间取工具原始值，桌面系统日期存在差异，不能用于数据新鲜度结论。回放未命中接口数为 0。

| 指标 | 改前 | 双主题 |
|---|---:|---:|
| 首图 canvas（ms） | 850 | 774 |
| FCP（ms） | 292 | 280 |
| 稳态 CPU task（s） | 1.293 | 1.251 |
| JS heap（MB） | 69.7 | 72.6 |
| 帧率 | 60 | 60 |
| 长任务 | 0 | 0 |

两次稳态均收到 10 个 snapshot；App 3、ChartPanel 234、WatchRow 64 次渲染相同。拖动仍使 App 渲染 61 次，布局往返测得 5 次 K 线请求；不满足后续工作区无额外请求的验收目标，需单独排查，不能把这次主题迁移当作已解决布局生命周期。

截图目录：`docs/shots/ui-refactor/two-theme/`，明暗各 1920×1080、2560×1600，暗色另有 1280×800 / DPR 2。历史 before 目录保留九主题证据。本次人工查看明色 1080p 图，四图与报价列正常显示；尚未逐图测量截断与交互。

复现：`cd web && node scripts/ui-harness.cjs shots --label two-theme`，然后 `node scripts/ui-harness.cjs perf --label two-theme`。原始 JSON 位于被忽略的 `build/ui-perf/`，录像不提交。Electron、Wayland、多显示器与 Windows 11 未验证。

## 2026-12-12 布局切换 K 线请求修复

新增 `web/src/klineCache.ts`：按 `source/symbol/interval/limit` 缓存 120 秒、上限 48 条；
ChartPanel 卸载后重挂直接复用历史，布局切换不再重新请求。

同一回放、同一 `ui-harness perf` 输入复测：

```text
layoutSwitch.klineRequests = 0（修复前 5）
layoutSwitch.renders.App = 3
layoutSwitch.renders.ChartPanel = 49
layoutSwitch.fps = 58.4
layoutSwitch.longTasks = 1（60ms）
```

缓存只复用历史响应；最新一根仍由 WebSocket 增量更新。未用缓存掩盖行情更新。

## 2026-12-12 UI Kit 第二入口

- 新增 `web/ui.html` + `web/src/ui-gallery.tsx`，由 Vite 独立入口构建为
  `dist/ui.html`；主入口不 import gallery，生产主包不加载展示代码。
- `/ui.html` 仅用于审查组件；后端提供只读静态路由（缺失时 503）。
- 新增 `web/scripts/test-ui-kit.cjs`，门禁组件清单、生产隔离、CSS token 和
  缺值格式化；`test:static` 共 153 项通过。
- gallery 浏览器实测：1440×1000 深色，14 个按钮，Tab/Select/Switch/Toast/
  Dialog/Popover 正常；截图 `docs/shots/ui-kit/gallery-dark-1440x1000.png`。
- 组件已建立第二入口，但尚未批量替换主界面现有控件；接入按页面逐项进行。

## 2026-12-12 复审 P1/P2 返工

### P1 · 缓存新鲜度

- 缓存策略改为 `shouldReuseHistory(history, retry, klineEpoch)`：只有首次历史加载
  和布局恢复读取；5 秒尾部、retry、补洞一律走 fresh fetch。
- 历史 TTL 120s 只用于布局恢复快照，不再服务尾部；retry/补洞成功响应写回缓存。
- 尾部成功响应会把最新 bar 合并进历史快照，避免布局恢复时旧历史触发补洞。
- 同根末根合并走 `preferLiveOverRest`：REST 请求开始后到达的 WS 末根优先，
  旧 REST 不覆盖新 WS。
- 新增 `test-kline-cache.cjs`（9 项）：假时钟 5s/119s、retry/补洞绕过、TTL/LRU、
  源身份、并发、取消、跨根合并、尾部回写。

### P2 · Gallery 字体与截图入口

- Gallery 改为加载 `styles.css` 生产基础样式；Chrome 实测
  `--font-scale=1`、`--ui` 为 Inter 字体栈，首个按钮 `font-size: 10px`，
  `font-family` 与终端一致。
- `ui-harness gallery` 改用 `/ui.html`，等待 `.gallery` 根节点，断言
  `html[data-theme]`、`--font-scale`、`--ui`、按钮字号，并捕获 pageerror。
- 明暗截图：`docs/shots/ui-refactor/ui-refactor-two-theme/gallery-{dark,light}.png`。

### 布局生命周期复测（同一回放）

```text
klineHistoryRequests = 0   # 布局切换不重载历史
klineTailRequests    = 1   # 5 秒尾部轮询，属于独立新鲜度请求
klineRequests        = 1
```

不再把尾部轮询算作布局重建成本；历史请求为 0 才是本轮验收目标。

## 2026-12-12 复审第二轮：无 WS / 同根回退 / 换源恢复

- 无 WS：`liveNow?.receivedAt ?? 0`；首根 WS 未到时 REST 成功结果不再进入异常处理。
- 同根回退：历史响应应用 WS 后把 *有效* 末根写回缓存（不再保留原始 REST），
  并给缓存命中加 `cachedAt`；重挂时按快照时间判断 WS 是否更新。
- 换源/断流：无重叠或来源变化触发的 `refresh(true, true)` 使用 `force`，
  必须绕过缓存重新拉连续历史。
- 尾部缓存写回也改用已应用 WS 修正的 bars。
- `test-kline-cache.cjs` 增至 12 项：无 WS、cachedAt、force、有效缓存回写、
  TTL/LRU、并发/取消、跨根等。
- `ui-harness` 历史计数改为 `limit > 24`，年线 `limit=300` 计入历史，不再误归尾部。

复测：

```text
klineHistoryRequests = 0
klineTailRequests    = 1
```

## 2026-12-12 第三轮：行情来源隔离与原始行保真

- WS 消息携带 `source="binance-contract"`；前端 `liveKlines` key 变为
  `source|symbol|interval`。仅当 REST 来源是币安且标的是合约（futures/tradifi）
  才合并 WS；OKX 回退、Binance 现货、股票不读取合约 WS。
- `klineCache` 增加来源家族（binance/okx/tencent/yahoo）：
  - 尾部合并只更新实际响应来源匹配的档位，不再把 OKX 106 写进 Binance 20000 档；
  - 尾部来源变化即失效同标的/周期下其他来源的旧长度快照（含 20000 档）；
  - 历史换源写回时同样失效不同来源的旧长度快照；
  - 5000/20000 档切换后仍保留正确的来源标签。
- `candleToBar` 改为保留供应商原始行，只覆盖修正的 OHLCV；收盘时间、成交笔数、
  第 8/11 尾列不再变 0。
- 新增回归：来源家族/现货与合约映射、OKX 尾部不污染 Binance、换源失效旧快照、
  原始行 6/8/11 列保持；`test-kline-cache.cjs` 14 项通过。

复测仍为：

```text
klineHistoryRequests = 0
klineTailRequests    = 1
```

## 2026-12-12 第四轮：跨换源时刻的迟到“全部”响应

- “全部”请求不再先写缓存：使用 `fetchKlines` 原始响应，校验通过后才
  `rememberKlineHistory` 并更新图表。
- 每次请求记录开始时的 `feedSource`；响应返回时用 `sourceStillValid` 同时核对
  请求来源、响应来源与当前来源。请求期间已换源时，只接受当前来源家族的响应。
- 历史 loader 增加 `noWrite`：来源校验/WS 修正后再写缓存，避免迟到响应污染。
- 独立 Playwright 用例 `web/scripts/review-chart-source-race.cjs`：
  - 20000 根 Binance 响应暂缓；
  - 图表切 OKX 并显示 105；
  - 放行迟到响应后仍显示 OKX；
  - 20000 档读取为 okx-swap；
  - 5000 档继续命中 OKX 缓存。
- 复测：历史请求 0、尾部 1、回放未命中 0。

## 2026-12-12 设置页接入共享 UI Kit

- `SettingsModal` 改用 `ui/Dialog`、`Button`、`Segmented`、`Select`；主界面已 import
  `ui/ui.css`，不再只存在于 Gallery。
- 15 个设置行、2 个 Select、12 个 Segmented；Base UI 负责焦点陷阱、Esc、遮罩关闭。
- Chrome 实测明暗切换：主题 Select 从暗色切到明色，`html[data-theme]=light`，
  关闭后 dialog 数 0、无 pageerror；截图：
  `docs/shots/ui-kit/settings-dark-1920.png`、`settings-light-1920.png`。
- 新增静态门禁：设置页必须使用共享 Dialog/Button/Segmented/Select。

## 2026-12-12 布局生命周期断言

`ui-harness perf` 增加布局切换前后 canvas/节点断言：

```text
canvasBefore: active=true, total=28
canvasAfter:  active=true, total=28, sameNode=true
klineHistoryRequests=0
klineTailRequests=1
replayMisses=0
```

同一活动图在 4→1→4 后仍是同一个 canvas 节点；K 线历史不重复请求。
WS 连接由回放路由接管，未用该工具统计订阅数；WS 生命周期仍待单独断言。

### 迟到尾部的后续轮询

若被来源校验拒绝的是 5 秒尾部响应，必须继续安排下一轮轮询，否则换源后会停在
旧来源。已修复该提前 return 路径；独立 Playwright 用例的两种模式均通过：

```bash
node web/scripts/review-chart-source-race.cjs
node web/scripts/review-chart-source-race.cjs --delay-tail
```

覆盖：迟到 20000 根响应、延迟首条尾部、换源后恢复轮询与 OKX 105。

## 2026-12-12 主工具栏接入 Segmented

- 工作模式（监控/分析/热力）、多图布局、四图联动周期改用共享 `Segmented`。
- 保留原有 `workspace-mode`、`layout-presets`、`toolbar-periods` 类名，布局脚本和
  静态门禁继续可用。
- 1920×1080 实测：工作模式 3 项、布局 5 项、周期 9 项，页面无横向溢出，
  无 pageerror；截图 `docs/shots/ui-kit/toolbar-segmented-1920.png`。

## 2026-12-12 UI Kit 继续接入：Toast / Price / Menu

- App 根部挂 `UiProvider`；Chart 导出 PNG 成功/失败改用共享 Toast。
- Chart 图头主价格与涨跌幅分别改用 `Price` / `ChangePercent`；缺失值保持「—」，
  涨跌色仍由 market.css 的 `--positive/--negative` 控制。
- 工具栏新增共享 `Menu` 的「布局」菜单：
  - 四图监控
  - 单图
  - 研究 / 分析
  - 热力总览
  - 恢复默认布局（工作区尺寸、布局、专注、联动复位）
- 实测：布局菜单 5 项，点击“单图”后可见 chart slot 从 4 变 1；Toast 点击截图按钮
  显示“图表已导出”；无 pageerror。

## 2026-12-12 Data Studio：Table / ECharts 按需接入

- 新增 `DataStudio`，由 `React.lazy` 从顶栏「数据表」按需加载；主包不静态 import。
- TanStack Table 列定义在模块级固定，行数据约 4 秒随 quoteClock 刷新。
- ECharts 使用 `echarts/core` 模块化引入 Bar/Grid/Tooltip/CanvasRenderer；实例只
  init 一次，tick 只 `setOption` 更新 series data；ResizeObserver + rAF 节流 resize，
  卸载 `dispose`。
- 缺行情时显示「暂无自选行情」，不伪造 0。
- 构建产物：`DataStudio-*.js` 独立 lazy chunk（约 509 kB / gzip 167 kB），
  主入口不包含 Table/ECharts。
- 浏览器实测：表格 12 行/页、ECharts 1 canvas、关闭重开 canvas 仍为 1、无 pageerror；
  截图 `docs/shots/ui-kit/datastudio-1920.png`。

## 2026-12-12 顶栏工具 Menu

- 扫描器 / Google 日历 / 数据表 / 设置收进共享 `Menu`（触发器「更多」）。
- 实测菜单 4 项；点击「设置」打开共享 Dialog，标题“设置”，无 pageerror。
- 保留“Google 日历”等可检索文案，原有静态测试仍通过。

## 2026-12-12 Chart 菜单与页面 Select 继续收敛

- Chart「指标」面板改为共享 Menu：
  - 指标覆盖线/副图可见性为 check 项
  - 添加/管理指标、对数坐标、全部历史
  - 选中状态与原有 `indicatorConfig` 完全一致
- Chart 右键 OMS 菜单改为受控共享 Menu：1px 固定定位 trigger，Base UI 负责
  外点/Esc 关闭；移除了自定义 `pointerdown` 关闭监听（避免点击菜单项先被关闭）。
- AlertModal 的 4 个原生 `<select>` 改为共享 Select。
- KlineHealthModal 周期筛选改为共享 Select。
- 静态门禁：Chart 不得再出现 `chart-indicators` / `chart-oms-menu`；两个页面
  不得再使用原生 `<select>`。
