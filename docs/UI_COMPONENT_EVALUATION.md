# 前端组件库评估与选型（2026-12-11）

> 只写实测结果。测不了的写「未验证」，没看的写「未审计」。
> 验证工程在 `/tmp/fp-spike/app`（不入库）：Vite 7.1.3 + React 19.1.1 + TS 5.9.2 strict、
> `skipLibCheck: false`，每个候选单独构建一份，体积取「相对只含 react + react-dom 的空壳」的增量；
> 运行时用系统 Chrome 157 headless + playwright-core 1.66 驱动。

## 1. 结论

| 领域 | 决定 | 理由（一句话） |
|---|---|---|
| 基础交互组件 | **采用 `@base-ui/react` 1.9.0** | 无样式、零注入 CSS、`data-*` 状态属性直接对接现有 token；焦点陷阱 / Esc / 外点关闭实测通过 |
| Radix | 不引入 | 项目里原本没有 Radix；与 Base UI 功能重叠 |
| 工作区布局 | **采用 `react-resizable-panels` 4.27.2**（先用 `Group / Panel / Separator`） | 零依赖、+18.7 kB gzip；拖动、折叠不卸载子树；自带按 id 的 localStorage 持久化 |
| Dockview | **不引入** | +103.9 kB gzip JS + 142.6 kB CSS，自带 18 套主题与 126 个 `--dv-*` 变量，等于第二套主题系统；同样的「移动不重挂」能力 resizable-panels 的 `Workspace` 已具备 |
| 研究表格 | 新表格用 `@tanstack/react-table` 9.3.1 | +26.1 kB gzip；与现有 `@tanstack/react-virtual` 配合实测无告警。**现有行情列表不迁移** |
| 研究图表 | `echarts` 6.1.0，按需注册 + 独立懒加载 chunk | 热力图/矩形树图/柱/线/散点 + 4 个组件 + Canvas 渲染器 = +216.2 kB gzip，必须懒加载 |
| K 线 | `lightweight-charts` 保持 4.2.3 | 不做无必要替换；5.x 升级是独立决策（见 `INDICATOR_PROGRESS.md` 的 v5 spike 记录） |
| 命令面板 | 保留自研 `CommandPalette`，不引入 `cmdk` | `cmdk` 依赖 4 个 `@radix-ui/*` 包，会把 Radix 带进来；现有面板已有拼音首字母 + 模糊排序 |
| Toast | 保留现有通知栈，不引入 `sonner` | 已有 `TradeNotices` 与提醒 toast 两条链路；再加一套是第三套 |
| Tremor | 仅作设计参考，不安装 | `peerDependencies.react` 只到 `^18.0.0`，运行依赖含 `tailwind-merge` / `recharts` / `@headlessui/react` |
| 组件展示 | 轻量 `gallery.html`（Vite 第二入口），不装 Storybook | 见 §5 |
| UI 回归 | `playwright-core` 1.66.0 + 系统 Chrome | NixOS 上 Playwright 自带浏览器不可用 |
| Tailwind | 不引入 | 现有 token + 纯 CSS 已够用 |

新增运行时依赖合计三个：`@base-ui/react`、`react-resizable-panels`、（用到研究表格/图表时再加）`@tanstack/react-table`、`echarts`。
全部 MIT 或 Apache-2.0。

## 2. 元数据（`npm view`，2026-12-11）

| 包 | 版本 | 许可证 | peer 覆盖 React 19 | 运行依赖数 | 需要 Tailwind |
|---|---|---|---|---:|---|
| `@base-ui/react` | 1.9.0 | MIT | 是（`^17 \|\| ^18 \|\| ^19`） | 5 | 否 |
| `@base-ui-components/react`（旧包名） | 1.0.0-rc.0 | MIT | 是 | 7 | 否 |
| `radix-ui` | 1.8.4 | MIT | 是 | 55 | 否 |
| `dockview-react` | 8.11.1 | MIT | 是（`^16.8 … ^19`） | 1（→ `dockview` → `dockview-core`） | 否 |
| `react-resizable-panels` | 4.27.2 | MIT | 是（`^18 \|\| ^19`） | 0 | 否 |
| `@tanstack/react-table` | 9.3.1 | MIT | 是（`>=18`） | 2 | 否 |
| `echarts` | 6.1.0 | Apache-2.0 | 无 peer | 2（`tslib`、`zrender`） | 否 |
| `cmdk` | 1.1.1 | MIT | 是 | 4（全是 `@radix-ui/*`） | 否 |
| `sonner` | 2.0.8 | MIT | 是 | 0 | 否 |
| `@tremor/react` | 3.18.7 | Apache 2.0 | **否**（`^18.0.0`） | 7 | 是（`tailwind-merge`） |
| `lightweight-charts` | 5.4.0（当前在用 4.2.3） | Apache-2.0 | 无 peer | 1 | 否 |
| `storybook` / `@storybook/react-vite` | 11.0.5 | MIT | 是；Vite `^6.3 \|\| ^7 \|\| ^8` | — | 否 |
| `playwright-core` | 1.66.0 | Apache-2.0 | — | 0 | — |

