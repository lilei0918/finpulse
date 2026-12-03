# UX P0 实现方案（市场状态条 / 命令面板 / 异动条）

日期：2026-12-03
上游输入：`docs/UX_JOURNEY_2026-12-03.md`（体验架构师，P0 = A/B/C）、`AGENTS.md`（唯一工作规则）
范围：只做 A（市场状态条）、B（命令面板 ⌘K）、C（异动条）。P1 的 D/E 不做。
基线：`2a7376a`

---

## 0. 不可违反的约束（实现时逐条对照）

| 约束 | 落地手段 |
|---|---|
| 行情更新不得触发 App 根重渲染 | 三个新组件都不订阅 `s.ticks`；`MoversStrip` 只订阅 `quoteClock` / `turnover`（4s 级低频），派生用 `useApp.getState()`；`MarketRibbon` 只订阅 `marketSessions`（30s 级）；`CommandPalette` 只在打开时挂载且打开即冻结行情 |
| 不得新增 `ticks` 全量订阅的常驻组件 | 静态门禁 `web/scripts/test-ux-p0.cjs` 断言三个新文件里不出现 `s.ticks` / `useApp((s) => s.ticks)`；`MarketRibbon` 的涨跌家数在 `pointerenter` 里用 `getState()` 现算，不订阅 |
| 不改 WebSocket 快照协议、不改 `Tick` 结构 | 后端只新增只读端点；异动的「5 分钟成交额增量」由前端低频采样 `extra.turnover` 得到，后端零改动 |
| 不新增买卖信号/建议文案 | 所有文案为状态描述（「盘中」「放量」「距收盘」），无方向建议 |
| 新端点只读、不阻塞事件循环 | `GET /api/market-sessions` 纯 CPU 计算（`zoneinfo` + 算术，微秒级），无网络、无 IO、无 `await` |
| 缺失值不用 0 填充 | `next_change_ts: null`、`session: "unknown"`、异动项 `null` 时该条不参与排序且不显示 |
| 持久化必须走 `storage.ts` 且带版本号 | 新增 `finpulse_movers_v1` / `finpulse_palette_v1`，读写统一在 `web/src/uxPrefs.ts`，对象内带 `version: 1` |
| 中文界面文案 | 见 §6 文案表，与现有 `SESSION_LABEL` / `data-tip` 风格一致 |

---

## 1. 实现方案

### A. 市场状态条（Market Ribbon）

后端新增 `app/market_sessions.py`，把「时区 + 开收盘区间表 + 下一个边界」集中成一处纯函数，`app/config.py` 只放数据（`MARKET_SESSION_SPECS` / `MARKET_SESSION_RULES`），`app/main.py` 只做一层 `JSONResponse` 包装——与现有 `/api/market-mode`、`/api/health` 的写法一致。规则表覆盖 `crypto / us / cn / hk` 四个市场，`next_change_ts` 语义是**该市场下一个时段边界的绝对 epoch 毫秒**（用 `zoneinfo` 在交易所本地时区算，天然跨夏令时正确）；加密是 `24x7` 恒真，`next_change_ts` 为 `null`（不是 0）。规则推算**不含节假日日历**，因此每行带 `quality: "derived"` 与 `detail` 说明；时区数据缺失或市场未知时返回 `session: "unknown"` + `next_change_ts: null`，绝不用「已收盘」蒙。

前端 `MarketRibbon` 放在 `Header` 的 `topbar-left`（替代原三源状态点所在位置之后、`ClockHub` 之前），自带 1 秒本地计时器算「距收盘 N 分」（与 `ClockHub` 同一模式：计时器只让 Ribbon 自己重渲染）。时间基准用 `server_ts` 校正一次时钟偏移（`skew = server_ts - Date.now()`），分钟级显示足够，不需要持续对时。

**过滤语义的关键决策**：胶囊的市场归属与「侧栏过滤」使用**同一个口径** `bucketOf(item)`（新文件 `web/src/marketBuckets.ts`），优先级 = 分类表 `marketOf(symbol)`（CRYPTO/US/CN/HK/TW/KR/JP/OTHER）→ 展示项 `tag`/`market` 兜底。选择这条优先级的原因：`marketOf` 是「全部 → 市场」视图已经在用的轴（261 个标的），而 `tag` 兜底能覆盖分类表漏收的项（如 `000300` 沪深300，分类表没有、`tag` 是「A股」）。已知差异 1 项：`000300` 在胶囊口径下算 A股，在「全部 → 市场」视图里落在「欧洲及其他」——接受，并在验收里显式核对数量。

- **点击胶囊**：`tab` 切到 `all`，`marketFocus = { market, solo: false }`，并向 `GroupedList` 发一次 `scrollToBucket` 请求（`nonce` 自增）；再次点击同一胶囊取消。`solo: false` 表示**不持久化**。
- **Alt+点击**：同上但 `solo: true`，写入 `uxPrefs`（下次启动仍只保留该市场），其余三个胶囊渲染为「已隐藏」态（虚线 + `data-tip`「点击切换」）。任一胶囊被点击都会替换 `marketFocus`，所以「再点一次取消」= 点同一个胶囊。
- 侧栏 `watch-tools` 行在有 `marketFocus` 时插入一个 chip：`仅 A股 · 显示全部市场`（一键清除），解决「过滤开着但用户忘了」的迷路问题。
- **不改 `allView`**：胶囊点击不隐式改写用户的分组偏好（`allView` 是持久化的），滚动用「谓词定位」——`GroupedList` 收到 `scrollToBucket` 后，在 `flatItems` 里找第一条 `bucketOf(meta.items[key]) === bucket` 的 `row`，调 `virtualizer.scrollToIndex(idx, { align: "start" })`。在「市场」视图下效果等价于滚到该分组标题，在「产业/概念」视图下等价于滚到该市场第一个标的，两种情况都不需要改视图、也不需要展开用户折叠过的分组。

### B. 命令面板 ⌘K

