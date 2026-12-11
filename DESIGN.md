# FINPULSE Design System

状态：生效中（2026-12）。
定位：桌面优先、专业级、高信息密度的跨市场行情与交易辅助终端。不是 SaaS 管理后台。

参考坐标：

- TradingView：图表布局、指标工具栏、深色图表面板。
- Bloomberg Terminal：信息密度、状态明确、键盘优先。
- Koyfin：跨市场信息组织。
- Linear：克制的暗色层级、细边框、精确间距。
- CoinGlass / Binance：实时数据的紧凑可视化与交易面板。

设计目标只有一句：

```text
高密度 + 低噪声 + 快扫读 + 可长期盯盘
```

---

## 1. 硬约束

1. 保留全部业务功能、数据来源、API、WebSocket、数据库与指标计算逻辑。
2. 不更换 React / TypeScript / Vite / Zustand / Electron / lightweight-charts / lucide-react。
3. 涨跌颜色语义不可被状态色复用；红涨绿跌与绿涨红跌都必须成立。
4. 禁止无意义渐变、玻璃拟态、大圆角、大面积留白、持续动画。
5. 所有颜色、字号、间距、圆角、阴影必须走 token；组件不得散写魔法值。
6. 静态门禁（`web/scripts/test-*.cjs`）与 `DESIGN.md` 不一致时，先改文档再改代码。

---

## 2. 颜色与层级

### 2.1 主题

九套主题由 `html[data-theme]` 切换，色值唯一来源是 `web/src/theme/themes.css`：

| 主题 | 画布 | 面板 | 强调 | 备注 |
|---|---|---|---|---|
| `tradingview` | `#131722` | `#1e222d` | `#2962ff` | **默认** |
| `dark` | `#131722` | `#1e222d` | `#2962ff` | 默认别名 |
| `hyperliquid` | `#0d171c` | `#131d21` | `#50d2c1` | 青绿终端 |
| `light` | `#f9fdfc` | `#ffffff` | `#22a293` | 浅色 |
| `bloomberg` | `#000000` | `#0c0c0c` | `#ff9f0a` | 高对比 |
| `gruvbox` | `#282828` | `#32302f` | `#fabd2f` | 暖色低蓝光 |
| `tokyo-night` | `#1a1b26` | `#24283b` | `#7aa2f7` | 冷紫 |
| `catppuccin` | `#1e1e2e` | `#313244` | `#cba6f7` | 柔和 |
| `nord` | `#2e3440` | `#3b4252` | `#88c0d0` | 冷灰 |
| `linear` | `#0f1014` | `#17181c` | `#5e6ad2` | 最克制 |

`styles.css` 的 `:root` 只作为脚本设置 `data-theme` 前的首屏兜底，必须与 `tradingview` 完全一致，避免色板闪烁。

### 2.2 表面层级

| Token | 用途 |
|---|---|
| `--bg` / `--bg-2` | 画布 / 画布下沉区（空图表、输入框底） |
| `--panel` | 一级面板：图卡、侧栏、列表、弹窗 |
| `--panel-2` | 二级表面：表头、工具条、行 hover、分组底 |
| `--panel-3` | 三级表面：按下、选中 hover、密集控件 |
| `--line` / `--line-2` / `--line-3` | 分割线 / 强边框 / hover 边框 |

规则：

- 静态面板只用 1px 边框区分层级，不用阴影。
- 阴影只给真正悬浮的层（popover / modal / toast）。
- 不使用 `backdrop-filter`。需要遮罩时用半透明纯色。
- 不使用装饰性渐变；唯一的例外是 K 线本身的涨跌色与用户自定义指标色。

### 2.3 语义色

```text
--positive / --negative   涨跌（随 data-updown 翻转）
--price-up / --price-down 各主题的涨跌原色
--status-ok / --status-warn / --status-error / --status-info  连接与健康状态
--accent                  品牌与选中态
--blue                    链接与信息
--amber                   警告、备注、延迟
--violet / --tangerine    分类标签
```

