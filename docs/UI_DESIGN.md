# FinPulse UI/UX Design

状态：设计方案待确认。  
原则：保留 React 19 / TypeScript / Vite 7 / Zustand / Electron / lightweight-charts / lucide-react；不改后端协议与数据逻辑；优先复用现有组件和 CSS。

## 1. 设计方向

关键词：

- Bloomberg：信息密度、状态明确、键盘优先。
- TradingView：K 线交互、图表工具栏、深色图表面板。
- Linear：克制的暗色层级、细边框、精确间距。
- Koyfin：跨市场信息组织。
- Hyperliquid：实时数据的紧凑布局。

FinPulse 不做“炫技型”金融大屏，目标是：

```text
高密度 + 低噪声 + 快扫读 + 可长期盯盘
```

## 2. 信息架构

### 2.1 顶栏

固定高度 **38px**（`--density-topbar` 同步为 38px），从左到右：

```text
[脉冲标识] FinPulse | ● 在线 3/3 ⌄ | 本地 20:30:01 ⌄ | [交易] [提醒] [主题]
```

- **单一状态入口**：原 LIVE / 币安三源 / 行情源切换 / 健康徽章四组指示合并为一个状态按钮，状态分为 `在线 / 部分 / 离线 / 连接中` 四级，右侧附在线源计数。点击展开面板，内含币安三源与 OKX 备用的逐路状态（含延迟）、行情源模式切换、系统健康入口。
- **单时钟常驻**：只显示本地时间；悬停或键盘聚焦时展开本地 / 美东 / UTC 三时区面板。专注模式下整块隐藏。
- **操作带文字标签**：交易、提醒、主题三个按钮均为「图标 + 文字」，命中区不小于 26px，并保留 `aria-label`。提醒数用角标呈现。
- **响应式**：1024px 以下收起操作文字标签（保留图标与无障碍名称），760px 以下收起品牌文字与状态文字（保留标识与状态点）。只收文字不收功能，避免断点间布局跳动。
- 浮层支持点击外部与 `Esc` 关闭；`data-motion="off"` 时关闭箭头旋转与浮层位移过渡。
- 结构约束由 `web/scripts/test-topbar.cjs` 固化，防止回退到多组重复状态指示。

### 2.2 主工作区

提供两种模式：

**监控模式（Monitor）**

```text
┌──────────────────────── 2×2 Chart Grid ────────────────────────┬──────── Watch Sidebar ────────┐
│ Chart 1                                                        │ 收藏 / 全部 / TradFi           │
│ Chart 2                                                        │ 分组 / 搜索 / 批量              │
│ Chart 3                                                        │ 行情列表（虚拟滚动）            │
│ Chart 4                                                        │                               │
├────────────────────────────────────────────────────────────────┤ 实时资讯                       │
│ 状态条：最后更新 / 延迟 / 数据源 / 当前选中                      │                               │
└────────────────────────────────────────────────────────────────┴───────────────────────────────┘
```

**分析模式（Analysis）**

```text
┌──────────────────────── 主图（大） ────────────────────────────┬──── 右侧信息面板 ────┐
│ 单张大 K 线 + 指标工具栏                                         │ 行情列表 / 资讯 / 详情 │
├────────────────────────────────────────────────────────────────┤                       │
│ 底部：溢价历史 / 资金费率 / 相关标的（后续可接 ECharts）           │                       │
└────────────────────────────────────────────────────────────────┴───────────────────────┘
```

- 模式切换放工具栏，状态保存进工作区。
- 侧栏宽度支持拖动，范围约 320–520px。
- 1920×1080：四图区优先，侧栏 380px。
- 2560×1600：四图区可增大，侧栏 420–480px，字号不盲目放大。
- 高 DPI：CSS 像素布局 + lightweight-charts 自带 DPR 处理；图标使用 SVG。

## 3. Design Token

### 3.1 命名

保留现有变量作为别名，新增语义 token，避免一次性重写全部 CSS：

