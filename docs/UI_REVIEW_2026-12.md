# FINPULSE UI/UX 审查与整改（2026-12）

分支：`design/terminal-ui-v2`
范围：`web/src` 前端视觉与交互层；未改后端、数据源、WebSocket、指标计算与交易安全逻辑。

## 1. 审查方法

1. 通读 `App.tsx`、`Chart.tsx`、`Header.tsx`、`styles.css`、`theme/*.css` 与主要面板组件。
2. 用 `web/scripts/test-*.cjs` 静态门禁与 `tsc -b` / `vite build` 验证结构约束。
3. 用 `pytest -q` 确认后端 489 项测试未受影响。
4. 尝试用 Electron / Chrome 截图做像素级对比，但当前执行环境的安全策略禁止启动浏览器并拦截 `/dev/shm`、Nix store 动态库读取；因此本轮以源码、构建产物和静态门禁为准，未伪造截图结论。复现命令见 §6。

## 2. 主要问题（按严重度）

### P0 · 设计系统一致性

| 问题 | 证据 | 影响 |
|---|---|---|
| 圆角值碎片化 | `2/3/4/5/6/7/8/10/12px` 混用，`--radius` 5px 与 `--radius-md` 6px 并存 | 面板、按钮、标签圆角不统一 |
| 首屏色板闪烁 | `styles.css :root` 用 Hyperliquid 色板，默认主题却是 tradingview | 脚本执行前出现青绿→蓝色跳变 |
| 主题重复定义 | `styles.css` 内又写了一份 `[data-theme="light"]`，`--dim` 与 `themes.css` 冲突 | 维护分叉，light 对比度被旧值覆盖风险 |
| 装饰性渐变/玻璃 | `.app` 线性渐变、`.chart-placeholder` 径向渐变、`.chart-slot.active .quote-head` 渐变、顶栏/命令面板 `backdrop-filter` | 违背“专业终端、低噪声”定位 |
| 选中态蓝/青混用 | 图卡、周期、watch tab、选中行分别用 `--blue` / `--accent` | 同一语义两种颜色 |

### P1 · 字体与可读性

- 存在 `8px` / `8.5px` / `7px` 字号（`.sn-row time em`、`.sn-lang`、`.heat-basis`、`.quote-list` 窄屏、`.flag-btn`），低于 DESIGN.md 的 9px 下限。
- 输入类控件多处 `outline: none` 后未补焦点环（`.search`、`.alert-form`、`.setting-row select`、`.calendar-input-row`），键盘可达性不足。
- 数字列部分使用 `font-variant-numeric`，但未统一 `tnum` / `lnum` 特性。

### P1 · 布局与密度

- `.page` 使用 `8px 10px 10px` + `gap: 7px` 的非标间距。
- 图卡/侧栏/弹窗圆角 8–10px，与 6px 面板规范不一致。
- 行情列表 34px 行高与虚拟滚动估算值一致，保留；窄屏字号降到 8.5px 属于“用可读性换密度”，已纠正为 9px。

### P2 · 组件与状态

- 弹层阴影各自写死 `rgba(0,0,0,.28/.35/.45)`，缺少统一 elevation。
- `.spot-pill` 有 1px 投影，属于无意义阴影。
- `.id-head` sticky 头用半透明底，滚动时内容轻微透出。
- `.chart-slot.active`、`.live-news-dot.on/off`、`.watch-tabs button.on` 存在重复定义。

## 3. 已实施整改

### 3.1 Design Token

- `web/src/theme/tokens.css`
  - 新增 `--space-0/0-5/1-5`，明确 2/6px 密集间距。
  - 圆角固定为 `2/4/6/8` 四档。
  - 新增 `--numeric-features`、`--shadow-popover`、`--shadow-modal`。
- `web/src/styles.css`
  - `:root` 兜底色板改为 tradingview，消除首屏闪烁。
  - 删除重复的 `[data-theme="light"]` 块，light 主题唯一来源回到 `themes.css`。
  - 全部 `border-radius` 迁移到 token；脚本核对后无残留 px 值。
  - 全部 `font-size` 迁移到 type scale；无 9px 以下字号。