匹配算法放**纯逻辑层** `web/src/search/`，不碰 React、不碰 store，因此可以用现有的 `tsc + node --test` 门禁做真单测（照 `tsconfig.indicator-tests.json` 的做法新增 `tsconfig.search-tests.json`）：

- `search/pinyin.ts`：`pinyinInitials(text)`。零依赖实现——用 `Intl.Collator("zh-Hans-CN")` 与 23 个拼音首字母边界字（阿/八/擦/搭/蛾/发/噶/哈/击/喀/垃/妈/拿/哦/啪/期/然/撒/塔/挖/昔/压/匝）比较，得出每个汉字的声母。已在 Node 22 实测：`英伟达→ywd`、`贵州茅台→gzmt`、`腾讯控股→txkg`、`比特币→btb`。已知偏差：多音字按单字主读音（`工商银行→gsyx`），提供 `PINYIN_OVERRIDES` 覆盖表按需修补。**不引入新依赖**。
- `search/fuzzy.ts`：`scoreMatch(query, target)` + `rankRows(rows, query)`。评分梯度：代码全等 1000 > 代码前缀 800 > 中文名全等 700 > 代码子串 600 > 中文名前缀 500 > 拼音首字母前缀 450 > 中文名前缀 400 > 代码/名称子序列模糊 100（按跳跃距离扣分）。全不中返回 `null`。
- 数据源只有 `meta.items`（296 项，已在内存），**不发网络请求**：`/api/search` 走币安远程 exchangeInfo，输入时逐字请求会打网络、且离线不可用；命令面板要的是「在全部里找」，本地 296 项足够，且结果稳定可排序。`/api/search`（SearchBox）保持原样不动。

面板交互：`{paletteOpen && <CommandPalette …/>}` 条件挂载。打开时 `setSnapshotPaused(true)`（store 新增字段）→ `applySnapshot` 只更新 `pendingSnapshot` 不 `setState`，于是 `ticks/quoteClock/turnover` 全停，列表不再每秒跳动；关闭时 `setSnapshotPaused(false)` 触发一次 `requestAnimationFrame` 把最新 `pendingSnapshot` 补上（复用现有 rAF 合帧逻辑，抽成 `flushPendingSnapshot()`）。行内价格用 `useWatchTick(key)`（精细订阅）——冻结期间不会产生任何更新，所以既满足「能看到价格」又不违反订阅约束。

键位：`⌘K`/`Ctrl+K` 在 App 全局 handler 的**最前面**处理（早于 `INPUT` 早退分支，否则在过滤框里按 ⌘K 无效），并 `preventDefault()`；`↵` 加载到当前激活槽位（`openCard`）；`⇧↵` 加载并切单图（`openCard` + `setSingleChart(true)`）；`⇥` 循环切换目标槽位 1–4（`setActiveChart`）；`Esc` 关闭；`/` 保持原义（App 既有 handler 负责聚焦过滤框，面板打开时 App handler 直接 early-return，`/` 在面板输入框里就是普通字符）。IME 安全：所有键位处理先判 `event.nativeEvent.isComposing || event.keyCode === 229` 直接返回，避免中文输入法选词回车被当成「执行」。

### C. 异动条（Movers Strip）

放在侧栏 `.watch-scroll` 之上、`.bulk-bar` 之下，高 40px，常驻可折叠（折叠状态进 `uxPrefs`）。

**排序数据来源与「避免每秒重排」**：`MoversStrip` 只订阅 `quoteClock` 与 `turnover`（`quoteClock` 每 `sortEveryMs`=4s 推进一次，`turnover` 与它同步换引用），派生逻辑放在 `useMemo(..., [quoteClock, turnover])` 里，用 `useApp.getState()` 读 `ticks`——与 `GroupedList` 的 `ordered()` 完全同一套路，因此异动条最多 4 秒重排一次，键盘/鼠标不会被搅动。

- **5 分钟涨跌前 3**：直接用 `tick.extra.change_5m`（后端 `app/store.py:210` 已算好，296/296 覆盖），按 `|change_5m|` 降序；`null` 的标的直接不参与（不显示 0）。
- **成交额突增前 2**：`extra.turnover` 是累计口径（加密=滚动 24h 成交额，A股=当日累计成交额，美股=成交量×价），**不能直接排名**（跨市场绝对值不可比，且「累计值」本身不含突增信息）。方案：`search/movers.ts` 提供 `TurnoverTracker`，按 `quoteClock` 每 4s 采样一次 `{key → turnover}`，保留 6 分钟窗口；`delta(now)` = 当前值 − 5 分钟前基准（基准必须落在 [5min, 6min] 区间，否则该项为 `null`，与后端 `change_5m` 的容差口径一致）。展示指标用**无量纲占比**：`surge = Δ5m / max(turnover, ε)`，即「最近 5 分钟成交额占该标的当前累计成交额的比例」，按 `surge` 降序取前 2。这样跨市场可比、且不伪造「2.4 倍」这类需要历史均值分母的数字；`data-tip` 写明口径。
- **「自上次查看以来」摘要**：首次挂载时若 `lastSeenAt` 存在且距现在 > 10 分钟，条上临时替换为摘要：`离开 6 小时 · 3 条提醒触发 · SOXL +3.2%`（离开时长 / `alertEvents.filter(e.ts > lastSeenAt).length` / 当前 `|change_5m|` 最大的标的）。30 秒后或点击 `×` 自动切回常规异动条。`lastSeenAt` 在 `visibilitychange→hidden`、`beforeunload`、组件卸载三处写入。
- **pin**：每项右侧一个 pin 按钮，pin 的标的固定在前、不参与轮换替换，状态进 `uxPrefs`。
- 点击某项 → `openCard(key)`（加载到当前激活槽位，不弹窗、不打断图表）；右侧「全部」→ `setScannerOpen(true)`，复用现有 `ScannerModal`。

---

## 2. 文件清单

### 新增

