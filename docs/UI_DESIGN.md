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

建议高度 38–40px，从左到右：

```text
FinPulse | LIVE/数据状态 | 行情源 | 全局搜索 | 当前工作区 | 时钟 | 提醒 | 设置 | 主题
```

- 行情源状态用统一状态 pill：`实时 / 延迟 / 休市 / 离线`。
- 保留 Binance 三路状态和 OKX 切换，但收进“数据源”popover。
- 搜索框支持 `/` 聚焦，`Esc` 关闭。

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
| `tradingview` | `#131722` | `#1e222d` | `#2a2e39` | `#2962ff` | 默认候选 |
| `bloomberg` | `#000000` | `#111111` | `#2b2b2b` | `#ff9f0a` | 高对比、终端感 |
| `gruvbox` | `#282828` | `#3c3836` | `#504945` | `#fabd2f` | 暖色低蓝光 |
| `tokyo-night` | `#1a1b26` | `#24283b` | `#414868` | `#7aa2f7` | 冷色偏紫 |
| `catppuccin` | `#1e1e2e` | `#313244` | `#45475a` | `#cba6f7` | 柔和 |
| `nord` | `#2e3440` | `#3b4252` | `#4c566a` | `#88c0d0` | 冷灰 |
| `linear` | `#0f1014` | `#17181c` | `#26272b` | `#5e6ad2` | 最克制 |

红绿方向：

```css
html[data-updown="red-up"]  { /* 默认：红涨绿跌 */ }
html[data-updown="green-up"] { /* 自定义：绿涨红跌 */ }
```

所有 `.up/.down`、涨跌 pill、K 线颜色都只引用 token，不写死颜色。

### 3.3 字号、间距、圆角

- 界面正文：11–12px。
- 数字/价格：11–15px，等宽字体 + `tabular-nums`。
- 分组标题：10–11px。
- 页面标题/合约名：13–14px。
- 备注：LXGW WenKai，12px，长文本自动缩小。
- 间距基数 4px：4 / 8 / 12 / 16 / 24。
- 圆角：2px（状态 pill）/ 4px（按钮、输入、菜单）/ 6px（面板、弹窗）。
- 边框：统一 1px；避免大阴影，弹窗和 toast 可用轻阴影。
- 不使用大面积毛玻璃；只在浮层使用轻 `backdrop-filter`，或完全不用。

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

统一四类：

```text
LIVE    实时      绿色/强调色
DELAYED 延迟      amber
CLOSED  休市      muted
OFFLINE 断线      red
```

行内展示 `最后更新`、`数据源`、`延迟秒数`，悬浮显示完整信息。

### 涨跌强调

- 普通涨跌只使用颜色。
- `abs(change) >= 4%` 增加：
  - 左侧 2px 色条，或
  - 百分比 pill 的弱背景 + 加粗。
- 不使用持续闪烁；价格变动用一次性 180–250ms 的轻微背景闪动，且只对可见行执行。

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

### 阶段 A：基础视觉系统

- 新增语义 token 和主题文件。
- 统一按钮、输入、菜单、Tooltip、状态 pill、滚动条、focus ring。
- 红绿方向切换、4% 强调。
- 验收：现有功能不变，视觉一致，构建通过。

### 阶段 B：壳与布局

- 拆分 Header/Toolbar/ChartGrid/WatchPanel。
- 增加监控/分析模式。
- 侧栏可拖动、工作区保存/恢复。
- 验收：1920×1080、2560×1600 下无溢出，布局可恢复。

### 阶段 C：行情性能

- 移除 App 全量 ticks 订阅。
- 行组件按 key 订阅。
- 虚拟滚动、分组扁平索引。
- ChartPanel memo。
- 验收：单标的更新不触发全页 commit；滚动 295 行保持流畅。

### 阶段 D：图表与资讯

- 图例、状态、备注、溢价信息统一。
- 资讯列表虚拟化、状态与时间统一。
- 可选：溢价历史图。

### 阶段 E：回归与复测

- `pytest -q`、`pnpm build`。
- `scripts/bench/t0.py` 改造前后同场景对比。
- 记录 CPU、RSS/PSS、事件循环延迟、WS 送达延迟、首图/四图时间。
- 截图对比 1920×1080 与 2560×1600。

## 9. 待确认

1. 默认主题选 `tradingview` 还是保留当前 Hyperliquid 风格？
2. 监控/分析双模式是否作为第一阶段必须项？
3. 是否接受新增 `@tanstack/react-virtual` 一个小依赖？
4. 4% 异常波动强调采用“左侧色条 + 百分比 pill”还是只加粗百分比？
5. 工作区先存 localStorage，还是后续写入后端 SQLite？
6. 红绿方向默认保持红涨绿跌，还是按用户习惯默认绿涨红跌？

确认以上 1–6 后，按阶段 A 开始实施。