### 3.2 去装饰化

- 删除 `.app` 渐变、`.chart-placeholder` 径向渐变、`.chart-slot.active .quote-head` 渐变。
- 删除顶栏、命令面板、判断摘要的 `backdrop-filter`。
- 删除 `.spot-pill` 投影。
- 弹窗/浮层/Toast/Tooltip 统一使用 `--shadow-modal` / `--shadow-popover`。

### 3.3 选中态统一

- 图卡选中、周期选中、watch tab、slot switch、报价行选中统一使用 `--accent`。
- `--blue` 只保留给链接与信息型标签（来源、外链、日历事件）。
- 同步更新 `test-rest-ui.cjs` 中过期的 blue 断言。

### 3.4 字体与焦点

- 8px / 8.5px / 7px 全部提升到 `--text-2xs`（9px）。
- 输入类控件补 2px `--focus-ring`，偏移 1px：
  - `.search`、`.alert-form input/select`、`.setting-row select`、`.calendar-input-row input`、`.chart-note-input`、`.interval-select`。
- `.watch-filter:focus-within` 增加 1px focus ring 外圈。
- 全局 `:focus-visible` 偏移统一为 1px，避免紧凑行内被裁切。

### 3.5 组件细节

- 品牌标识从实色 accent 底改为 1px accent 边框 + 9% accent 底。
- 时钟从带边框盒子改为 ghost 按钮（hover 才出现边框与底色），降低顶栏噪声。
- 控件圆角统一 4px（status hub、icon button、mini、btn、command、search、tabs、seg）。
- `.id-head` sticky 头改为实色 `--panel`。
- 删除重复的 `.chart-slot.active`、`.live-news-dot.*` 规则。

### 3.6 规范与门禁

- 新增根目录 `DESIGN.md`：颜色、层级、字体、数字、间距、圆角、组件、响应式、动效、可访问性、文件与门禁。
- 新增 `web/scripts/test-design-system.cjs`（9 项）：
  - 禁止渐变与 `backdrop-filter`。
  - 禁止 9px 以下字号。
  - 禁止 10px 以上大圆角。
  - 圆角/数字特性 token 存在。
  - 焦点环 2px + 1px 偏移。
  - `:root` 兜底与 tradingview 一致。
  - 选中态使用 accent。
  - 半透明只用 `color-mix()`，禁止 `rgba(var(--*-rgb))` 与 `*-rgb:` 定义。
  - 离线/休市状态禁止 `filter: grayscale()`。

### 3.7 死样式清理与选择器错配

用脚本把 `styles.css` 的类名与 `web/src/**/*.{ts,tsx}`、`index.html`、`scripts/*.cjs` 的独立类名 token 比对，删除 144 条永不命中的选择器（涉及 71 个类名）：

| 已下线模块 | 被删除的旧类 | 现在的实现 |
|---|---|---|
| 雷达条 | `.radar` `.radar-cell` `.radar-label` `.radar-main` `.radar-value` `.bar` | `.movers-strip` |
| 旧资讯面板 | `.news` `.news-head` `.news-list` `.news-item` `.news-title` `.news-summary` `.news-foot` `.tier-*` | `.live-news-*` `.ln-*` |
| 旧模拟交易弹层 | `.tp-head` `.tp-form` `.tp-table` `.tp-toggle` `.tp-submit` 等 22 条 | `td-*`（交易停靠面板），仅保留 `.tp-status` `.tp-mini` |
| 旧图表工具条 | `.chart-toolbar` `.chart-info` `.chart-source` `.chart-error` `.chart-modal` `.ci-label` `.ci-hint` `.interval-select` | `.chart-periods` `.chart-indicators` `.chart-failure` |
| 旧热力图网格 | `.heatmap-grid` `.heat-cell` `.heat-head` `.heat-name` `.heat-detail` `.heatmap-wrap` | `.heatmap-layout` `.heat-row` `.heat-detail-head` |
| 其他 | `.tabs` `.cats` `.watch-cats` `.watch-body` `.watch-title` `.wl-rows` `.wl-brief` `.slot-head` `.charts` `.slot-empty` `.toolbar-title` `.dock-bar` `.dock-empty` `.dock-actions` `.intervals` `.trading-panel` `.wl-star-placeholder` | — |