| 路径 | 作用 |
|---|---|
| `app/market_sessions.py` | 市场时段纯函数：规则表 + `session_for(market, now_ms)` + `all_sessions(now_ms)` |
| `tests/test_market_sessions.py` | 时段计算单测（周末 / 午休 / DST / 未知市场 / 24x7） |
| `web/src/marketBuckets.ts` | `MarketBucket` 类型、`bucketOf(item)`、`RIBBON_MARKETS` 常量（4 个胶囊的 id/中文名/时区标签） |
| `web/src/search/pinyin.ts` | `pinyinInitials()` + `PINYIN_OVERRIDES`（零依赖，`Intl.Collator` 边界比较） |
| `web/src/search/fuzzy.ts` | `scoreMatch()` / `rankRows()` 纯评分与排序 |
| `web/src/search/movers.ts` | `TurnoverTracker`（6 分钟窗口采样 + 5 分钟增量）、`topMovers()` 纯排序 |
| `web/src/uxPrefs.ts` | 两个新持久化 blob 的唯一读写入口：`readMoversPrefs/writeMoversPrefs/readPalettePrefs/writePalettePrefs` |
| `web/src/components/MarketRibbon.tsx` | 顶栏 4 胶囊 + 悬停统计 + 点击/Alt 点击回调 |
| `web/src/components/CommandPalette.tsx` | ⌘K 面板：输入、分组结果、键盘导航、IME 守卫 |
| `web/src/components/MoversStrip.tsx` | 侧栏顶部 40px 异动条 + 摘要 + pin + 「全部」 |
| `web/tsconfig.search-tests.json` | 纯逻辑测试编译配置（`rootDir: src/search`，`outDir: .tmp-search-tests`） |
| `web/scripts/test-search-logic.cjs` | `node --test`：拼音、评分、异动排序、成交额增量 |
| `web/scripts/test-ux-p0.cjs` | 静态门禁：组件存在性、无 `ticks` 全量订阅、`snapshotPaused` 分支、IME 守卫、CSS 变量与动效开关 |

### 修改

| 路径 | 改动 |
|---|---|
| `app/config.py` | 新增 `MARKET_SESSION_SPECS`（每市场时区/口径/source）、`MARKET_SESSION_RULES`（区间表）、`MARKET_SESSION_RULES_COVERAGE_START_MS` |
| `app/main.py` | 新增 `@app.get("/api/market-sessions")`，放在 `/api/market-mode` 附近 |
| `web/src/types.ts` | 新增 `SessionCode` / `MarketSessionRow` / `MarketSessionsPayload`；`SESSION_LABEL` 追加 `unknown: "未知"` |
| `web/src/api.ts` | 新增 `fetchMarketSessions()` |
| `web/src/store.ts` | 新增 `snapshotPaused` / `marketSessions` / `marketSessionsTs` + `setSnapshotPaused` / `refreshMarketSessions`；`applySnapshot` 增冻结分支；抽出 `flushPendingSnapshot()`；`init()` 加 30s 会话轮询与清理 |
| `web/src/storage.ts` | `STORAGE_KEYS` 追加 `movers: "finpulse_movers_v1"`、`palette: "finpulse_palette_v1"` |
| `web/src/components/Header.tsx` | 插入 `<MarketRibbon onFocus={…} />`；`Header` 增加 `onMarketFocus` prop 并透传 |
| `web/src/App.tsx` | `marketFocus` 状态与 `filtered` 过滤；`paletteOpen` 状态与 ⌘K 分支；`MoversStrip` 插入侧栏；`scrollToBucket` 透传给两处 `GroupedList` 并在其中实现定位；`openCard` 记录 recent；有 `marketFocus` 时插入「仅 X · 显示全部市场」chip |
| `web/src/styles.css` | 新增 `.market-ribbon` / `.cmdk-*` / `.movers-strip` 三段样式（含 `data-motion="off"` 与 `prefers-reduced-motion` 守卫） |
| `web/package.json` | `test:static` 追加 `test-ux-p0.cjs`；新增 `test:search` 脚本 |
| `.gitignore` | 追加 `web/.tmp-search-tests/` |
| `docs/PROGRESS.md` | 三项完成后逐项登记（`AGENTS.md` §7） |

---

## 3. 数据结构与接口

### 3.1 `GET /api/market-sessions`（新增，只读）

```jsonc
{
  "server_ts": 1764756000000,          // 服务端毫秒时间戳，前端用于校正时钟偏移
  "coverage_start": 1764547200000,     // 规则表覆盖起点（模块常量，非运行时数据）
  "items": [
    {
      "market": "crypto",              // crypto | us | cn | hk
      "label": "加密",
      "session": "24x7",               // 见枚举
      "next_change_ts": null,          // 下一个时段边界的绝对 epoch ms；null = 无边界或无法判定
      "timezone": "UTC",               // IANA 时区名，前端格式化时间用
      "source": "binance",             // 判定依据来源：binance | rules:us_equity | rules:a_share | rules:hk_equity
      "quality": "derived",            // derived = 规则推算；unknown = 无法判定
      "coverage_start": 1764547200000, // 该行判定所依据规则的覆盖起点
      "detail": null                   // 说明文字（如「未含节假日日历」），无则 null
    }
  ]
}
```

`session` 枚举（与 `app/models.py` 现有常量、前端 `SESSION_LABEL` 对齐）：

| 值 | 含义 |
|---|---|
| `24x7` | 全天候（加密） |
| `pre` | 盘前（美股 04:00–09:30 ET；A股 09:15–09:30 集合竞价；港股 09:00–09:30） |
| `regular` | 连续交易 |
| `post` | 盘后（美股 16:00–20:00 ET；港股 16:00–16:10 收市竞价） |
| `overnight` | 夜盘（当前无市场使用，保留枚举位） |
| `closed` | 休市 / 午休 / 周末 |
| `unknown` | 无法判定（市场未知或 `zoneinfo` 不可用），此时 `next_change_ts` 必须为 `null` |

