# UI 迭代记录 · 2026-12-07

本轮围绕收藏语义、标注口径、顶栏时钟、全部页视图收敛与列表减负做了 7 组改动，每组一笔提交、可独立回滚。

## 提交清单

| # | 提交 | 内容 |
| --- | --- | --- |
| 1 | `1ab357f` | 收藏改为自选全部，修复自定义分组标的从收藏页消失 |
| 2 | `0884582` | 取消各标的右侧快速交易按钮 |
| 3 | `622eb13` | 美股标注按正股/合约区分口径并防闪烁 |
| 4 | `8fdd4d5` | 顶栏时钟补充日期并加宽浮层 |
| 5 | `59da7b5` | 全部页收敛为四视图并补齐未归类兜底 |
| 6 | `18f46fc` | 取消列表页异动条 |

## 1. 收藏 = 自选全部（根因修复）

`web/src/App.tsx` 的 `favKeys` 原来是：

```ts
watchKeys.filter((k) => (groups.assignments[k] || DEFAULT_GROUP) === DEFAULT_GROUP && meta?.items[k]?.source !== "futu")
```

被移动到自定义分组的标的因此从收藏页消失（用户遇到的 `ANTUSDT` 即此原因）。改为仅排除 futu：

```ts
watchKeys.filter((k) => meta?.items[k]?.source !== "futu")
```

同时：

- `sourceKeys` 的收藏分支去掉与 `favKeys.includes` 的二次求交，只保留 futu 排除；
- 取消收藏从「挪回默认分组、仍留在自选」改为「移出自选 + 删除 `assignments[key]` + 清理 pinned 残留」，并先本地更新再请求 `removeWatchlist`；
- `GroupManager` 原文案「收藏页平铺显示全部收藏，不按分组拆段；分组只在全部页生效」与新语义一致，未改；
- 新增 `web/scripts/test-watch-grouping.cjs`，断言 `favKeys` 定义块不含 `groups.assignments` 且保留 `source !== "futu"`，并已接入 `test:static`。

## 2. 取消快速交易按钮

删除 `CardImpl` 的 `.card-trade` 与 `WatchRowImpl` 的 `.wl-trade`，清理 `DollarSign` import 和 `.card-trade` / `.wl-trade` 死样式（含触控热区选择器）。`TradingDock` 与图表区交易入口保持不变。

## 3. 标注口径：正股 vs 合约 + 颜色区分 + 防闪烁

### 后端

`app/main.py::api_extended_batch` 增加顶层 `session`，取 `session_for("us", now_ms)["session"]`，异常兜底 `"unknown"`；`items` 为空或整批异常时同样返回该字段。`items[key].price` 保持原样。

### 前端

- `UsExtraQuote` / `UsExtra` / 合并逻辑抽到 `web/src/usExtra.ts`（纯函数，不依赖 React/store）；
- 美股正股（`global_stock` + `us`）：显示 `盘前 123.45 +1.2%`，价格用 `card-ext` / `wl-ext` 基础中性色，涨跌幅按 `.up` / `.down`；
- 美股合约（`binance_tradifi`）：不显示文字，只显示相对正股涨跌幅 `+1.23%`，固定 `--amber`，`title="相对正股涨跌幅"`；
- 其它标的（加密 / A股 / 港股）不渲染该行；
- `premiumOf` / `PremiumKind` / `合约溢价` 等文案与类型已删除。

### 防闪烁

`mergeUsExtra(prev, { keys, premiumData, extendedData, now })` 的规则：

1. 本次拿到有效值 → 更新；
2. 本次没拿到：
   - 顶层 `session` 为 `regular` / `closed` → 删除（扩展时段确实结束）；
   - 其余（`pre`/`post`/`overnight` 但空、`unknown`、请求失败）→ 保留上一帧；
3. 保留超过 5 分钟（`STALE_TTL_MS`）没有新值 → 丢弃；
4. 正股缺少 `price` → 视为无效，不产生条目。