禁止：

- 用 `--success` / `--error` 表示涨跌。
- 用 `--up-red` / `--down-green` 表示在线/离线。
- 用高饱和色块铺大面积背景。

半透明一律写成 `color-mix(in srgb, var(--token) N%, transparent)`：

- 不再维护 `--accent-rgb` 之类的三元组，避免同一颜色出现两份可漂移的定义。
- 透明度只用 6% / 8% / 10% / 12% / 14% / 25% / 28% / 35% / 42% / 45% 这几档，不随手写小数。
- 门禁：`web/scripts/test-design-system.cjs` 禁止 `rgba(var(--*-rgb))` 与 `*-rgb:` 定义。

### 2.4 对比度

- `--dim` / `--muted` / `--text-2` / `--status-ok` / `--status-error` 在各自 `--panel` 上必须 ≥ 4.5:1。
- 买卖按钮文字统一 `--on-price`（深色），不得用白色。
- CI 门禁：`web/scripts/test-contrast.cjs`。

---

## 3. 字体与数字

### 3.1 字体栈

```css
--ui: "Inter", "Noto Sans CJK SC", "Noto Sans", "Source Han Sans SC", "Segoe UI", system-ui, sans-serif;
--mono: "JetBrains Mono", "Cascadia Mono", "SFMono-Regular", Consolas, monospace;
--font-note: "LXGW WenKai", var(--ui);
```

- 界面与正文：`--ui`。
- 价格、代码、时间、指标读数：`--mono`。
- 用户备注：`--font-note`，只用于备注，不用于界面。

### 3.2 字号

7 档，全部随 `--font-scale` 缩放，最小 **9px**，不得再小：

| Token | 基准 | 用途 |
|---|---|---|
| `--text-2xs` | 9px | 来源、时间戳、列头、指标图例 |
| `--text-xs` | 10px | 次级标签、紧凑表格数值 |
| `--text-sm` | 11px | 列表正文、分组标题 |
| `--text-md` | 12px | 界面正文基准 |
| `--text-lg` | 13px | 合约名、弹窗标题 |
| `--text-xl` | 15px | 价格、强调数值 |
| `--text-2xl` | 17px | 卡片大号价格 |
| `--text-3xl` | 24px | 标的身份条大字价格 |
| `--text-3xl` | 24px | 标的身份条大字价格 |

规则：

- 禁止 `font-size: 8px` / `8.5px` / 任意 `calc(Xpx * var(--font-scale))`。
- 行高：表格与列表 1.2–1.35；正文 1.45–1.6；标题 1.2。
- 字重只用 400 / 500 / 600 / 700 / 800；正文 400，标签 500，标题 600，强数值 700。

### 3.3 数字对齐

所有价格、涨跌幅、成交量、时间、指标值：

```css
font-variant-numeric: tabular-nums;
font-feature-settings: "tnum" 1, "lnum" 1;
```

- 右对齐，固定最小宽度（`min-width: Nch` 或 `minmax(…, …ch)`）。
- 价格跨整数位、涨跌跨零时不得推挤相邻列。
- 单位（USDT、%、ms）用次级色，数字用主色。

---

## 4. 间距、圆角、边框

### 4.1 间距

4px 基数，允许 2px / 6px 两个密集补充值：

```text
--space-0-5 2px    --space-1 4px    --space-1-5 6px
--space-2 8px      --space-3 12px   --space-4 16px   --space-5 24px
```

- 页面外边距 8px；模块间距 6–8px。
- 面板内边距 6–9px；表格行内边距 0 6px。
- 不出现 7px / 9px / 10px / 13px 这类非标间距（0.5px 边框除外）。

### 4.2 圆角

```text
--radius-xs 2px   标签、状态 pill
--radius-sm 4px   按钮、输入、菜单项
--radius-md 6px   面板、卡片、工具组
--radius-lg 8px   图卡、侧栏、弹窗、浮层
```

禁止 10px / 12px / 16px 大圆角；禁止胶囊化整个面板。