`@base-ui/react` 的 peer 里有 `date-fns` 与 `@date-fns/tz`；本次安装未装这两个包，
构建与运行均正常（只用到的组件不涉及日期）。是否为 optional peer 未逐项核对。

## 3. 体积（各自单独构建，相对空壳的增量）

| 用法 | JS 增量 | gzip 增量 | CSS |
|---|---:|---:|---:|
| Base UI：Dialog + Menu + Select + Tooltip + Tabs + Switch + Popover + ContextMenu | 215.1 kB | **71.9 kB** | 0 |
| Base UI：只用 Dialog + Tooltip + Tabs + Switch | 138.2 kB | 47.3 kB | 0 |
| Radix：同样 8 个 | 137.1 kB | 43.9 kB | 0 |
| Dockview：4 个面板 | 438.6 kB | **103.9 kB** | 142.6 kB（gzip 10.9 kB） |
| resizable-panels：`Group/Panel/Separator` + `useDefaultLayout` | 58.5 kB | **18.7 kB** | 0 |
| resizable-panels：上面 + `Workspace`（Tab 组/浮动/最大化） | 155.5 kB | 51.1 kB | 0 |
| TanStack Table：排序 + 列宽 + 虚拟行 | 87.5 kB | 26.1 kB | 0 |
| ECharts：5 种图 + 4 组件 + Canvas | 639.3 kB | 216.2 kB | 0 |
| cmdk | 55.1 kB | 19.0 kB | 0 |
| sonner | 35.0 kB | 9.7 kB | 0 |

对照：当前入口包 `index.js` 757.9 kB / gzip 220.5 kB。

要点：

- Base UI 比 Radix 重约 28 kB gzip（同样 8 个组件）。按任务要求优先 Base UI，且项目没有存量 Radix，
  这个差价换来的是单一来源；但**不能把 8 个全塞进入口包**——Select / Menu / ContextMenu 只在用到的
  面板里引入，入口包只保留 Dialog / Tooltip / Tabs / Switch 一档（约 +47 kB gzip）。
- ECharts 一个图就 216 kB gzip，只能放在懒加载 chunk 里，首屏不得引用。

## 4. 运行时验证

### 4.1 类型与控制台

- `tsc` strict + `skipLibCheck: false`：全部通过。
- 各候选页面在 React 19 `StrictMode` 下加载：**控制台 0 条 error / warning**
  （Base UI、Radix、Dockview、resizable-panels、TanStack Table、ECharts、cmdk、sonner）。
- TanStack Table 9 与 8 的写法不同，按安装包类型声明核对后的写法是：
  `tableFeatures({ rowSortingFeature, …, sortedRowModel: createSortedRowModel(), sortFns })`
  + `useTable({ features, columns, data })`，渲染用 `<table.FlexRender cell={cell} />`。
  凭 v8 记忆写的 `rowModels: {…}` / `row.getVisibleCells()`（未启用列显隐特性时）类型检查不过。

### 4.2 面板移动会不会重建内容（关键）

面板里要放 lightweight-charts 实例和行情订阅，布局变化不能让它们重建。
测试方法：面板内容是一个带挂载计数（`useEffect` 里 +1、清理函数里记卸载）和 `<canvas>` 的组件，
执行操作后读计数并比较 canvas 节点是否还是同一个。

| 操作 | Dockview `onlyWhenVisible` | Dockview `always` | RRP Workspace `keep-mounted` | RRP `activity` | RRP `unmount` |
|---|---|---|---|---|---|
| 把面板移进另一组（成为 Tab） | 不重挂 | 不重挂 | 不重挂 | 不重挂 | 被顶掉的 Tab 卸载 |
| 切到同组另一个 Tab（原面板被隐藏） | 不重挂，**DOM 被摘除** | 不重挂，DOM 保留 | 不重挂，DOM 保留 | 不重挂，DOM 保留 | 卸载 |
| 再切回来 | 不重挂 | 不重挂 | 不重挂 | 不重挂 | **重挂** |
| 最大化 / 还原 | 不重挂 | 不重挂 | 不重挂 | 不重挂 | 其他面板**重挂** |
| 拖成新的分栏 | 不重挂 | 不重挂 | 不重挂 | 不重挂 | 不重挂 |
| canvas 是否同一节点 | 是 | 是 | 是 | 是 | 是 |