```css
--surface-canvas
--surface-panel
--surface-raised
--surface-hover
--surface-active

--border-subtle
--border-default
--border-strong
--focus-ring

--text-primary
--text-secondary
--text-tertiary
--text-inverse

--positive
--negative
--warning
--info
--accent
--accent-muted

--flash-up
--flash-down
--extreme-up
--extreme-down
```

兼容映射示例：

```css
--bg: var(--surface-canvas);
--panel: var(--surface-panel);
--line: var(--border-default);
--text: var(--text-primary);
--muted: var(--text-secondary);
--up-red: var(--positive);
--down-green: var(--negative);
```

### 3.2 主题

通过 `html[data-theme="..."]` 切换，第一版提供：

| 主题 | 画布 | 面板 | 边框 | 强调 | 备注 |
|---|---|---|---|---|---|
| `tradingview` | `#131722` | `#1e222d` | `#2a2e39` | `#2962ff` | **默认主题** |
| `hyperliquid` | `#0d171c` | `#131d21` | `#232d31` | `#50d2c1` | 保留当前风格 |
| `bloomberg` | `#000000` | `#111111` | `#2b2b2b` | `#ff9f0a` | 高对比、终端感 |
| `gruvbox` | `#282828` | `#3c3836` | `#504945` | `#fabd2f` | 暖色低蓝光 |
| `tokyo-night` | `#1a1b26` | `#24283b` | `#414868` | `#7aa2f7` | 冷色偏紫 |
| `catppuccin` | `#1e1e2e` | `#313244` | `#45475a` | `#cba6f7` | 柔和 |
| `nord` | `#2e3440` | `#3b4252` | `#4c566a` | `#88c0d0` | 冷灰 |
| `linear` | `#0f1014` | `#17181c` | `#26272b` | `#5e6ad2` | 最克制 |
| `light` | `#f9fdfc` | `#ffffff` | `#dce5e5` | `#22a293` | 浅色 |

红绿方向：

```css
html[data-updown="red-up"]  { /* 默认：红涨绿跌 */ }
html[data-updown="green-up"] { /* 自定义：绿涨红跌 */ }
```

所有 `.up/.down`、涨跌 pill、K 线颜色都只引用 token，不写死颜色。

### 3.3 字号、间距、圆角

字号统一使用 `tokens.css` 的 7 档 type scale，全部随 `--font-scale` 缩放。
组件不得再散写 `calc(Xpx * var(--font-scale))`。

| 令牌 | 基准值 | 用途 |
|---|---|---|
| `--text-2xs` | 9px | 最小辅助文字（来源、时间戳、指标图例），下限，不得再小 |
| `--text-xs` | 10px | 次级标签、列头 |
| `--text-sm` | 11px | 分组标题、次要正文 |
| `--text-md` | 12px | 界面正文基准 |
| `--text-lg` | 13px | 页面标题、合约名 |
| `--text-xl` | 15px | 价格、强调数值 |
| `--text-2xl` | 17px | 大号数值 |

- 数字/价格：等宽字体 + `tabular-nums`。
- 备注：LXGW WenKai，长文本自动缩小。
- 间距基数 4px：4 / 8 / 12 / 16 / 24。
- 圆角：2px（状态 pill）/ 4px（按钮、输入、菜单）/ 6px（面板、弹窗）。
- 边框：统一 1px；避免大阴影，弹窗和 toast 可用轻阴影。
- 不使用大面积毛玻璃；只在浮层使用轻 `backdrop-filter`，或完全不用。

### 3.4 可访问性（强制）

- 所有主题的 `--dim` / `--muted` / `--text-2` / `--status-ok` / `--status-error`
  在各自 `--panel` 背景上必须满足 WCAG AA **≥4.5:1**。
  CI 由 `web/scripts/test-contrast.cjs` 门禁校验，低于门槛直接失败。
- **状态色与涨跌色解耦**：连接状态、健康指示、告警一律用 `--status-*`，
  价格涨跌用 `--up-red` / `--down-green`（随 `data-updown` 翻转）。
  切换红涨/绿涨不得改变状态灯语义。
