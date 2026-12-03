# FinPulse 系统审计报告

日期：2026-12-03  
范围：`app/`（FastAPI、数据源、K 线库、指标引擎）、`web/src`（React 终端）、运行中的 `finpulse-backend`、SQLite、systemd/CI/依赖  
方法：静态阅读 + 只读运行态探测（curl / sqlite3 RO / journalctl / /proc）+ 定向测试；四个维度（后端、前端、指标、运维）并行审计后交叉复核  
结论口径：**只写当前代码仍然成立的问题**；已知并已修复的项不重复计入

---

## 0. 摘要

系统整体完成度较高：真实交易守卫有效、K 线本地优先与缺口修复链路完整、指标双实现有 golden fixture、前端虚拟滚动与结构共享到位。**真正需要优先处理的是数据正确性，而不是 UI。**

| 级别 | 数量 | 主题 |
|---|---|---|
| **P0** | 3 | 1W/1M/1Y 周期数据混入日线；CVD 增量状态漂移；股票 K 线缺列补 0 产出假指标 |
| P1 | 12 | 指标配置错位/覆盖、图表指标绕过状态机、全量重算、缓存失效缺失、事件循环阻塞、修复队列不收敛、运维与可观测性缺口 |
| P2 | 12+ | 前端分包/懒加载、高频 `getComputedStyle`、可访问性、API 契约、文档漂移、日志与备份 |

**最值得先做的三件事**

1. 修正 1W/1M/1Y 数据并重建本地库（当前图上显示的是"日线冒充周/月/年线"，且日线与周线混在同一序列）。
2. 修 CVD 的 `step()` 副作用（前后端同源），否则 CVD 副图会随每次 tick 单调漂移。
3. 禁止股票 K 线用 0 填充缺失的成交额/主动买入列，并让指标在缺列时返回 `insufficient` 而不是 `ok`。

本轮已完成的修复见 §5（周期切换锁等待、静态测试门禁）。

---

## 1. P0（正确性 / 数据真实性）

### P0-1 1W / 1M / 1Y 图表数据错误：日线被当作周/月/年线，且同一序列混排

**证据（实测）**

```text
GET /api/klines?symbol=BTCUSDT&interval=1w&limit=300
→ 300 根，X-Tboard-Kline-Source: binance-local
→ 相邻时间戳差：全部为 1 天
→ 末 4 根：2026-11-29 Sun / 11-30 Mon / 12-01 Tue / 12-02 Wed
```

本地库同样如此：

```text
BTCUSDT futures 1w: 1320 行 = 1097 根日间隔 + 221 根周间隔（source: rest + archive）
BTCUSDT futures 1M: 1149 行 = 1097 根日间隔 + 月度间隔
BTCUSDT futures 1y: 1831 行 = 1827 根日间隔 + 极少数年间隔
```

**根因**

- 归档分片对 `1d/3d/1w/1M/1y` 统一按 `source_interval="1d"` 下载（`app/sources/futures_klines.py:62-77`），但 `history()` 落库时按**请求的 interval** 原样写入：`stage_bars(symbol, interval, rows)`（`app/sources/futures_klines.py:444-450`），没有先聚合。
- 只有 `ContractFeed.bars()` 在返回前调用 `group_days()`（`app/sources/futures_klines.py:891-895`），所以**内存/WS 路径正确，本地库路径错误**。
- `/api/klines` 本地优先直接返回 `load_recent` 原始行（`app/main.py:904-916`、`app/kline_db.py:326-342`），绕过了 `group_days`。

**影响**

- 1W/1M/1Y 图表周期语义错误；指标（EMA/ATR/VWAP 等）按错误周期计算；健康徽标持续报 `bad_timestamps/partial`。
- `1M`/`1y` 的 WS 收盘时间按固定 +30 天/+365 天计算（`app/sources/futures_klines.py:794`），与真实月/年边界不一致。
- 用户若按周线做判断，实际看到的是日线。