规则表（`app/config.py`，本地时间，含午休）：

```
us  America/New_York : 04:00-09:30 pre | 09:30-16:00 regular | 16:00-20:00 post | 其余 closed
cn  Asia/Shanghai    : 09:15-09:30 pre | 09:30-11:30 regular | 11:30-13:00 closed(午休) | 13:00-15:00 regular | 其余 closed
hk  Asia/Hong_Kong   : 09:00-09:30 pre | 09:30-12:00 regular | 12:00-13:00 closed(午休) | 13:00-16:00 regular | 16:00-16:10 post | 其余 closed
crypto               : 恒为 24x7，next_change_ts = null
```

周六/周日一律 `closed`，`next_change_ts` = 下一个工作日第一条区间的开始（向前最多搜 8 天）。`next_change_ts` 用 `datetime.combine(date, time, tzinfo=tz).timestamp()*1000` 计算，`zoneinfo` 保证 DST 正确（2026-03-08 之后 ET 09:30 对应 UTC 13:30 而非 14:30）。

### 3.2 前端类型（`web/src/types.ts`）

```ts
export type SessionCode = "24x7" | "pre" | "regular" | "post" | "overnight" | "closed" | "unknown";

export interface MarketSessionRow {
  market: "crypto" | "us" | "cn" | "hk";
  label: string;
  session: SessionCode;
  next_change_ts: number | null;
  timezone: string;
  source: string;
  quality: "derived" | "unknown";
  coverage_start: number | null;
  detail: string | null;
}

export interface MarketSessionsPayload {
  server_ts: number;
  coverage_start: number;
  items: MarketSessionRow[];
}
```

`web/src/marketBuckets.ts`：

```ts
export type MarketBucket = "crypto" | "us" | "cn" | "hk" | "other";
export function bucketOf(item: MetaItem): MarketBucket;
export const RIBBON_MARKETS: { id: Exclude<MarketBucket, "other">; label: string; short: string }[];
```

`web/src/uxPrefs.ts`：

```ts
export interface MoversPrefs {
  version: 1;
  pins: string[];            // 固定的标的 key，最多 8 个
  lastSeenAt: number | null; // 上次离开时刻（ms）
  collapsed: boolean;        // 异动条折叠
}
export interface PalettePrefs {
  version: 1;
  recentKeys: string[];      // 最近加载过的标的 key，最多 5 个
}
export function readMoversPrefs(): MoversPrefs;
export function writeMoversPrefs(patch: Partial<MoversPrefs>): void;
export function readPalettePrefs(): PalettePrefs;
export function writePalettePrefs(patch: Partial<PalettePrefs>): void;
```

（`version !== 1` 或字段类型不符时整体回落默认值，不抛错。）

### 3.3 store 新增字段（`web/src/store.ts`）

```ts
interface AppState {
  // …既有字段不变
  /** 命令面板打开时冻结行情渲染：只更新 pendingSnapshot，不 setState。 */
  snapshotPaused: boolean;
  /** 各市场时段（/api/market-sessions），30s 轮询；失败时保留上一次。 */
  marketSessions: MarketSessionRow[] | null;
  marketSessionsTs: number;
  setSnapshotPaused: (paused: boolean) => void;
  refreshMarketSessions: () => Promise<void>;
}
```

`applySnapshot` 语义（改动点）：

```
applySnapshot(snap):
  pendingSnapshot = snap
  if (get().snapshotPaused) return            // 冻结：不排 rAF，不 setState
  scheduleFlush()                             // 与原实现一致（snapshotTimer 去重）
```

`setSnapshotPaused(false)` 时若 `pendingSnapshot` 非空则 `scheduleFlush()`——一次 rAF 内合并，不会补放历史帧。

### 3.4 纯逻辑接口（`web/src/search/`）

```ts
// pinyin.ts
export function pinyinInitials(text: string): string;
export const PINYIN_OVERRIDES: Record<string, string>;

// fuzzy.ts
export interface SearchTarget { key: string; symbol: string; label: string; initials: string; }
export function scoreMatch(query: string, target: SearchTarget): number | null;
export function rankRows<T extends SearchTarget>(rows: T[], query: string, limit: number): T[];

// movers.ts
export interface MoverInput {
  key: string; symbol: string; label: string;
  change5m: number | null;      // extra.change_5m
  turnover: number | null;      // extra.turnover（累计口径）
  surge: number | null;         // Δ5m / max(turnover, ε)，无 5 分钟基准时为 null
}
export interface MoverRow { kind: "up" | "down" | "surge"; input: MoverInput; pinned: boolean; }
export class TurnoverTracker {
  constructor(windowMs?: number, minGapMs?: number);
  sample(ts: number, values: Record<string, number>): void;
  delta(ts: number): Record<string, number>;   // 只返回基准落在 [5min, 6min] 的 key
}
export function topMovers(rows: MoverInput[], pins: string[], up = 3, surge = 2): MoverRow[];
```

---

## 4. 调用流程

### 4.1 A：点击「美股」胶囊 → 侧栏过滤 + 定位

```mermaid
sequenceDiagram
  autonumber
  actor U as 用户
  participant R as MarketRibbon
  participant H as Header
  participant A as App
  participant S as useApp(store)
  participant G as GroupedList
  participant V as virtualizer

  Note over S: store.init 每 30s 调 refreshMarketSessions()<br/>GET /api/market-sessions → set({marketSessions})
  S-->>R: marketSessions（订阅，30s 级）
  R->>R: 本地 1s 计时器算「距收盘 N 分」<br/>remaining = next_change_ts - (Date.now() + skew)

  U->>R: click「美股」(不带 Alt)
  R->>R: onPointerEnter 时已用 getState() 现算涨跌家数（不订阅 ticks）
  R->>H: onMarketFocus("us", solo=false)
  H->>A: onMarketFocus("us", false)
  A->>A: setTab("all")<br/>setMarketFocus({market:"us", solo:false})<br/>setScrollReq({bucket:"us", nonce:n+1})
  A->>S: tab / marketFocus 变化触发 filtered 重算
  S-->>A: meta + ticks（A 只读一次 getState，不订阅 ticks）
  A->>G: props: sections=filtered 后结果, scrollToBucket={us, n+1}
  G->>G: useEffect(nonce) → flatItems 找首条 bucketOf(item)==="us" 的 row
  G->>V: scrollToIndex(idx, {align:"start"})
  V-->>U: 侧栏滚到美股分组

  U->>R: Alt+click「美股」
  R->>A: onMarketFocus("us", solo=true)
  A->>A: marketFocus.solo = true → writeMoversPrefs 同源的 uxPrefs 写入（跨会话保留）
  A->>R: 其余三个胶囊渲染为「已隐藏」态
```