### 4.3 边框与阴影

- 边框统一 1px；强调边框最多 1px + 内阴影 1px。
- 选中态用 `--accent`，不再混用 `--blue`。
- 阴影只用 `--shadow-popover` / `--shadow-modal`。

---

## 5. 组件规范

### 5.1 按钮

| 类型 | 规格 |
|---|---|
| `primary` | 实色 `--accent`，文字 `--accent-on` |
| `secondary` | `--panel` + 1px `--line` |
| `ghost` | 透明，hover 才出现 `--panel-2` |
| `icon` | 26×26px，必须有 `aria-label` + tooltip |
| `danger` | `--status-error` 文字/边框，不默认实色红底 |

- 最小命中区 24×24px；视觉可更小，用伪元素扩展。
- 键盘焦点：2px `--focus-ring`，偏移 1px。
- 禁用：`opacity: .5`，`cursor: default`。

### 5.2 输入与搜索

- 高度 26–29px，圆角 `--radius-sm`。
- 聚焦保留 2px focus ring，不得 `outline: none`。
- 搜索面板宽度 `min(430px, calc(100vw - 24px))`，顶部对齐输入框下方 5px。

### 5.3 Tabs / Segmented

- 选中：文字 `--accent` + `--accent-soft` 背景，可选 1px accent 边框。
- 不使用高饱和大胶囊。
- 数量 badge 用 `--panel-2` 弱背景。

### 5.4 行情列表 / 数据表格

- 表头：9px、大写、`letter-spacing: .04em`、`--dim`，sticky。
- 行高：紧凑 26px；带 sparkline 34px；表头 25px。
- 列：星标 / logo / 代码 / 备注 / 价格 / 涨跌 / 操作；价格与涨跌固定轨道。
- hover：`--panel-2`；选中：`--accent` 12% 背景 + 2px 左侧 accent 锚点。
- 离线：`opacity: .82`，价格/涨跌转 `--dim`，不用灰滤镜整体糊掉。
- 删除/交易/外链等 hover-only 操作，在 `:focus-within` 同样可见。

### 5.5 卡片

- 最小高度 82px，内边距 7px 8px，圆角 `--radius-md`。
- 左侧 2px 分组色条，宽度固定，不随 hover 变化。
- 价格 `--text-2xl` 600；涨跌 `--text-xs` mono。
- 紧凑卡片隐藏副标题/标签/拖拽柄，只留代码、名称、价格、涨跌。
- 离线：`opacity: .82` + 读数转 `--dim`；休市：`opacity: .78`。二者都不加 `filter: grayscale()`，否则分组色条与状态点会一起失效。

### 5.6 K 线图卡

图头固定两行：

| 行 | 内容 |
|---|---|
| 第一行 `.qh-main` | 合约名 + 周期 + 现价 + 24h 涨跌；右侧 `.qh-actions` 指标/详情/判读 |
| 第二行 `.qh-sub` | 数据源 + 板块 + 正股溢价 + 备注 + 指标读数（RVOL/ATR/Funding/Premium） |

- 图头 padding `4px 8px 2px`，不使用彩色边框芯片。
- 四图模式隐藏 `.chart-metric` 与 `.archive-status`，避免二次折行。
- 状态行强制 `nowrap`，备注限宽 140px（单图 300px）。
- 选中图卡：1px `--accent` 边框 + 图头 7% accent 底，不使用渐变。
- 图表底部区间预设独立一行，不覆盖成交量与时间轴。
- **不在图头重复市场时段**（「加密 24/7」「美国市场 休市」…）：顶栏市场状态条是唯一出口，四张图各写一遍只是噪音。
- **只报异常**：K 线完整时刻意不渲染健康提示，只有存在缺口（或完整率不足）时才显示「缺 N 根」，异常消失即自动隐藏。

### 5.6.1 扩展时段（盘前 / 盘后）

对齐 TradingView 的做法：扩展时段是**背景差异**，不是彩色徽章。