**修复方向**

1. 落库前按目标 interval 聚合（`group_days`），或只存 `source_interval` 并在读取时聚合；两条路径二选一，不要双写。
2. `_local_bars` 对 `3d/1w/1M/1y` 增加读取侧聚合兜底，防止历史脏数据继续外泄。
3. 一次性重建：删除 `bars` 中 `interval IN ('3d','1w','1M','1y')` 的行，从 `1d` 聚合重建；无 `1d` 的标的按需回源。**操作前备份 `kline.db`。**
4. 补 `group_days` 单测 + 1w/1M/1y 端到端测试（当前 `group_days` 无任何测试，现有 106 个定向测试全部通过也拦不住该 bug）。

**验收**：`/api/klines` 对 1w 返回的相邻间隔只允许 7 天（允许停牌/缺口）；1M 为 28-31 天；1y 为 365/366 天；DB 中不再有混合间隔。

---

### P0-2 CVD 的 `step()` 带副作用，未收盘/同根修正会重复累加

**证据**

```python
# app/indicators/cvd.py:44-52
delta = 2.0 * taker - total
self._cumulative += delta
return None, self._cumulative
```

`_step` 被状态机的三条路径调用：未收盘 provisional（`app/indicators/base.py:123`）、正常提交（`:232`）、末根修正（`:246`）。每次调用都会永久累加 `_cumulative`，而 `_step` 约定应是纯函数。

只读探针（10 根 K 线，每根先 `closed=False` 再 `closed=True`）：

```text
CVD 末值 = 40.0，批量参考 = 20.0
warmup 后对末根做一次 tick 修正：22.0，应为 21.0
```

TS 实现相同（`web/src/indicators/compute/cvd.ts:52`），且图表层每根 K 线都以 `closed=true` 提交（`web/src/indicators/chartIndicators.ts:139,149`），会把每个 tick 的修正都算成一次新的累加，漂移更快。

**影响**：CVD 副图（"合约资金"预设默认包含）随行情 tick 单调偏离，方向性结论不可用；这是当前指标系统最严重的正确性缺陷。

**修复方向**

- `_step` 改为纯函数：`state` 保存累计值，返回 `(new_state, value)`；provisional 只派生、不写回；`_correct_last` 从 `_state_prev` 重算。
- `same_bar()` 纳入 `quote_volume / taker_buy_base / taker_buy_quote`（`app/indicators/types.py:88-90`、`web/src/indicators/types.ts:46-54`），否则 taker 变化但 OHLCV 相同的修正无法被识别。
- 指标 `version` +1，补 CVD provisional / tick 修正 / 同根 taker 变化的回归测试，并重新生成 fixture。

**验收**：同一批 K 线「逐根 closed=False 再 closed=True」与「一次性批量」末值完全一致；图表每次 tick 更新后 CVD 不再单调漂移。

---

### P0-3 股票 K 线缺列补 0，派生指标输出伪造值且 `quality=ok`

**证据**

```text
GET /api/klines?symbol=600519&interval=1d&limit=5
→ [ts,o,h,l,c,volume, closeTime, 0, 0, 0, 0, 0]
                                     ↑ 成交额/笔数/主动买入全部为 0
```

- `app/sources/stock_cn.py:176-179` 与 `app/sources/stock_global.py:157-161` 把无法获得的列硬编码为 `0`，`volume` 也用 `_num(...) or 0.0`。
- `app/indicators/types.py:73-83` 的 `from_binance_row` 用 `_f(1) or 0.0`，把缺失 OHLCV 也变成 `0`，与同文件注释"缺失填 None"相反。
- CVD 用 `2*taker-total`：股票行 `taker=0, total=volume` → 累计出 `-volume` 的假 CVD；`quality` 只检查 K 线完整率（`app/main.py:1180-1181`），仍报 `ok`。