结论：两者都能做到「移动不重建」。Dockview 的 `onlyWhenVisible` 会在隐藏时把 DOM 摘掉
（React 实例还在，但图表会收到 0 尺寸），放图表要用 `always`；RRP 要用 `keep-mounted` 或 `activity`，
不能用 `unmount`。

其它：

- RRP 基础分栏：`panel.collapse()` / `expand()` / `resize("30%")` 均不卸载子树。
- RRP 持久化：`useDefaultLayout({ id, storage, debounceSaveMs?, panelIds? })` 返回
  `{ defaultLayout, onLayoutChanged }`，实测写入 `localStorage["react-resizable-panels:<id>"] = {"left":70,"right":30}`。
  （v4 没有旧版的 `autoSaveId` prop。）
- RRP Workspace：`getModel()` → `setModel()` 往返后模型逐字节相同，且不触发重挂。
- Dockview：初始布局 `toJSON()` → 刷新 → `fromJSON()` 往返无差异；**执行过若干次移动之后**的那一份往返不相等，
  差在哪个字段没有继续追（已决定不采用）。
- Dockview 提供 `addFloatingGroup` / `addPopoutGroup`；RRP 提供 `floatTab` / `usePopoutWindows`。
  两者的弹出窗口都**未验证**（headless 环境不测 `window.open`，Electron 里还涉及 `setWindowOpenHandler`）。

### 4.3 Base UI

- 不注入任何 `<style>`；Switch 在没写样式时是 0×0 的空 `span` —— 完全无样式。
- 状态属性（实测读到的）：Dialog 弹层 `data-open`；Menu 弹层 `data-open` `data-side` `data-align`；
  Menu 项 `data-highlighted`；触发器 `data-popup-open` `data-pressed` + `aria-expanded` `aria-haspopup`；
  Switch `data-checked` / `data-unchecked` + `aria-checked`。
- Dialog：打开后焦点进入弹层；连续按 8 次 Tab，焦点在弹层内 3 个可聚焦元素之间循环；
  Esc 关闭后焦点回到触发按钮；点击弹层外关闭；弹层外内容被标 `aria-hidden`（不是 `inert`）。
  说明：第一次跑时「连按 6 次 Tab 后立即读焦点」读到过一次焦点不在弹层内，逐步读轨迹的复测没有复现，
  判断是读取时机问题，但没有继续定位。
- Menu：方向键高亮、Esc 关闭、外点关闭通过；ContextMenu 右键打开通过。

## 5. 为什么不装 Storybook

`storybook` 11 本体解包 16 MB，还要带 `esbuild` / `oxc-*` 等构建链；它要解决的是多人协作下的组件文档与交互测试。
FinPulse 是个人项目，需要的只有两件事：一页能看到全部组件各状态的页面、九套主题下的截图回归。
这两件事用 Vite 第二入口 `web/gallery.html` + `scripts/ui-harness.cjs gallery` 就能做到，
且展示页直接复用生产的 `styles.css` 与 token，不存在「Storybook 里好看、应用里不一样」的偏差。
Storybook 的安装体积没有实测（没装）。

## 6. 未验证 / 未审计

| 项 | 状态 |
|---|---|
| Electron 38 renderer 内的表现 | **未验证**（本机只跑了 headless Chrome 157） |
| NixOS Wayland 下的拖拽、弹出窗口、高 DPI | **未验证** |
| Windows 11 | **未验证**（无环境） |
| 弹出窗口（Dockview popout / RRP `usePopoutWindows`） | **未验证** |
| 触控与手写笔拖动分隔条 | **未验证** |
| shadcn/ui、shadcn-admin、monoth、worldmonitor、Grafana、Tremor 的源码 | **未审计**——本轮只核对了 npm 元数据并对候选库做了本地构建与运行；这些参考项目的组织方式没有逐个读源码 |
| fiapp.pro 的界面 | **未审计** |
| Storybook 实际安装体积 | 未测（未安装） |

## 7. 复现

```bash
cd /tmp/fp-spike/app
npm install
./node_modules/.bin/tsc -p .        # 类型检查
node build-all.cjs                  # 逐个构建并打印体积增量（写 sizes.json）
node run.cjs                        # 运行时验证（写 runtime.json）
node run2.cjs                       # 焦点轨迹 / Switch 属性 / Dockview JSON 往返
```
