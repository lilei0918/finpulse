# FinPulse Performance Baseline (A0)

测量日期：2026-12-01  
应用代码基线：`b9ea52d`（仅额外加入无业务影响的 `web/src/perf.ts` 渲染计数）  
测量脚本：`scripts/bench/a0_frontend.py`  
环境：NixOS / AMD Ryzen 5 5600H / 27.2 GiB / Google Chrome 157.0.8103.50 / Python 3.12  
视口：1920×1080 与 2560×1600  
数据：当前运行中的 FinPulse 后端，约 295 个标的；TradFi 221 个合约

## 测量方法

- 使用 Chrome headless + CDP，在页面加载前注入：
  - React DevTools hook，统计 commit 次数。
  - `window.__FINPULSE_PERF__`，统计 App / WatchRow / ChartPanel / GroupedList / LiveNews 的 render 次数。
  - `PerformanceObserver` 收集 longtask。
- 页面稳定 8 秒后，取 10 秒窗口的增量。
- 每次切换 tab 后等待 1.5 秒，测量 DOM、行数和 2 秒滚动 FPS。
- 截图保存到 `build/a0/`。

## 基线结果

### 10 秒稳定窗口

| 指标 | 数值 |
|---|---:|
| 快照数 | 9 |
| React commits | 32 |
| App render | 9 |
| WatchRow render | 47 |
| ChartPanel render | 48 |
| GroupedList render | 9 |
| LiveNews render | 10 |
| DOM 节点（默认收藏页） | 2,007 |
| 全量快照 changed | 295 / 295 |
| 最长 long task | 约 75 ms |

结论：每个快照都会让 App、GroupedList 和所有行情列表的父级重新执行；`changed=295/295` 说明当时的快照没有对象引用复用。

### 列表页

| 页面 | DOM 节点 | 渲染行数 | 可滚动高度 | 2 秒滚动 FPS |
|---|---:|---:|---:|---:|
| 收藏 | 2,007 | 11 | 452 | 59.6 |
| 全部（展开） | 5,679 | 265 | 452 | 59.3 |
| TradFi | 5,498 | 221 | 452 | 60.5 |

注意：基线版本的 `.watch-groups { height:100%; overflow:hidden; }` 让长列表内容被裁切，`.watch-scroll` 的 `scrollHeight` 始终等于 `clientHeight`，因此“滚动 FPS”只能反映外层容器，不能代表 265/221 行真实滚动性能。这本身是阶段 A1 需要修复的布局问题。

### 构建产物

| 产物 | 大小 |
|---|---:|
| JS `index-DItciRpU.js` | 629,945 B |
| CSS `index-B6uZ3cg_.css` | 232,462 B |

### 后端

A1 修改的是前端订阅和列表渲染，不修改后端 API/WS/DB。抽样时后端（uvicorn 单进程）CPU 约 `0.19` 核、RSS 中位数约 `430 MB`；该数值受当前资讯库和四图请求影响，阶段 E 会用 T0 隔离场景重新测。

## 截图

- `build/a0/baseline-1920x1080.png`
- `build/a0/baseline-2560x1600.png`

## 风险与限制

- 基线浏览器为 headless Chrome，不是 Electron renderer；绝对 CPU/内存不能等同 Electron，但同机前后对比有效。
- 行情数据是实时源，10 秒窗口内的更新次数会有小幅波动；A1 对比使用相同脚本、相同窗口。
- 排序默认仍按每 tick 更新，A1 将改为 3–5 秒可配置排序时钟。