| 位置 | 做法 |
|---|---|
| 图上底纹 | `.session-band.pre/post` 用 `--text` 3.5% / 5.5% 淡底，不用蓝/琥珀色块 |
| 图上分隔 | 常规时段边界实线、扩展时段边界虚线，均用 `--line-3`，不带颜色语义 |
| 图上标签 | 9px `--dim` 小字，贴分隔线右下、无边框无底色，带 `text-shadow` 保证压蜡烛可读 |
| 图头价格 | 主价格为常规价，右侧 `.quote-ext` 依次给「时段名（`--dim` 小字）+ 扩展价 + 扩展涨跌」，不加琥珀色 pill |
| 图上收盘价 | `priceLineVisible: true` + `lastValueVisible: true`：涨跌色实线 + 涨跌色轴标签 |
| 图上扩展时段价 | 中性灰虚线（`--dim`）+ 轴标签固定灰底白字（`--chart-ext-label-bg` / `--chart-ext-label-text`）。**画布上不出现任何「盘前/盘后」文字**，也不需要——图上只有两个数字，颜色和线型已经区分开 |
| 重合处理 | `|扩展价 − 收盘价| / 收盘价 < 0.01%` 时不画该线：两条轴标签会叠死，且没有可区分的信息 |
| 自选行 / 卡片 | `.ext-tag` 只是灰色小字前缀，不占背景、不抢注意力 |

### 5.7 浮层 / 弹窗 / 菜单

- 弹窗：`--radius-lg`，`--shadow-modal`，遮罩 `#000` 62%。
- Popover：`--radius-lg`，`--shadow-popover`，距触发元素 5px。
- 菜单项：`--radius-sm`，hover `--panel-2`，分组间 1px 分割线。
- 支持点击外部与 `Esc` 关闭；`data-motion="off"` 时取消过渡。

### 5.8 状态与反馈

统一七类：

```text
LIVE 实时 / POLL 轮询 / DELAYED 延迟 / CLOSED 休市
STALE 过期 / OFFLINE 断线 / UNKNOWN 未知
```

- 连接状态与行情实时性分开判断。
- 加载：骨架屏（spot pill）或 `加载中…` 文本，不用全屏 spinner。
- 空：`EmptyState`，区分「加载中」与「真的没有」。
- 错误：`--status-error` 文本 + 重试按钮，不弹全屏报错。
- Toast：右下/右上浮层，3 秒自动消失，可手动关闭。

### 5.9 新闻 / 资讯

- 标题 11px 600，最多 3 行；摘要 9px，最多 2 行。
- 来源名可截断，完整内容放 `title`。
- 方向（利好/利空）用左侧 2px 色条 + 9px 标签，不用大面积底色。
- 重要新闻用 `--accent` 小徽标，不用整行高饱和背景。

---

## 6. 布局与响应式

### 6.1 主结构

```text
顶栏 38px
├─ 品牌 / 状态入口 / 主时钟 / 操作组
工具栏 32px
├─ 模式 + 联动周期 + 专注 | 现货条 | 搜索 + 命令 + 扫描器 + 日历 + 设置
主区
├─ 四图 2×2 / 单图 / 热力图工作区
└─ 右侧自选 + 资讯（可拖动宽度与高度）
```

热力图工作区：左栏 `--heat-width`（默认 240px，可拖）| 4px 拖拽条 | K 线区。

研究页下半区（图表之下）：个股信息 | 4px 拖拽条 | 历史资讯，宽高比由 `--info-ratio` 驱动（默认 3/8），
用 flex-grow 而不是 grid 的 `fr`，这样 ≤ 900px 时才可能整段改成上下排列；拖拽条在窄屏隐藏。

### 6.2 断点

断点集合被 `web/scripts/test-layout-metrics.cjs` 锁死，新增前先改文档：