同时修掉一处**选择器错配**：`IndicatorJudge` 输出的类是 `judge-frame ${frame.bias}`，即 `judge-frame long` / `short` / `mixed`，但 CSS 写的是 `.judge-frame.bias-long` 等，多空偏向的左侧色条从未生效。已改为 `.judge-frame.long/.short/.mixed`。

三条断言旧选择器的门禁同步更新：`test-chart-head.cjs` 的雷达条断言改为「旧雷达样式不得回归」，`test-rest-ui.cjs` 的焦点环断言改为跨行选择器整段匹配并覆盖 `.search` / `.alert-form` / `.td-form`，弹层基础样式断言改为 `.modal-panel, .health-modal`。

CSS 产物 315.22 kB → **303.18 kB**（gzip 86.82 → 85.22 kB），样式表类名 641 → 570，行数 2033 → 1852。

### 3.8 度量门禁：把「不能随手改」的数字钉住

新增 `web/scripts/test-layout-metrics.cjs`（6 项），在没有浏览器截图的环境里替代像素对比，防止视觉悄悄漂移：

| 断言 | 现状 |
|---|---|
| 圆角只允许 `--radius-xs/sm/md/lg` 与 `50%` / `999px` / `0` | 163 处圆角声明全部合规；`--radius` 兼容别名已删除，23 处改为 `--radius-md` |
| 字号只来自 type scale | 241 处 `font-size` 全部是 `var(--text-*)` 或 `inherit` |
| 断点集合固定 | 10 个视口断点 + 容器查询，新增需改文档 |
| 行高与留白锁定 | 行情行 34px / 表头 25px / 卡片 `min-height:82px` + `padding:7px 8px` / 图头 `4px 8px 2px` / 顶栏 38px（窄屏 60px） |
| 弹层与卡片圆角层级 | 弹层 `--radius-lg`，卡片 `--radius-md` |
| 阴影只给浮层 | 允许浮层 token、inset 描边、状态点光晕，禁止面板级投影 |

同时统一了两处交互态：

- 禁用态：`mini` / `btn` / `icon-btn` / `command-launch` / `action-btn` / `tp-mini` 统一 `opacity: .45`，此前 `.btn:disabled` 与 `.action-btn:disabled` 看起来仍可点击。
- 焦点环：`.wl-spark:focus-visible` 从 1px `--accent` 改为 2px `--focus-ring`，与全站一致。

`DESIGN.md` §6.2 的断点表按实际实现重写（原来写的是 1600/1200，实际是 1399/1100 等），§9 补了门禁分工表。

### 3.9 信息减噪与品牌统一（第二轮）

| 改动 | 依据 |
|---|---|
| 删除图头市场时段胶囊（`加密 24/7` / `美国市场 休市` / `中国内地休市` / `香港休市`） | 四张图各写一遍是重复信息；顶栏市场状态条已经覆盖，且支持点击过滤 |
| 删除 `marketInfo()` / `SESSION_FORMATTERS` 与其 `Intl.DateTimeFormat` 缓存 | 唯一消费者被删除后即为死代码，同时少掉每次 tick 的时段判定 |
| K 线健康徽标只在「有缺口」时渲染，删掉「数据完整」文案 | 正常态不需要提示；仅有 `缺 N 根` / `完整率 N%` 两种异常文案，悬停展开来源/限频/待修复 |
| 盘前盘后改为 TradingView 式 | 图上：淡底纹 + 虚线分隔 + 灰色小字标签（原来用蓝/琥珀底色块）；价格：`盘前` 作灰色小字前缀，数字仍由涨跌色表达（原为琥珀色 pill） |
| 热力图侧栏并列正股/永续口径 | 原来只显示一个 `rowBasis` 数字，另一口径藏在 title；现在与弹出面板的「分产品口径」一致 |
| 热力图侧栏补口径说明、展开用真图标 + `aria-expanded` | 说明「正股=当日/上一收盘，永续=滚动 24h」；`⌄`/`›` 字符换成 Lucide 图标 |
| 研究页下半区改 flex 比例（`--info-ratio`） | 原来 `gridTemplateColumns` 是内联样式，媒体查询盖不住，窄屏必然溢出；现在 ≤900px 可整段改上下排列 |
| 个股详情去掉重复价格 | 头部已有价格 + 涨跌，正文又出现一次「价格」，同一屏重复；来源与行情时间移入头部第二行 |

