> **历史快照（2026-12-01），多数条目已解决，不作为待办源；以 `docs/CURRENT_STATE.md` 为准。**

# FinPulse UI/UX Audit

审计基线：`b9ea52d`（FinPulse 重命名与 A股/美股/港股源整合之后）  
审计范围：`web/src`、`web/electron`、现有 `scripts/bench/` 与构建产物。  
约束：本阶段只审计和设计，不修改后端 API、WebSocket、数据库或业务数据逻辑。

## 1. 当前结构

| 层 | 文件/技术 | 说明 |
|---|---|---|
| 页面入口 | `web/src/main.tsx` → `App.tsx` | 单页终端；App 同时负责布局、行情派生、偏好、弹窗和大量列表逻辑 |
| 图表 | `Chart.tsx` + lightweight-charts 4.2 | 4 图 15m 默认；`series.update` 增量更新；备注、溢价、状态行 |
| 行情列表 | `App.tsx` 内 `WatchRow` / `GroupedList` / `GroupedGrid` / `TradFiList` | 自选、全部、TradFi、分组、批量操作 |
| 状态 | `store.ts` + Zustand 5 | WebSocket 快照、meta、自选、提醒、偏好 |
| 样式 | `styles.css` 约 667 行 | 自定义 CSS + CSS variables；无 UI 框架 |
| 桌面壳 | Electron 38 | 启动 Python 后端、窗口尺寸/屏幕记忆 |
| 后端 | Python 3.12 / FastAPI / httpx / websockets | 行情、K 线、资讯、溢价、归档缓存 |
| 构建 | Vite 7 / TypeScript / pnpm | 当前 JS 约 615 KB，CSS 约 228 KB（已含文楷字体声明） |
| 测试 | pytest / pytest-asyncio | 当前后端 68 passed |

## 2. 现有页面信息架构

```text
Header（品牌 / LIVE / 币安源状态 / OKX 切换 / 时钟 / 提醒 / 主题）
Toolbar（图表布局 / 周期 / 专注 / 现货 ticker / 过滤 / 搜索 / 设置）
Workspace
├── 左侧：2×2 ChartGrid（四张 lightweight-charts）
└── 右侧 WatchSide
    ├── Tabs：收藏 / 全部 / TradFi
    ├── 工具条：分组/平铺、批量、管理分组、模式切换
    ├── 行情列表：自选分组 / 产业 / 概念 / 市场
    └── LiveNews
```

## 3. 主要问题

### P0：行情更新导致页面级重渲染

`App`、`Radar`、`GroupedList`、`TradFiList` 都直接订阅整个 `ticks`：

```ts
const ticks = useApp((s) => s.ticks);
```

当前快照约每秒更新，任何标的变动都会让 App 重新执行大量 `useMemo`，并把新的 `chartKeys`、`alerts` 等引用传给 `ChartPanel`。`WatchRow` 虽有 memo，但父列表仍要重新遍历、排序和协调全部行。

影响：

- 295 个 meta 标的、221 个 TradFi 合约规模下，1Hz 刷新会持续产生不必要的 React commit。
- 四张图、Radar、列表、新闻同时依赖 App 重渲染，难以做局部更新。
- 与“单个行情更新不得导致整个页面重渲染”的目标冲突。

### P0：列表没有虚拟滚动

- `GroupedList` 每个分组直接 `keys.map(...)`。
- `TradFiList` 直接渲染全部合约行。
- 分组展开时可能同时存在数百行 DOM。
- 8 个产业分类、11 个概念分组、市场分组会进一步放大节点数。

影响：滚动抖动、首屏/切换分组耗时、内存增长；在 Windows 低配机器上更明显。

### P1：`App.tsx` 过大，样式与逻辑高度耦合

- `App.tsx` 约 2000 行，包含 Header、Radar、SearchBox、WatchRow、GroupedList、GroupedGrid、TradFiRow、TradFiList、GroupManager、SettingsModal、App 主组件。
- 视觉调整必须改巨型文件，风险高。
- 组件边界不清，主题/布局/业务逻辑难以独立演进。

### P1：设计 Token 不完整

目前已有 `--bg`、`--panel`、`--line`、`--up-red`、`--down-green`、`--accent` 等变量，但：

- 只有 dark / light 两套主题。
- 大量颜色直接写在 CSS 中，例如 `rgba(255,176,32,...)`、`rgba(120,140,170,...)`、`#...`。
- 缺少语义 token：`--surface-1/2/3`、`--border-subtle/strong`、`--text-primary/secondary/tertiary`、`--positive/negative/warning/info`、`--focus-ring`。
- 圆角、阴影、间距没有统一层级。

### P1：布局固定，缺少工作区概念

- 固定四图 + 右侧栏，单一布局。
- 没有“市场监控 / 交易分析”模式。
- 不能拖拽/调整面板尺寸；窗口尺寸只记忆 Electron 外框。
- 图表布局、周期、当前图表有保存，但侧栏宽度、新闻高度、分组折叠/展开等没有统一工作区快照。
- 1920×1080 可用，2560×1600 下留白与字号没有专门优化。

### P1：交互一致性不足

- 按钮混用 `mini`、`icon-btn`、`chart-controls`、`watch-tools` 等样式。
- 提示主要依赖原生 `title`，没有统一 Tooltip。
- 没有全局快捷键、命令面板、右键菜单（图表右键目前只做快速提醒）。
- 主题切换只有明暗，没有主题选择器。
- 没有红涨绿跌/绿涨红跌切换。
- 没有 ±4% 等显著波动的统一强调规则。

### P2：状态表达不完整

- 行内只显示离线/延迟/休市的部分状态；缺少“最后更新时间 / 数据源 / 延迟秒数”的统一字段。
- 数据源状态集中在 Header 的币安状态和图表状态行，列表层面不直观。
- 断线、延迟、休市、实时四种状态在不同组件中的视觉权重不一致。

### P2：动效与视觉噪声

- 每笔价格变化触发 520ms `flash-up`/`flash-down`，高频时会造成持续闪烁。
- 大面积 `linear-gradient`、`backdrop-filter: blur()` 与多处阴影，和“细边框、少阴影、少渐变”的目标不一致。
- 页面全局隐藏滚动条，列表很长时缺少滚动位置反馈。
- 字体、按钮、输入框、选中态、焦点态没有统一规范。

## 4. 现有性能基线

已有 T0 记录（历史基线，改造后阶段五会按同一脚本复测）：

- 四图暖重载：REST 场景约 373 ms，归档场景约 362 ms。
- 四图冷启动：REST 约 1.5–1.7 s，归档约 2.2–2.4 s。
- 后端全套测试：68 passed。
- 当前前端构建：JS 约 615 KB，CSS 约 228 KB。

注意：这些是历史测量；新增股票源、字体和备注后，阶段五必须重新跑 `scripts/bench/`，不能直接把历史数字当成本轮结果。

## 5. 审计结论

优先级建议：

1. **先拆状态订阅**：避免整页随 tick 重渲染。
2. **再统一 Token 和基础组件样式**：主题、按钮、输入、Tooltip、滚动条、焦点态。
3. **再做列表虚拟化和工作区布局**：监控/分析双模式、可保存工作区。
4. **最后做视觉增强**：主题包、4% 强调、价格动效收敛、响应式与高 DPI。

不建议第一阶段引入 Dockview / React Grid Layout / ECharts / shadcn 全套。当前项目是自定义 CSS + 固定布局，先完成 token、组件边界和虚拟滚动，收益更高、风险更低。