| 宽度 | 行为 |
|---|---|
| ≤ 1399 | 搜索框收窄到 170px |
| ≤ 1100 | 行情列表隐藏迷你走势列；热力图工作区侧栏改按百分比；详情网格改两列 |
| ≤ 1024 | 顶栏操作按钮只留图标，文字收进 `aria-label` |
| ≤ 960 | 主区改 `1fr + 36%` 侧栏；隐藏侧栏/资讯/停靠拖拽条；停靠面板改固定高度 |
| ≤ 900 | 热力图左右改成上下 |
| ≤ 850 | 工作区纵向堆叠，停靠面板 220px |
| ≤ 760 | 顶栏收起品牌文字与状态文字，保留标识与状态点；判读卡改单列 |
| ≤ 720 | 单列：图表在上、侧栏在下；工具栏换行；隐藏现货条；图头收窄，卡片上的删除/交易常显 |
| ≤ 640 | 健康仪表盘改单列 |
| ≤ 560 | 顶栏两行 60px，市场状态条独占一行 |

- 只收文字，不收功能；断点之间不出现布局跳动。
- 面板宽度与行高用容器查询（`@container watch-panel / quote-toolbar / news-panel`），不靠视口断点猜。
- 高 DPI 用 CSS 像素 + lightweight-charts 自带 DPR；图标全部 SVG。

---

## 7. 动效与性能

- 价格闪烁只对可见行，180–250ms，只动 opacity。
- 禁止呼吸灯、持续闪烁、大面积过渡。
- 主题切换即时生效，不做全屏遮罩动画。
- `data-motion="off"` 与 `prefers-reduced-motion` 必须同时关闭伪元素动画与 tooltip 过渡。
- 行情更新不得触发 App 根重渲染；行级 selector + `useApp.getState()` 派生。
- 面板打开期间冻结行情快照，关闭后补最新一帧。
- 图表保持 `series.update()`，不因 tick 重建 chart。

---

## 8. 可访问性

- 所有交互元素可键盘到达，焦点环 2px `--focus-ring`。
- 图标按钮必须有 `aria-label`；纯图标 tab 必须有 `title`。
- 颜色不是唯一信息载体：涨跌同时有符号/方向，状态同时有文字。
- 触控目标 ≥ 24×24px。
- 弹层焦点陷阱与 `Esc` 关闭（`useFocusTrap` / `useDismiss`）。

---

## 9. 文件与门禁

```text
web/src/theme/tokens.css       语义 token、字号、间距、圆角、阴影
web/src/theme/themes.css       九套主题
web/src/theme/market.css       红涨绿跌 / 绿涨红跌
web/src/theme/typography.css   字体栈
web/src/theme/density.css      密度
web/src/styles.css             组件样式（唯一实现层）
web/scripts/test-*.cjs         静态门禁
```

提交前必须通过：

```bash
cd web && npx tsc -b
cd web && npm run test:static
cd web && npm run build
.venv/bin/python -m pytest -q
```

门禁分工：

| 脚本 | 锁什么 |
|---|---|
| `test-design-system.cjs` | 渐变/玻璃拟态、9px 字号下限、大圆角、`color-mix`、离线无灰滤镜 |
| `test-layout-metrics.cjs` | 圆角与字号只能来自 token、断点集合、行高与面板留白、阴影只给浮层 |
| `test-contrast.cjs` | 文字对比度 ≥ 4.5:1 |
| `test-ux-p0.cjs` | 渲染性能红线（不得整树重渲染、面板冻结快照） |

新增设计规则时，同步增加或更新对应静态门禁，避免规范只停留在文档。

### 9.1 死样式清理

`styles.css` 是唯一实现层，因此组件重构后必须删掉旧类，而不是留着「以后可能用得上」：

- 判定标准：类名在 `web/src/**/*.{ts,tsx}` 与 `web/index.html` 中不存在独立 token（注意 `live-news-item` 不算 `news-item` 的使用）。
- 动态拼接的类名（如 `judge-frame ${bias}` → `.judge-frame.long`）要在 CSS 侧对齐真实输出，不能写 `.judge-frame.bias-long` 这种永不命中的选择器。
- 删除后如果门禁断言了旧选择器，同步改成断言现状或断言「旧样式不得回归」。

