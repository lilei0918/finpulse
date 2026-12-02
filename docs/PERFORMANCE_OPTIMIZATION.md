# FinPulse Performance Optimization (A1)

实施日期：2026-12-01  
范围：只改前端状态订阅、列表渲染和 ChartPanel 边界；未修改后端 API、WebSocket 协议、数据库和业务数据。

## 1. 修改内容

### Structural Sharing

`web/src/store.ts`

- `applySnapshot` 不再整体替换 `ticks`。
- 对每个 key 比较价格、涨跌幅、状态、extra；未变化的对象保留原引用。
- 时间字段 `ts_recv / ts_exchange / age_ms / stale_secs` 不参与“对象是否变化”的判断；跨越 stale 阈值时 `data_status/stale` 仍会变化。
- `sources` 同样按对象比较后复用。
- 新增 `quoteClock`：默认每 4 秒推进一次，供排序/派生列表使用；`sortEveryMs` 可配置，`sortFrozen` 支持交互冻结排序。

### 精细订阅

- App 根组件移除 `useApp(s => s.ticks)`。
- 新增 `useTick(key)`、`useWatchTick(key)`、`useFiveMinute(key)`、`useSourceConnected(key)`。
- `WatchRow`、`TradFiRow`、`Card` 自己按 key 订阅行情。
- `useWatchTick` 使用 `zustand/react/shallow`，只订阅行内实际展示的字段，避免仅因 `extra.mark_price` 变化导致整行重渲染。
- `Radar` / `SpotTicker` 仍保留各自的小范围订阅；App 根不再受其影响。

### ChartPanel

- `ChartPanel` 改为 `memo`，只比较 `item.key/symbol/label`、`interval`、`height`、`mcap`、`note`、`alerts`。
- 父组件因排序时钟重渲染时，不再把四个 chart 重新渲染。
- 仍保持 lightweight-charts 的 `series.update()` 增量更新，没有重建 chart 实例。

### 虚拟滚动

新增依赖：`@tanstack/react-virtual`。

- `GroupedList`：分组头、二级分组头、行情行扁平化为一个虚拟索引。
- `TradFiList`：分组头和 221 个合约行虚拟化。
- `LiveNews`：最多 200 条资讯虚拟化。
- 保留分组折叠、批量选择、排序、搜索、拖拽、备注编辑和滚动位置。
- 行高：分组头 24px、二级头 21px、行情行 34px；资讯动态测量。

### 列表布局修复

基线 `.watch-groups { height:100%; overflow:hidden; }` 会裁切长列表。  
改为 `.watch-groups.watch-list { height:auto; overflow:visible; }`，由 `.watch-scroll` 负责滚动；虚拟列表总高度生效。

## 2. 修改文件

```text
web/src/store.ts
web/src/App.tsx
web/src/Chart.tsx
web/src/LiveNews.tsx
web/src/styles.css
web/src/perf.ts                 # 仅测量用，默认零开销
web/package.json
web/pnpm-lock.yaml
scripts/bench/a0_frontend.py
```

## 3. 前后对比

同一脚本、同一窗口 10 秒、同一运行数据：

| 指标 | 基线 | A1 | 变化 |
|---|---:|---:|---:|
| 快照数 | 9 | 10 | 环境波动 |
| React commits | 32 | 33 | 基本持平 |
| App render | 9 | 3 | **-67%** |
| GroupedList render | 9 | 3 | **-67%** |
| LiveNews render | 10 | 4 | **-60%** |
| WatchRow render | 47 | 62 | +32%，但已局部化到实际变化的行 |
| ChartPanel render | 48 | 52 | 约持平；仅自身行情/溢价刷新 |
| DOM（默认） | 2,007 | 649 | **-68%** |
| DOM（全部） | 5,679 | 803 | **-86%** |
| DOM（TradFi） | 5,498 | 889 | **-84%** |
| 全部切换耗时 | 63.6 ms | 31.9 ms | **-50%** |
| TradFi 切换耗时 | 143.0 ms | 28.7 ms | **-80%** |
| 全部滚动高度 | 452 px（被裁切） | 10,895 px | 恢复真实滚动 |
| TradFi 滚动高度 | 452 px（被裁切） | 7,968 px | 恢复真实滚动 |
| 列表滚动 FPS | 59–60 | 60 | 维持 |
| JS 产物 | 629,945 B | 672,265 B | +42 KB（虚拟库 + 测量） |
| CSS 产物 | 232,462 B | 232,773 B | +311 B |

说明：

- `WatchRow` 渲染次数略增，是因为行现在按 key 独立订阅；实际变化的价格行会刷新，未变化的行不再被父列表全量带动。它不再造成 App / 整页重渲染。
- `ChartPanel` 次数主要来自每张图自己的价格/溢价信息；图表实例没有重建。
- `changed` 仍接近 295，是因为加密货币的 mark price / turnover 确实每秒变化；结构共享保证未变化的对象引用稳定，但无法省略真实变化的行情对象。

## 4. 功能回归

- 后端：`68 passed`
- 前端：`pnpm build` 成功
- Headless UI 验证：
  - App 品牌 `FinPulse`
  - 收藏 / 全部 / TradFi 切换正常
  - 全部展开后 265 行，虚拟 DOM 803
  - TradFi 221 行，虚拟 DOM 889
  - 2 秒滚动均约 60 FPS
  - 备注、溢价、K 线和状态行未移除
- 未修改后端，K 线、价格提醒、异动监控所需 tick/extra 数据仍完整保留在 store。

## 5. 截图

- `build/a0/after-1920x1080.png`
- `build/a0/after-2560x1600.png`

## 6. 残留问题

- K 线卡片视图 `GroupedGrid` 仍一次渲染全部卡片；默认分组列表已虚拟化，卡片视图的虚拟化留到后续布局阶段。
- `ChartPanel` 仍会因自身 tick/extra 变化重渲染头部信息；chart 实例和 series 未重建，开销受控。
- 真实 Electron renderer 的 CPU/RSS 和 T0 隔离场景需在阶段 E 复测。
- 主题、监控/分析模式、工作区尚未开始，符合本轮“不得进入阶段 B”的要求。