`web/scripts/test-us-extra.cjs` 覆盖以上四条并额外覆盖请求失败保留、合约相对涨幅写入。该脚本由 `tsconfig.us-extra-tests.json` 编译 `src/usExtra.ts` 后 require 编译产物，并接入 `test:static`（`test:static` 会先跑一次 `tsc -p tsconfig.us-extra-tests.json`）。

## 4. 顶栏时钟带日期

`web/src/components/Header.tsx`：

- `clockParts()` 用 `formatToParts` 显式拼出 `MM-DD` 与 `HH:mm:ss`，不依赖 `en-GB` 的 `/` 分隔符；
- 主时钟与浮层三行（本地 / 美东 / UTC）统一为 `MM-DD HH:mm:ss`，每行 `title` 含年份的完整日期；
- `.clock-panel` 宽度 `134px → 190px`；窄屏（`max-width: 560px`）隐藏秒，只保留 `MM-DD HH:mm`。

`test-topbar.cjs` 未断言旧时钟格式，无需放宽。

## 5. 全部页改为四视图

- 移除「主流」按钮与 `allView === "sector"` 分支；
- `allView` 类型去掉 `"sector"`，旧 localStorage 值 `"sector"` 回落 `"industry"`；
- 按钮顺序：我的分组、产业、概念、市场；
- 概念视图追加 `未归类`（`all:concept:__untagged`），收纳 `tagsOf(symbol)` 为空的标的，`data-tip` 说明「没有概念标签的标的集中在这里」；
- 产业视图追加 `未分类`（`all:primary:__other`），收纳 `primaryOf` 未命中 `PRIMARY_ORDER` 的标的（运行时新增的 EVAA / ZEC 等）；
- 折叠 / 展开按钮移出 `.watch-tools`，放到 `.watch-filter` 之后的独立 `.watch-view-actions`（仅 `all` 页，小图标按钮靠右）。

**兜底原因（已核对数据）**：`web/src/classification.generated.json` 共 261 个分类条目，其中 **177 个 `theme_tags` 为空**；删除「主流」后若概念视图只按标签分组，这 177 个标的会消失。产业侧 `primaryOf` 对未收录标的返回 `"其他"`，不在 `PRIMARY_ORDER` 中，同样需要 `未分类` 兜底，否则运行时新增标的会消失。

同步更新 `web/scripts/test-underlying-stocks.cjs`：删除 `allView === "sector"`、`>主流<`、`HEAT_SECTORS` 在 App 的断言，改为断言四视图与两个兜底 id；收藏源断言改为 futu 排除写法。

## 6. 取消「异动」

- `App.tsx` 删除 `MoversStrip` import 与渲染；
- 组件文件 `web/src/components/MoversStrip.tsx` 保留（`test-ux-p0.cjs` 仍校验该文件存在及其低频派生约束），但不再渲染在列表页；
- `test-ux-p0.cjs` 未断言「必须渲染」，因此未改断言；收藏页与全部页均不再出现异动条。

## 7. 门禁结果（真实输出）

```
$ .venv/bin/python -m pytest -q
492 passed, 3 warnings in 11.77s

$ cd web && ./node_modules/.bin/tsc --noEmit
（无输出，exit 0）

$ cd web && npm run test:static
1..117
# tests 117
# pass 117
# fail 0
# duration_ms 1613.02

$ cd web && ./node_modules/.bin/tsc -b && ./node_modules/.bin/vite build
✓ built in 3.31s
（仅 chunk > 500 kB 的既有体积提示，无错误）
```

## 存疑 / 行为变化说明

- 正股不再显示「合约溢价」，因此 `premium-batch` 只对收藏中的 tradifi 合约请求，不再为「正股 → 同名永续」额外取溢价；请求量减少，属预期联动变化。
- 全部页（`tab === "all"`）不轮询扩展行情，正股仍可用 tick 自带的扩展行情回退显示价格与涨跌幅；合约相对涨幅只在收藏页有数据。
- 5 分钟过期是「连续无新值」的兜底，正常 15 秒轮询下有数据即刷新 `updatedAt`。