**影响**：对 A股/美股/TradFi 启用 CVD、主动买卖量相关指标会得到方向性错误结论，直接违反 AGENTS §3.2「缺失一律 null，禁止 0 填充」「数据不足返回 insufficient」。

**修复方向**

- `stock_cn/stock_global/okx` 行缺失列写 `None`；`volume` 缺失也写 `None`，不要 `or 0.0`。
- `from_binance_row` 保留 `None`，OHLC 缺失的行应被过滤或标 `insufficient`。
- 指标质量映射：taker 缺失时 CVD 返回 `insufficient/unsupported`，不得返回全 0 序列 + `ok`。
- 前端 `cvd.ts` 已按 `== null` 判断，修好后端即可生效；补股票 K 线的指标测试。

**验收**：股票 K 线 JSON 第 7-11 列为 `null`；CVD 在股票上显式返回 `insufficient`，健康面板同步显示原因。

---

## 2. P1（稳定性 / 性能 / 体验）

| ID | 问题 | 关键证据 | 影响 | 建议 |
|---|---|---|---|---|
| P1-1 | 指标配置按「图槽」加载而不是按「标的+周期」，切换后仍用旧配置，并会覆盖新 key 的已存配置 | `Chart.tsx:255-257` 只在挂载时 `loadConfig`；`Chart.tsx:285-287` 每次 key/interval 变化都 `saveConfig` | 用户已保存的指标配置被静默覆盖（数据丢失）；BTC 的 EMA 带到 ETH | `useEffect` 在 `[slot,item.key,mode,interval]` 变化时 `setIndicatorConfig(loadConfig(...))`，并用 ref 防止首帧 save 覆盖 |
| P1-2 | 「绿涨红跌」切换后图表不变色；提醒线/成本线颜色硬编码 | 图表只订阅 `theme`（`Chart.tsx:308`），无 `updown`；`Chart.tsx:640,663,673` 硬编码 `#50d2c1/#5ab8ff/#ff5a5a` | 同屏列表与 K 线涨跌语义相反；违反 AGENTS 4.3 | 订阅 `updown` 并重建/重着色 series；颜色统一走 `palette()` |
| P1-3 | 图表指标层把未收盘 K 线按 `closed=true` 提交；增量路径跳过中间缺口；WS 行缺 taker/quote | `chartIndicators.ts:139,149` 恒传 `true`；`Chart.tsx:552` 对旧 ts 直接 `continue`；`Chart.tsx:593-597` 只填 OHLCV | 指标状态机被绕过，CVD/递归指标可能漂移；WS 期间 CVD 实时值断档 | 使用 provisional 路径；保留 `needsBackfill`；WS 行补齐 taker/quote 字段 |
| P1-4 | 改任一指标（含只改颜色/可见性）触发全部指标全历史 warmup | `chartIndicators.ts:103-109` 配置变化即 `setData`；`:317-355` 对每条线 `warmup(全部 candles)` | 5000~20000 根 × N 条线，一次点击可感知卡顿；违反"视觉配置不进计算路径" | 视觉变更只改 series options；计算配置变化复用增量实例 |
| P1-5 | 指标结果缓存只以末根 OHLCV 为 version，历史修正后返回旧序列；`invalidate()` 无调用方 | `engine.py:131-138`、`engine.ts:150-159`；全仓无 `.invalidate(` 调用 | 历史修正（回补/更正）后指标可能陈旧 | version 纳入历史摘要（如首尾+根数+校验和）或显式失效 |
| P1-6 | VWAP 的 `anchor_ts/sessions` 参数被注册表丢弃 → anchored 模式全 null 仍报 `ok` | `app/indicators/registry.py:61-74,118-149`；`vwap.py:135` fallback 标志无人消费 | 用户选 anchored/session 得到空图但无提示 | ParamSpec 补齐参数；空结果升级 `partial/insufficient` |
| P1-7 | 事件循环内同步做重活：`ContractFeed` 初始化全量读库、`_merged_rows` 合并排序、`detect_gaps_in` 分析、强平 WS 回调同步写 SQLite | `futures_klines.py:696-710,875-889`；`main.py:819-852`；`derivatives.py:434-459` | 单次切图 >100ms 停顿；高波动时强平写放大为秒级卡顿 | 读库/合并/分析放 `to_thread`；强平队列化批量 flush；`DerivativeStore.prune()` 接线 |
| P1-8 | 修复队列"部分成功"路径无法收敛，同一窗口反复重试 | `kline_repair.py:167-196`；实机 `ANTUSDT 1d` 缺 902 根，30/60/120/240s 重试，`attempts=4` | 无效 REST 请求与日志噪音持续数十分钟 | `enqueue_repair` 三态化；"剩余窗口==原窗口"或空取数视为终态 |
| P1-9 | 1Y 的增量同步直接向币安请求 `interval=1y`（REST 不支持），游标用固定步长 | `main.py:845-852` → `futures_klines.py:585-594,471-484`；主路径明确把 1y 翻译为 1M | 每次本地命中后产生一次无效请求（weight=10），400 被静默吞掉 | 1y 走 1M + 聚合；游标用 `expected_next` |
| P1-10 | 多个只增不淘汰的缓存/映射 | `kline_health_cache` 只写不删（`main.py:2264-2270`）；`FeedCache.meta` 不随 history 裁剪（`futures_klines.py:191-197`）；快照 179KB/s/客户端 | 长跑内存缓慢增长；WS 序列化占 CPU | LRU + TTL；meta 随窗口裁剪；快照改增量或降频 |
| P1-11 | 运维闭环缺失：418 复跑未做、SIGKILL 停机、无备份、CI 不跑测试、无指标/告警 | 见下 | 故障只能人工发现；恢复需重拉 190 万根 K 线，可能再次触发 418 | 见 §4 路线图 |
| P1-12 | 前端请求无超时/退避/页面隐藏降频；WS 固定 2s 重连 | `api.ts:124-128` 无 timeout；`Chart.tsx:570-576` 固定 5s；`store.ts:357` 固定 2s | 后端异常时 4 图持续打满；后台标签页仍全速轮询 | 统一 `AbortSignal.timeout` + 指数退避 + `visibilitychange` 暂停 |