### 4.2 B：⌘K → 输入 → ↵ 加载到激活槽位

```mermaid
sequenceDiagram
  autonumber
  actor U as 用户
  participant A as App
  participant P as CommandPalette
  participant F as search/fuzzy
  participant S as useApp(store)
  participant W as WebSocket(onmessage)
  participant C as ChartPanel

  U->>A: keydown ⌘K / Ctrl+K
  A->>A: 早于 INPUT 早退分支处理，preventDefault()
  A->>S: setSnapshotPaused(true)
  A->>P: 挂载 <CommandPalette activeChart chartKeys …/>
  Note over S,W: 冻结期间 applySnapshot 只写 pendingSnapshot，<br/>ticks / quoteClock / turnover 全部不变 → 列表不跳动
  P->>S: 读 meta.items（一次性）+ palettePrefs.recentKeys
  U->>P: 输入「nvda」
  P->>P: isComposing 守卫（输入法选词回车不执行）
  P->>F: rankRows(rows, "nvda", 12)
  F-->>P: [{kind:"item",key:"NVDAUSDT.PERP",score:800}, …] + 动作组 + 最近组
  P-->>U: 分组渲染，↑↓ 改 selectedIndex（scrollIntoView block:nearest）
  U->>P: ⇥（切换目标槽位）
  P->>A: setActiveChart((activeChart+1)%4)
  U->>P: ↵（或 ⇧↵）
  P->>A: onPick(key, {single: false|true})
  A->>A: openCard(key) → selectKey + chartKeys[activeChart]=key<br/>并写 recentKeys（最多 5）
  A->>S: setSnapshotPaused(false)
  S->>W: scheduleFlush() → rAF 内应用最新 pendingSnapshot
  S-->>C: ticks 变化 → ChartPanel(memo) 增量 series.update()
  A->>P: paletteOpen=false → 卸载
```

---

## 5. 任务列表（按依赖排序，共 5 个）

> 每个任务完成即跑 `AGENTS.md` §5 门禁，并**单独一个 Git 提交**（§3.3）。

### T01 · 基础设施与共享契约（P0，无依赖）

**文件**：`web/tsconfig.search-tests.json`（新）、`web/package.json`、`.gitignore`、`web/src/storage.ts`、`web/src/types.ts`、`web/src/api.ts`、`web/src/uxPrefs.ts`（新）、`web/src/marketBuckets.ts`（新）

**内容**
- `tsconfig.search-tests.json`：照 `tsconfig.indicator-tests.json` 复制，改 `rootDir: "src/search"`、`outDir: ".tmp-search-tests"`、`include: ["src/search/**/*.ts"]`。
- `.gitignore` 加 `web/.tmp-search-tests/`；`package.json` 加 `"test:search": "tsc -p tsconfig.search-tests.json && node --test scripts/test-search-logic.cjs"`，并把 `test-ux-p0.cjs` 追加进 `test:static`。
- `storage.ts` 加两个 key（`finpulse_movers_v1` / `finpulse_palette_v1`），只放 key，不写逻辑。
- `types.ts` 加 §3.2 三个类型 + `SESSION_LABEL.unknown`。
- `api.ts` 加 `fetchMarketSessions()`（`cache: "no-store"`，与 `fetchHealth` 同风格）。
- `uxPrefs.ts` 实现 §3.2 四个函数：读时校验 `version === 1` 与字段类型，写时 `{ ...current, ...patch, version: 1 }`。
- `marketBuckets.ts` 实现 `bucketOf` / `RIBBON_MARKETS`（不 import `store.ts`，避免把 zustand 拖进任何纯逻辑路径）。

**验收**
1. `cd web && ./node_modules/.bin/tsc --noEmit` 通过。
2. `bucketOf` 对 `BTCUSDT.PERP`→crypto、`NVDAUSDT.PERP`→us、`0700.HK`→hk、`600519.SS`→cn、`XAUUSDT.PERP`→other、`000300.SS`→cn（tag 兜底）。
3. `readMoversPrefs()` 在 localStorage 为空 / 内容损坏 / `version: 0` 三种情况下都返回默认值且不抛错。

### T02 · 后端 `/api/market-sessions`（P0，无依赖，可与 T01 并行）

**文件**：`app/market_sessions.py`（新）、`app/config.py`、`app/main.py`、`tests/test_market_sessions.py`（新）

**内容**
- `config.py`：`MARKET_SESSION_SPECS`（market → `{timezone, mode, source, label}`）、`MARKET_SESSION_RULES`（market → 有序区间表）、`MARKET_SESSION_RULES_COVERAGE_START_MS`（固定常量）。**不要**改动 `MARKET_FRESHNESS_MS`（它在 `store._threshold_ms` 里被行情新鲜度使用）。
- `market_sessions.py`：`session_for(market, now_ms) -> dict`、`all_sessions(now_ms) -> list[dict]`。纯函数、无 IO、无 `await`；`zoneinfo.ZoneInfoNotFoundError` 与其他异常 → `session="unknown"`, `next_change_ts=None`, `quality="unknown"`, `detail` 写原因。
- `main.py`：`@app.get("/api/market-sessions")` → `JSONResponse({"server_ts": now_ms(), "coverage_start": …, "items": all_sessions(now)})`，位置紧邻 `/api/market-mode`。