- 买卖按钮文字用 `--on-price`（深色），保证在所有主题涨跌色背景上 ≥4.5:1。
- hover-only 的操作（删除、交易、外链）必须在 `:focus-within` 时同样可见，
  点击热区不小于 24×24px（视觉尺寸可更小，用伪元素扩展命中区）。
- 删除/移除类 hover 色统一用 `--status-error`，禁止误用 `--status-ok` 或涨跌色。
- 表单输入聚焦不得 `outline: none`，必须保留 2px `--focus-ring` 焦点环。
- 弹层（modal / health / trading）复用统一基础样式，避免重复定义。
- 资讯来源名等长文本在窄栏允许省略，完整内容通过 `title` 暴露。
- `data-motion="off"` 必须同时关闭价格闪烁伪元素与 tooltip 动画。

## 4. 组件规范

### 按钮

- `primary`：主操作，实色 accent。
- `secondary`：细边框 + 面板背景。
- `ghost`：透明，hover 才出现背景。
- `icon`：固定 24–26px，必须有 tooltip。
- `danger`：红色边框/文字，不默认实色红底。

### 输入与搜索

- 高度 26–28px。
- 聚焦有 1px focus ring，不使用外发光。
- 搜索面板：最近搜索、市场过滤、键盘上下选择。

### Tabs

- 顶部/侧栏 tab 使用下划线或底部细线，不使用大胶囊。
- 选中态：文字 + 1px 底部 accent 线。
- 数量 badge 使用弱背景，不用高饱和色块。

### 状态

统一七类：

```text
LIVE    实时       绿色/强调色
POLL    轮询行情   blue/中性
DELAYED 延迟       amber
CLOSED  休市       muted
STALE   过期       orange
OFFLINE 断线       red
UNKNOWN 未知       dim
```

行内展示 `交易所时间 / 后端接收时间 / 前端接收时间 / 最后渲染时间`；轮询频率不得直接等同于行情延迟，无法确认延迟时标记 `UNKNOWN`。连接状态与行情实时性分开判断。

### 涨跌强调

默认分级（阈值写入配置，可按市场覆盖）：

```text
0–2%     普通颜色
2–4%     百分比加粗
4–7%     左侧色条 + 百分比弱背景
7–10%    增强百分比背景
>=10%    整行弱背景 + 百分比强调
```

不使用持续闪烁；价格变动用一次性 180–250ms 的轻微背景闪动，且只对可见行执行。

### Tooltip / 右键菜单

- 统一 Tooltip 组件，支持延迟出现、键盘可达。
- 右键菜单：打开图表、加入分组、设提醒、复制代码、在币安/TradingView 打开。
- 菜单项使用 4px 圆角、1px 边框、分组分隔线。

### 滚动条

- 不再全局隐藏。
- 桌面端显示 4–6px 细滚动条，hover 加深；触摸板仍可自然滚动。
- 列表虚拟化后滚动位置稳定。

## 5. 性能设计

### 5.1 状态订阅

目标：不再在 App 根组件订阅整个 `ticks`。

建议新增 selector：

```ts
useTick(key)             // 单标的
useTickField(key, field) // 单字段，必要时
useTicks(keys)           // 显式 key 集合
useWatchMeta()           // 自选结构
useSourceStatus()
```

- `WatchRow` 自己订阅 `ticks[key]`，父列表不再订阅全量 ticks。
- `Radar` 只订阅需要的聚合字段，或在 store 内计算派生行情摘要。
- `ChartPanel` 用 `memo` + 单标的 selector；`alerts` 按 key 过滤后再传入。
- Header/侧栏/新闻/图表彼此独立，避免一颗 tick 牵动整页。

### 5.2 虚拟滚动

- 自选、全部、TradFi、新闻列表使用虚拟滚动。
- 首选 `@tanstack/react-virtual`（体积小、无样式绑定）。
- 分组列表采用“分组头 + 虚拟行”的扁平化索引，避免嵌套滚动容器。
- 首批不建议引入 TanStack Table；当前行结构简单，自己维护排序/列宽更轻。

### 5.3 图表