补充（P1-11 明细）：

- 24h 日志中 `封禁` 450 条、`400 Bad Request` 537 条（集中 17-19 时）；T7 60 分钟测试在 52 分钟触发真实 418，修复后**完整复跑未执行**。
- systemd drop-in 使用 `KillSignal=SIGKILL` + `TimeoutStopSec=5`，注释承认 lifespan 收尾会卡 40s+；48h 内约 58 次服务启动（含开发重启），中位运行 247s，无 >3h 连续运行依据。
- `kline.db` 386MB、190 万根；唯一备份 23MB（约为当前 1/17），无定期备份/恢复演练。
- 唯一 CI 是 `build-windows.yml`（打 tag 才跑），不跑 pytest / tsc / node test / static test。
- 无 Prometheus/Sentry/慢请求日志；journal 161MB / 上限 200MB，access log 约 2.3 行/秒。

---

## 3. P2 与 Quick Wins

### 前端性能

- **单 JS chunk 764KB**（gzip 232KB），lightweight-charts、lucide、@tanstack 全在主包；`ScannerModal/CommandPalette/IndicatorPicker/IndicatorJudge` 静态 import（`App.tsx:20-24`、`Chart.tsx:10-18`）。建议 `manualChunks` + `React.lazy` 弹层。
- **`palette()` 每次调用 `getComputedStyle`**（`Chart.tsx:139-149`），而 WS 每根 K 线都会调用一次；`marketInfo()` 每 tick `new Intl.DateTimeFormat`（`Chart.tsx:188`）。改成模块级缓存 + formatter 复用，低风险收益明显。
- **OI 副图切周期后空白**：取 OI 的 effect 依赖只有 `[hasOiPane,item.symbol]`（`Chart.tsx:290-303`），layer 在 `[item.key,interval]` 变化时重建，`oiPoints` 丢失且不重拉。
- **IndicatorPicker 改周期后编辑区消失**：`IndicatorPicker.tsx:182-186` 改 period 时同时改 id，`editingId` 仍旧值（`:55-70`）。
- **字体子集**：`web/dist` 11MB，194 个 woff2；只保留实际使用的 regular/bold 子集可显著减小安装包。