品牌统一为 **FINPULSE**：顶栏、窗口标题、页面 title、通知、桌面入口（`Name` / `Name[en]` / `StartupWMClass`）、
systemd unit 描述、`flake.nix`、FastAPI title、Telegram 测试消息、User-Agent、Electron `productName` / `artifactName` /
`shortcutName`。数据目录 `FinPulse` / `finpulse`、环境变量 `FINPULSE_*`、调试全局 `__FINPULSE_*` 保持原样，避免用户数据丢失。

### 3.10 扩展时段：只留一个价格

上一轮把「盘后价」当成独立区块并排渲染，结果同一处出现两个价格（常规收盘 + 盘后价），观感上等于没改。

现在统一规则：**扩展时段主价格直接切到盘前/盘后价，涨跌同源，只在右侧加一个中性时段标记。**

| 位置 | 之前 | 现在 |
|---|---|---|
| 图头 `.qh-price` | 常规价 + 常规涨跌 + `盘后 268.50 -0.78%` 独立块 | `268.50` `-0.78%` `盘后` 三元素，常规收盘放 `title` |
| 卡片 | 常规价 + 扩展涨跌（价与涨跌不同源） | 扩展价 + 扩展涨跌，`title` 给出常规收盘 |
| 自选行 | 常规价 + 扩展涨跌 + 行内 `盘后` | 扩展价 + 扩展涨跌 + `盘后` |
| 时段标记 | 琥珀色带底 pill / 带边框区块 | `.quote-session` 中性小标记（`--panel-3` 底、`--text-2` 字），不参与涨跌色 |

同时修掉一处**价与涨跌不同源**的隐患：卡片与自选行原本显示常规价却配扩展时段涨跌幅。

## 4. 验证结果

| 项目 | 结果 |
|---|---|
| `npx tsc -b` | 0 error |
| `npm run test:static` | **105 passed / 0 failed** |
| `npm run build` | 成功（CSS 301.95 kB / JS 606.93 kB） |
| `.venv/bin/python -m pytest -q` | **489 passed** |

新增门禁后，任何重新引入渐变、玻璃拟态、8px 字号或 10px+ 圆角的改动都会在 CI 静态测试阶段失败。

## 5. 未完成与遗留

1. **真实截图对比未完成**：执行环境禁止浏览器启动，无法产出 before/after PNG。复现命令见 §6，需在可启动浏览器的本机会话执行。
2. **`--surface-*` / `--text-primary` 语义别名仍未大规模替换**：约 400+ 处，风险高，留作后续独立提交。
3. **品牌命名不一致**：顶栏显示 `FINPULSE`，NixOS 桌面入口为 `FinPluse`。本轮未改顶栏文案，建议产品确认统一写法后再一次性替换。
4. **图表内部配色**由 `lightweight-charts` 与指标 palette 控制，未在 CSS 层强制；已通过 `--chart-*` token 提供入口。
5. **日历面板**只做了 token 与圆角对齐，未重排信息架构；如需要进一步压缩密度，建议单独评审。

## 6. 截图复现

```bash
# 后端
cd /home/lilei/Documents/finpulse
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765

# 前端
cd web && npm run dev

# 截图（需要 google-chrome 在 PATH）
cd /home/lilei/Documents/finpulse
.venv/bin/python -m scripts.bench.a0_frontend --label ui-v2
# 输出：build/a0/ui-v2-1920x1080.png、build/a0/ui-v2-2560x1600.png
```

对比基线可用 `git stash` 切回 `d687dd1` 后同命令生成 `ui-baseline-*`。