**图卡头部（报价头）**分为三组，用 flex `order` 控制排布，不再把九类元素平铺进一个 `flex-wrap` 行：

| 组 | 内容 | 四图模式 | 单图模式 |
|---|---|---|---|
| `.qh-main`（order 1） | 合约名 + 周期 + 现价 + 24h 涨跌 | 第一行左侧 | 同一行左侧 |
| `.qh-meta`（order 3 / 单图 2） | 数据源 + 交易时段 + 正股溢价 | 第二行通栏 | 同一行跟随主信息 |
| `.qh-actions`（order 2 / 单图 3） | 指标 / 详情（币安合约或雪球个股外链） / 判读 | 第一行右侧 | 同一行右侧 |

- 报价头 padding `5px 8px`；`.qh-id .chart-sym` 限宽 150px 省略，避免长合约名挤走价格。
- `.chart-status` 强制 `flex-wrap: nowrap`，备注封顶 140px（单图 300px）；RVOL / ATR / Funding / Premium 四项标 `.chart-metric`，仅在单图模式展示，四图模式隐藏，防止二次折行。
- 全局工具栏、雷达条 padding 与图卡间距同步收紧，把垂直空间让给 K 线画布。
- 结构约束由 `web/scripts/test-chart-head.cjs` 固化。

- 保持 `series.update()`，不要因 tick 重建 chart。
- `ChartPanel` 做 memo，props 只保留 `key / interval / height / note` 等稳定值。
- 图表刷新与行情接收解耦：行情进 store，图表按 1s 或 rAF 批量消费。
- 十字线、Tooltip、备注编辑不触发整图重绘。

### 5.4 动效

- 禁止持续闪动/呼吸灯。
- 价格 flash 只对可见行，180–250ms。
- 列表重排使用短过渡或不做动画，优先稳定。
- 主题切换使用 CSS 变量即时切换，不做全屏遮罩动画。

## 6. 工作区与快捷键

### 工作区快照

保存到 `localStorage: finpulse_workspace_v1`（可兼容读取旧 tboard key）：

```json
{
  "mode": "monitor",
  "theme": "tradingview",
  "updown": "red-up",
  "sidebarWidth": 380,
  "chartKeys": ["BTCUSDT.PERP", ""],
  "interval": "15m",
  "activeChart": 0,
  "allView": "industry",
  "collapsed": {},
  "newsHeight": 220
}
```

后续可提供多工作区：`日内监控 / 财报事件 / 亚洲时段 / 复盘`。

### 快捷键

```text
/        聚焦搜索
1-4      切换当前图
F        专注模式
Ctrl+K   命令面板
Esc      关闭浮层/退出编辑
R        重置当前图缩放
```

## 7. 文件改造计划

不重写系统，按模块拆分：

```text
web/src/
├── App.tsx                     # 只保留壳和路由级布局
├── components/
│   ├── Header.tsx
│   ├── Toolbar.tsx
│   ├── ChartGrid.tsx
│   ├── WatchPanel.tsx
│   ├── WatchRow.tsx
│   ├── TradFiPanel.tsx
│   ├── LiveNewsPanel.tsx
│   ├── StatusPill.tsx
│   ├── Tooltip.tsx
│   ├── ContextMenu.tsx
│   └── ThemePicker.tsx
├── theme/
│   ├── tokens.css
│   └── themes.css
├── hooks/
│   ├── useTick.ts
│   ├── useVirtualRows.ts
│   └── useShortcuts.ts
└── workspace.ts
```

现有 `Chart.tsx` 保留，逐步拆出状态行、备注、图例；不换图表库。

依赖变化：

- 必选：`@tanstack/react-virtual`。
- 可选：`@tanstack/react-table`（以后做多列自定义行情表时）。
- 暂不引入：Dockview、React Grid Layout、ECharts、shadcn 全套、Tailwind。先用现有 CSS token 完成第一阶段。

## 8. 分阶段实施

已确认调整顺序：**先性能，后视觉**。

### A0：性能基线