### 可访问性 / 体验

- 列表/卡片行是 `<div onClick>`，无 `role/tabIndex/onKeyDown`（`App.tsx:328,658-670,955`）。
- 模态无 Esc 关闭/焦点陷阱（`ScannerModal.tsx:105`、`App.tsx:1185,1264`、`AlertModal.tsx:76`）。
- 提醒 Toast 无 `aria-live`（`App.tsx:1328-1337`）。
- 异步失败静默：`remove/hideFromAll` 无 try/catch；`addAlert/updateAlert` 失败返回 null，弹窗不检查。

### API / 契约

- `/api/indicators/snapshot`、`/api/indicators/events` 缺 `quality/source/coverage_start`（AGENTS §4.4），且 `spot` 写死 `False`（`main.py:1230,1343`），现货标的会跨市场取数。
- 非法指标参数（如 `names=vwap:upper_1`）抛 `ValueError` → **500**（实测）；应 400。
- `POST /api/real/order` 空 payload 实测 **500**（`qty=float(None)`），应 400。
- 前端仍请求已不存在的 `/api/futu-klines`（`web/src/api.ts:121-123`），实测 404。
- `/api/klines` 5000 根 544KB 未压缩；本地使用无碍，远程/Electron 可加 gzip。

### 数据 / 指标文档

- `INDICATOR_FORMULAS.md` 声称是唯一口径源，但**没有 CVD/Swing/BOS/CHoCH/FVG 章节**；RSI 文档版本 1、代码版本 2；`INDICATOR_FINAL_REPORT.md` 又写 2。三处不一致。
- golden fixture 只有 SMA/EMA/RSI/ATR/ATR%/VolumeMA/VWAP(day_utc)/RVOL；无 CVD/SMC/VWAP 带宽/session；无 Python↔TS 自动交叉校验（bench 需手工 tsc）。
- `IndicatorPool` 是死代码；`_evict` 是 FIFO 而非 LRU；20000 根暖机无性能基线（5000 根 40.9ms / 20000 根 167.2ms，实测）。

### 运维 / 安全（本机个人工具，风险有限）

- WS 握手对任意 Origin 仅告警（`main.py:2406-2415`）；`FINPULSE_STRICT_ORIGIN` 默认 0。任意网页可连本机 WS 读公开行情（无写能力）。
- Electron 默认 `--no-sandbox`；`contextIsolation=true/nodeIntegration=false` 与外链白名单已正确；响应缺 CSP。
- systemd 沙箱全关（`ProtectSystem=no`、`ProtectHome=no`、`NoNewPrivileges=no`），`NOFILE` soft 1024。
- `pyproject` 版本 0.1.0 vs `web/package.json` 2.0.0；无 tag/CHANGELOG；`/api/health` 无 version/commit。
- 未入库的 drop-in（`news-db.conf`）承载 SIGKILL 与资讯目录，按 README 重装会丢失行为。
- `.env` 600 且未入库；legacy `~/.config/tboard` 目录 755、`derivatives.db/paper_trading.json` 644。
- 残留 `kline.db.bak-*` 30MB 未清理；yfinance 对 `$ANT/$NVDA` 报 "possibly delisted"（映射问题）。

---

## 4. 优化路线图