**验收**
1. `.venv/bin/python -m pytest -q` 全绿；新增用例覆盖：加密 24x7 + `next_change_ts is None`；美股周二 10:00 ET→regular 且 `next_change_ts` = 当日 16:00 ET；美股周六→closed 且 `next_change_ts` = 下周一 04:00 ET；A股 11:45→closed（午休）且 `next_change_ts` = 当日 13:00；港股 12:30→closed 且 `next_change_ts` = 当日 13:00；2026-03-06 与 2026-03-10 同一 ET 时刻的 `next_change_ts` 相差 1 小时（DST）；未知 market → `unknown` + `None`。
2. 手工：`curl -s localhost:8765/api/market-sessions | python -m json.tool` 返回 4 条，字段齐全（`quality`/`source`/`coverage_start` 逐行都有）。
3. 端点内不出现 `httpx` / `await` / 文件读取。

### T03 · store 冻结 + 市场状态条（P0，依赖 T01、T02）

**文件**：`web/src/store.ts`、`web/src/components/MarketRibbon.tsx`（新）、`web/src/components/Header.tsx`、`web/src/App.tsx`、`web/src/styles.css`

**内容**
- `store.ts`：按 §3.3 加字段与 `applySnapshot` 冻结分支；抽出 `flushPendingSnapshot()`；`init()` 内加 `refreshMarketSessions()` 首调 + 30s 轮询，并在返回的清理函数里 `clearInterval`。
- `MarketRibbon.tsx`：4 个胶囊；状态色 `regular→--warning`、`24x7→--info`、`closed→--text-tertiary`、`unknown→--muted`+虚线；悬停统计用 `getState()` 现算（`{涨,跌,平}`）；1s 计时器只驱动自身；`onClick`/`Alt+onClick` 分别回调 `onFocus(market, solo)`。
- `Header.tsx`：`Header` 增 `onMarketFocus` prop，在 `topbar-left` 的 `StatusHub` 之后插入 `<MarketRibbon onFocus={onMarketFocus} />`（`StatusHub` 保留，删掉的是「三源状态点」的心智，不是组件）。
- `App.tsx`：`marketFocus` 状态；`filtered` 的 `useMemo` 里加 `marketFocus` 过滤（`bucketOf`）；`watch-tools` 插入「仅 X · 显示全部市场」chip；`<Header onMarketFocus={…} />`。
- `styles.css`：`.market-ribbon` 段（高度对齐 38px 顶栏、`--text-2xs`、`data-motion="off"` 时禁用过渡）。

**验收**
1. 顶栏出现 4 胶囊，文案形如 `加密 24h` / `美股 盘中 · 距收盘 42 分` / `A股 已收 · 09:30 开` / `港股 已收 · 周一 09:00 开`；四者与 `/api/market-sessions` 返回值逐条一致。
2. 点击「A股」：`tab` 变「全部」、侧栏只剩 A股 标的、列表滚到 A股 位置；再点一次恢复。Alt+点击：其余胶囊变「已隐藏」，刷新页面后仍保持。
3. 数量自检：胶囊口径下 A股/港股/加密/美股 的标的数，与「全部 → 市场」视图对应分组数一致，唯一允许差异是 `000300`（分类表未收录，按 tag 归 A股）。
4. `scripts/bench/a0_frontend.py` 对比 `App` render/分钟，不劣于基线；`MarketRibbon` 在 tick 更新时 render 次数为 0。
5. `node --test web/scripts/test-topbar.cjs` 仍通过（`StatusHub` 断言未被破坏）。

### T04 · 命令面板 ⌘K（P0，依赖 T01、T03）

**文件**：`web/src/search/pinyin.ts`（新）、`web/src/search/fuzzy.ts`（新）、`web/src/components/CommandPalette.tsx`（新）、`web/src/App.tsx`、`web/src/styles.css`、`web/scripts/test-search-logic.cjs`（新）

**内容**
- `pinyin.ts` / `fuzzy.ts`：按 §1.B 与 §3.4 实现，零 import、零依赖。
- `CommandPalette.tsx`：`role="combobox"` 输入 + `role="listbox"` 结果；三组（标的 / 动作 / 最近）；`aria-activedescendant`；`selectedIndex` 越界收敛；`isComposing` 守卫；`useWatchTick` 显示行内价格（冻结期不更新）。
- `App.tsx`：`paletteOpen` 状态；全局 handler 最前面加 ⌘K/Ctrl+K 分支（`preventDefault`）；`paletteOpen` 时其余快捷键 early-return；`openCard` 内追加 `recentKeys` 写入（去重、最多 5）；`onPick(key, {single})` 实现 `↵`/`⇧↵`；`⇥` 调 `setActiveChart`。
- `styles.css`：`.cmdk-*` 段（面板居中、`backdrop-filter` 走既有 `--panel`、`data-motion="off"` 关闭淡入）。

**验收**
1. `cd web && ./node_modules/.bin/tsc -p tsconfig.search-tests.json && node --test scripts/test-search-logic.cjs` 全绿；用例含 `pinyinInitials("英伟达")==="ywd"`、`scoreMatch` 的 8 档梯度、`rankRows` 稳定排序。
2. `⌘K` 与 `Ctrl+K` 在过滤框内也生效；`/` 仍是聚焦过滤框，面板内 `/` 是普通字符。
3. 打开面板后连续观察 10 秒：结果列表位置与价格完全静止（行情已冻结）；`Esc` 关闭后价格立刻跳到最新。
4. 中文输入法下输入 `nvda` 拼音候选词按 `↵` 只上屏、不执行。
5. 按 `⇥` 三次后按 `↵`，加载目标槽位与 `slot-switch` 高亮一致；`⇧↵` 后布局变单图。

### T05 · 异动条 + 静态门禁 + 收尾（P0，依赖 T01、T03、T04）