- 在当前提交上用 `scripts/bench/a0_frontend.py` 记录 React commit、组件 render、DOM、长任务、滚动、构建产物和 1920×1080 / 2560×1600 截图。
- 使用 `scripts/bench/t0.py` 记录后端/浏览器 CPU、RSS/PSS、事件循环延迟、WS 送达延迟和首图/四图时间。
- 输出 `docs/PERFORMANCE_BASELINE.md`。
- 不修改业务逻辑。

### A1：行情性能

- App 根组件移除全量 `ticks` 订阅。
- 行情行按 key 使用精细 selector；Structural Sharing 保留未变化对象的引用。
- ChartPanel memo，传入稳定 props；继续使用 `series.update()`。
- 自选 / 全部 / TradFi / 资讯使用 `@tanstack/react-virtual`。
- 分组列表扁平化为“分组头 + 二级头 + 行情行”的虚拟索引。
- 行情更新与排序更新解耦：默认 4 秒推进排序时钟，可配置；交互时可冻结排序。
- 保留分组折叠、批量、搜索、滚动位置和全部行情数据。
- 输出 `docs/PERFORMANCE_OPTIMIZATION.md` 和前后对比。

### B：基础视觉系统

- 九套主题：TradingView（默认）、Hyperliquid、Bloomberg、Gruvbox、Tokyo Night、Catppuccin、Nord、Linear、Light。
- 语义 Token、按钮、输入、菜单、Tooltip、状态 pill、滚动条、focus ring。
- 红涨绿跌默认，可切换绿涨红跌；涨跌色与连接状态色独立。
- 分级波动强调。
- 验收：现有功能不变，主题覆盖列表、K 线、网格、资讯、弹窗、Tooltip、菜单和 Electron 窗口。

### C：工作区及布局

- 监控模式和分析模式。
- 侧栏尺寸、新闻高度、分组折叠、当前标的、周期、主题保存。
- 版本化 localStorage schema，兼容旧 TBoard 配置，不覆盖自选、提醒、分组、备注。
- 验收：1920×1080、2560×1600、高 DPI、恢复/切换。

### D：图表及资讯优化

- 图例、状态、备注、溢价信息统一。
- 资讯虚拟化、状态与时间统一。
- 可选溢价历史图仍不使用 ECharts（本轮依赖约束）。

### E：回归与性能验收

- `pytest -q`、`pnpm build`。
- 同场景 A0/A1/B/C 前后对比。
- 截图对比 1920×1080 和 2560×1600。
- 记录 CPU、RSS/PSS、React commit、render 次数、DOM、滚动 FPS、WS/UI 延迟、首图/四图时间。

## 9. 已确认决策

1. 默认主题：TradingView。
2. 保留 Hyperliquid 与 Light，最终九套主题。
3. 监控/分析模式放在性能与基础视觉之后。
4. 允许新增 `@tanstack/react-virtual`；不引入 Dockview / Grid Layout / ECharts / TanStack Table / Tailwind / shadcn 全套。
5. 4% 波动采用左侧色条 + 百分比 pill，并支持分级与市场阈值。
6. 工作区使用版本化 localStorage，暂不改后端数据库。
7. 默认红涨绿跌，可全局切换绿涨红跌。
8. 先执行 A0/A1，未完成验收前不进入 B。

## 10. A0/A1 观测指标

App、WatchRow、ChartPanel、GroupedList、LiveNews 的 render 次数；React commit；DOM 节点；长任务；滚动 FPS；全量快照变更对象数；K 线/提醒数据完整性。


## 2026-12-04 按钮与图标

图卡的指标、外链详情和判读共用一组工具。图卡内容区宽度不超过 450px 时只显示图标，文字名称提供给辅助技术，鼠标悬停可读提示。周期和日期范围沿用文字。指标显隐、移除、添加分别使用 Eye/EyeOff、X、Plus。旗标选中后填充，筛选项另有底线。资讯方向使用趋势线并保留中文。

界面组织参考 [TradingView Supercharts 操作说明](https://www.tradingview.com/support/solutions/43000746464-getting-started-with-supercharts/)。