| 波次 | 内容 | 预计 | 价值 |
|---|---|---|---|
| **W0（已完成）** | 切换周期锁等待；图卡头部整理；静态测试门禁修复 | 已完成 | 已消除 5-6s 卡顿；测试恢复可信 |
| **W1（先做）** | P0-1 周期聚合 + 数据重建；P0-2 CVD 纯函数化；P0-3 缺列改 null；每条补测试 | 1-2 天 | 修正错误行情/指标，避免错误决策 |
| **W2** | P1-1 配置按标的重载；P1-3 provisional/缺口；P1-4 视觉变更不重算；P1-5 缓存失效；P1-7 事件循环减负；P1-8/9 修复队列收敛 | 2-4 天 | 正确性 + 明显降低 CPU/延迟 |
| **W3** | 备份 timer + 备份演练；CI 跑 pytest/tsc/static；/metrics 与慢请求；日志降噪；NOFILE/沙箱；版本号与 build sha | 1-2 天 | 故障可发现、可恢复、可回滚 |
| **W4** | 分包 + 懒加载；palette/Intl 缓存；a11y；API 契约；文档补齐 CVD/SMC；跨语言指标 CI | 2-3 天 | 体验与长期可维护性 |

### W1 具体顺序建议

1. `group_days` 单测 + 归档落库聚合 + 读取侧兜底（先写测试复现 1w 日线混排）。
2. 备份 DB → 清理 `3d/1w/1M/1y` → 从 `1d` 重建 → 校验相邻间隔。
3. CVD 纯函数化（Python + TS 同步）→ version +1 → fixture 重新生成。
4. 股票源缺列改 `None` → 指标质量映射 → 前端验证 `insufficient` 提示。

---

## 5. 本轮已完成的修复（对照）

| 提交 | 内容 | 实测 |
|---|---|---|
| `0ece8a4` | 健康接口去掉全库扫描；本地部分历史快速返回；周期化请求窗口；单图只挂当前图 | 单图切换 48-298ms；四图 60-545ms；空闲 CPU ~100% → ≈0% |
| `d2faa50` | 图卡头部三行收敛为两行，去除重复来源/健康度 | 每张图多出约 18px 绘图高度 |
| `26208db` | 修复 `test-chart-head` / `test-kline-health` 静态断言漂移 | `npm run test:static`：68 passed（此前 5 failed） |

---

## 6. 验证与数据来源

- 后端：`.venv/bin/python -m pytest -q` → **392 passed**（2026-12-03）。
- 前端：`tsc --noEmit`、`tsc -p tsconfig.indicator-tests.json`、`vite build`、`node --test web/scripts/indicator-tests.cjs`（23 passed）、`npm run test:static`（68 passed）。
- 运行态：`/api/klines` 5000 根 61ms/544KB；`/api/kline-health` 3ms；WS 每客户端 ~245KB/s（snapshot 179KB，约 1 次/秒）；后端 RSS 425-448MB、CPU 20% 左右（含浏览器轮询）。
- 数据：`kline.db` 386MB、1,922,601 根；1w/1M/1y 混排间隔已用只读 SQL 复核；600519 K 线零填充已用 curl 复核；`bad names`/空下单 500 已用 curl 复核。

## 7. 限制

- 未运行浏览器帧率/火焰图；P1-3、P1-12 的量级为代码推算，建议用 `window.__FINPULSE_PERF__` 与 React Profiler 复测。
- 未做联网 CVE 核验；依赖结论仅基于版本清单。
- 本轮**未修改** P0/P1 代码；P0-1 的数据重建涉及删除/重写本地库，应先备份并单独提交。
- 运维启动次数包含开发期人工重启，不能全部视为崩溃。

---

## 8. 修复进度（2026-12-03 实施）

### P0 — 全部完成