**文件**：`web/src/search/movers.ts`（新）、`web/src/components/MoversStrip.tsx`（新）、`web/src/App.tsx`、`web/src/styles.css`、`web/scripts/test-ux-p0.cjs`（新）、`docs/PROGRESS.md`

**内容**
- `movers.ts`：`TurnoverTracker`（窗口 6 分钟、最小间隔 4s、基准区间 [5min, 6min]）+ `topMovers`（pin 优先、`null` 不参与）。
- `MoversStrip.tsx`：只订阅 `quoteClock` / `turnover`；`useMemo` 内 `getState()` 派生；摘要模式；pin；折叠；「全部」→ `onOpenScanner`；`visibilitychange`/`beforeunload`/卸载写 `lastSeenAt`。
- `App.tsx`：`<MoversStrip onPick={openCard} onOpenScanner={() => setScannerOpen(true)} />` 插在 `.watch-scroll` 之前；`GroupedList` 增 `scrollToBucket` prop 并在 `useEffect` 内做谓词定位（两处调用点都传）。
- `test-ux-p0.cjs`：静态门禁断言（见 §7 风险清单的每条都有对应用例）。

**验收**
1. `node --test scripts/test-search-logic.cjs scripts/test-ux-p0.cjs` 全绿。
2. 异动条最多 4 秒变化一次；`change_5m` 为 `null` 的标的不出现（不显示 `0.00%`）；运行 1 分钟内不出现「放量」项（基准不足），5 分钟后出现。
3. 点击异动项 → 当前激活槽位换图、不弹窗；「全部」→ `ScannerModal` 打开且排序能力不变。
4. pin 一项后刷新页面仍在最前；折叠状态、`lastSeenAt` 均持久化。
5. 首次进入（间隔 > 10 分钟）显示 `离开 N 小时 · N 条提醒触发 · SYM +x.xx%`，30 秒后自动回到常规条。
6. 全量门禁：`.venv/bin/python -m pytest -q`、`tsc --noEmit`、`tsc -p tsconfig.indicator-tests.json`、`node --test web/scripts/indicator-tests.cjs`、`tsc -b && vite build`、`node --test web/scripts/test-topbar.cjs` 全部通过。

---

## 6. 共享知识 / 跨文件约定

**命名**
- 市场桶：`MarketBucket = "crypto" | "us" | "cn" | "hk" | "other"`；`other` 永不出现在胶囊里，只用于过滤兜底。
- 时段值：后端字符串与前端 `SessionCode` 逐字一致，不另立映射表（避免两处枚举漂移）。
- store 字段命名：`snapshotPaused`（冻结渲染）与既有 `sortFrozen`（冻结列表排序）**不可混用**，注释里写清区别。
- 回调签名：`onFocus(market: MarketBucket, solo: boolean)`；`onPick(key: string, opts?: { single?: boolean })`。

**CSS 变量（只用变量，不硬编码颜色）**
- 盘中 `var(--warning)`、24h `var(--info)`、已收盘 `var(--text-tertiary)`、未知 `var(--muted)` + `1px dashed var(--line)`。
- 涨跌一律走既有 `--up` / `--down`（受 `data-updown` 控制），**不要**用红绿表示市场状态（红绿已被涨跌占用）。
- 新段样式必须带：`html[data-motion="off"] .cmdk-panel { transition: none; }`、`@media (prefers-reduced-motion: reduce) { … }`。

**文案（中文，与现有风格一致）**
| 位置 | 文案 |
|---|---|
| 胶囊 · 盘中 | `盘中 · 距收盘 {n} 分` |
| 胶囊 · 盘前 | `盘前 · 距开盘 {n} 分` |
| 胶囊 · 盘后 | `盘后 · 距结束 {n} 分` |
| 胶囊 · 已收盘 | `已收盘 · {HH:MM} 开`（距现在 > 24h 时前缀周几：`周一 09:00 开`） |
| 胶囊 · 24h | `24h` |
| 胶囊 · 未知 | `时段未知` |
| 胶囊悬停 | `{涨} 涨 / {跌} 跌 / {平} 平 · {下次边界说明}` |
| 过滤 chip | `仅 {市场} · 显示全部市场` |
| 面板空输入 | 分组标题：`最近` / `动作` |
| 面板占位符 | `搜索代码 / 名称 / 拼音首字母` |
| 面板页脚 | `↑↓ 选择 · ↵ 加载 · ⇧↵ 单图 · ⇥ 换槽位 · Esc 关闭` |
| 异动条标题 | `异动` / 指标标签 `5m`、`放量` |
| 异动条摘要 | `离开 {时长} · {n} 条提醒触发 · {符号} {涨跌幅}` |
| 异动条空态 | `积累中：需要 5 分钟成交额基准` |

**持久化 key**
| key | 结构 |
|---|---|
| `finpulse_movers_v1` | `{ version: 1, pins: string[], lastSeenAt: number|null, collapsed: boolean }` |
| `finpulse_palette_v1` | `{ version: 1, recentKeys: string[] }` |

均只通过 `web/src/storage.ts` 的 `readJson`/`writeJson` 访问（`uxPrefs.ts` 是唯一调用点）。

**性能约定（写给工程师的红线）**
1. 三个新组件里出现 `useApp((s) => s.ticks)` 或 `Object.entries(s.ticks)` 即视为回归。
2. 派生一律 `useMemo(..., [quoteClock, turnover])` + `useApp.getState()`。
3. `MarketRibbon` 的 1s 计时器只能 `setState` 自己的 `now`，不得写 store。
4. 新增 `memo`：`MoverChip`、`PaletteRow` 各自 `memo`，比较函数按 `key`/`pinned`/`selected`。
5. 异动条与面板的列表长度上限：异动条 5（+pin ≤8）、面板 12。

---

## 7. 待明确事项（需主理人拍板，≤5）

1. **Alt+点击的持久化**：我按「只保留该市场 = 记住」处理，写入 `uxPrefs` 跨会话保留，并配「仅 X · 显示全部市场」chip 防迷路。若认为过滤器不应持久化，改为会话内状态即可（去掉 `writeMoversPrefs` 调用，其余不变）。
2. **「成交额突增」的口径**：设计稿写 `放量2.4x`。倍率需要「历史 5 分钟均值」做分母，加密（滚动 24h）与 A股（当日累计）分母含义不同，硬算会得到不可比的数字。我改为无量纲占比 `Δ5m ÷ 累计成交额`，展示为 `放量 2.4%`。若坚持 `x` 口径，需要后端为每个市场额外维护 5 分钟成交额基线（会动 `app/store.py` 热路径，我建议不做）。
3. **胶囊点击是否应改写 `allView`**：我选择不改（避免隐式覆盖用户的分组偏好），滚动用谓词定位。若希望点击后强制进入「市场」分组视图，只需在 `App.tsx` 的 `onMarketFocus` 里加一行 `setAllView("market")`。
4. **`000300` 的分类归属**：分类表未收录，胶囊口径按 `tag` 归 A股，「全部 → 市场」视图归「欧洲及其他」。可选动作：把它补进 `scripts/build_classification.py` 后重新生成（会改动 `classification.generated.json`，属于额外提交）。我按「接受差异 + 验收里显式核对」处理。
5. **`StatusHub` 是否保留**：设计稿说胶囊「替代现在的三源状态点」。我保留 `StatusHub`（数据源在线数/健康入口是排障刚需），只把胶囊插在其右侧。若要求完全替代，需要把健康入口迁移到别处，风险更大。

---

## 8. 风险与回归点

| 风险 | 触发场景 | 缓解 / 回归用例 |
|---|---|---|
| `tab` 切换被污染 | 胶囊点击写 `tab="all"`，`App` 有 `useEffect([tab])` 会清空 `selectedCards` 并 `setSortFrozen(false)` | 断言点击胶囊后批量选择态归零是预期行为；`test-ux-p0.cjs` 断言 `marketFocus` 不写 `prefs.tab` |
| 过滤与 `/` 查询叠加 | 用户先点 A股胶囊再在过滤框输入 | `filtered` 里先应用 `marketFocus` 再应用 `query`，chip 显示两个条件都生效；`Esc` 只清 `query`，不清 `marketFocus`（chip 才是清除入口） |
| Alt+点击与拖拽冲突 | 列表行本身有 `onDragStart`；Alt 是浏览器/系统手势键 | 胶囊是 `button`，不在拖拽区；`onClick` 里读 `event.altKey`，不监听全局 Alt |
| 快捷键与输入框冲突 | 在过滤框/面板输入框里按 `1–4`、`f`、`Esc` | 既有 `INPUT/TEXTAREA/SELECT` 早退分支保留；⌘K 分支提前到早退之前；`paletteOpen` 时 App handler 其余分支 early-return |
| IME 输入法误触发 | 中文输入法选词按 `↵`/`⇥` | `event.nativeEvent.isComposing \|\| event.keyCode === 229` 直接返回；`test-ux-p0.cjs` 静态断言该守卫存在 |
| 冻结行情后忘记恢复 | 面板异常卸载、组件抛错 | 冻结/恢复都放在 `App` 的 `paletteOpen` effect 里（`open → pause`、`cleanup → resume`），不放在面板内部；`ErrorBoundary` 不会吞掉 effect cleanup |
| 冻结期间丢失快照 | `pendingSnapshot` 被 `ws.onclose` 清空 | 与既有断线逻辑一致：`onclose` 清空 + `connected:false`，恢复时用下一帧快照；不补历史帧 |
| 异动条每秒重排 | 误把 `fiveMinute`/`ticks` 放进依赖 | 依赖只允许 `[quoteClock, turnover]`；`test-ux-p0.cjs` 断言 `MoversStrip.tsx` 不出现 `s.ticks` / `s.fiveMinute` |
| 成交额基准不足时显示 0 | 冷启动 1 分钟内 | `delta()` 只返回基准落在 [5min,6min] 的 key；无值即 `null` → 不渲染该项；空态文案「积累中」 |
| 虚拟列表定位失效 | 目标分组被折叠 / 过滤后无该市场标的 | `scrollToIndex` 前先判 `idx >= 0`；找不到就不滚（不抛错）；折叠状态下 `flatItems` 无该行，因此不会误滚 |
| 时区/DST 判断错误 | 美股夏令时切换周 | `tests/test_market_sessions.py` 用 2026-03-06 vs 2026-03-10 断言 `next_change_ts` 相差 1 小时 |
| 新端点拖慢事件循环 | 无（纯算术，无 IO） | 端点内禁止 `httpx`/`await`/文件读取，代码评审时逐条确认 |
| 顶栏溢出 | 4 胶囊 + 时钟 + 3 按钮在 1024px 宽 | 复用既有响应式断点：`@media (max-width: 1024px)` 胶囊只留 `short` 标签（`加密/美股/A股/港股` + 状态点），`760px` 以下只留状态点 |
| 既有静态门禁失败 | `test-topbar.cjs` 断言 `Header` 里 `action-btn` 恰好 3 个、`StatusHub` 存在 | 胶囊用独立类名 `.market-ribbon`，不复用 `action-btn`；`StatusHub` 保留 |
| 设置/提醒/扫描器弹窗与面板互斥 | 面板打开时按 ⌘K 再次打开 | `paletteOpen` 为幂等布尔；`ScannerModal`/`SettingsModal` 打开时 ⌘K 仍可打开面板（面板在最上层 `z-index`），Esc 逐层关闭：面板先关，再关弹窗 |

**未验证项（如实标注）**：Electron 打包后 `Intl.Collator("zh-Hans-CN")` 的 ICU 行为、Windows 11 上 `⌘K` 与系统菜单加速键的冲突、`prefers-reduced-motion` 在 Electron 的实际生效情况——需在真机手工确认，不得在文档里声称已验证。