| 项 | 提交 | 验收 |
|---|---|---|
| P0-1 1W/1M/1Y 周期聚合 + 本地库重建 | `af245e0` | 1w 相邻间隔仅 7 天；1M 28–31 天；1y 365/366 天；DB 备份 `kline.db.bak-rebuild-20261203-214121` |
| P0-2 CVD `step()` 纯函数化 + same_bar taker | `3bbb9d2` | provisional/批量/末根修正三者一致；Python 7 + TS 7 用例 |
| P0-3 股票/OKX 缺列改 `None` | `79db6ae` | 600519 第 7–11 列为 null；股票 CVD 全 null + `partial` |

### P1 — 已完成

| 项 | 提交/说明 |
|---|---|
| 指标配置按标的/周期重载、不覆盖已存配置 | `bfa0137` |
| 绿涨红跌作用于 K 线；移除硬编码颜色 | `bfa0137` |
| 图表指标层 provisional、缺口回补、WS 12 列 | `bfa0137` |
| 视觉变更不再全量 warmup | `bfa0137`（仅变化指标重建） |
| 指标缓存全历史摘要；`invalidate` 语义 | `32aad91` |
| VWAP anchor/session 参数与 quality 语义 | `32aad91` |
| 事件循环减负（feed 构造/合并/缺口分析/强平写） | `20b060a` |
| 修复队列无进展收敛 | `20b060a`（两次退避后收敛） |
| 1y 不再走原生 REST/WS | `af245e0` |
| health 缓存限长、pending 查询移线程 | `20b060a` |
| 前端超时/退避/隐藏页暂停 | `dcf11c5` |
| API 400 契约、snapshot/events quality/source/coverage、现货推导 | `20b060a` |
| 备份脚本 + CI 测试 + 结构化日志 | `d7a5bb5` |
| 每日备份 timer 安装 + integrity_check 恢复演练 | 本机已安装，`verify_backup.sh` OK |
| systemd 加固实际落地（NOFILE 524288） | `34ad3e4` + 已安装 drop-in |
| `/metrics`（进程/行情/WS/缓存/修复队列） | `5942ac5` |

### W4 — 部分完成

| 项 | 状态 |
|---|---|
| vendor 分包（charts/virtual/icons） | `dcf11c5`，主包 764KB→554KB |
| `palette()`/Intl 缓存 | `bfa0137` |
| OI 副图切周期空白 | `bfa0137` |
| IndicatorPicker 改周期编辑态 | `7124732` |
| 列表/Toast 键盘可达、Esc 关闭 | `7124732` |
| 弹窗焦点陷阱（Tab 循环/恢复焦点） | `71df652` |
| Scanner / CommandPalette 懒加载 | `71df652`（首屏再少约 11KB） |
| 版本号统一 + `/healthz` version/build | `3823ee8` |
| 缺 OHLCV 的 K 线不再进指标（dropped_bars + partial） | `c606915` |
| WS 快照字段级增量（245KB/s → 95KB/s） | `dc093a4` |
| SMC 公式文档（Swing/BOS/CHoCH/FVG） | `26a7d1d` |
| FeedCache.meta 随 history 裁剪；指标结果 LRU | 本轮 |

### 已知限制（不阻塞交付）

- **60 分钟低负载 soak：用户明确要求取消（2026-12-04），不作为验收项。**
  22:04–23:15 窗口 journal 未出现 418/429/封禁；脚本 `scripts/kline_soak_check.py`
  保留为可选工具，默认不执行。
- 字体子集裁剪：dist 仍 11MB / 194 个 woff2（浏览器按 unicode-range 只加载需要的子集，
  但安装包体积未优化；中文字体无法只保留少量子集）。
- 跨进程暖缓存：`shards` 表已持久化已加载分片，重启后不必重下同一批归档；
  剩余优化空间在跨进程内存缓存，属架构项。
- `IndicatorPool` 仍是独立组件、引擎未接入（有单测，不影响正确性）。
- 股票 volume 缺失时前端图表仍按 0 柱渲染（指标侧已过滤并标 partial）。
