# FinPulse 当前状态（权威基线）

日期：2026-12-03  
口径：**以当前代码为唯一事实源**。历史审计快照（`docs/AUDIT-2026-12-01.md`、`docs/UI_AUDIT.md`）不作为待办来源；本表与源码冲突时以源码为准。

## 已实现

| 领域 | 当前事实 | 代码依据 |
|---|---|---|
| 交易边界 | **正式网只读查询；测试网 / 模拟交易可下单**。正式网账户 / 持仓 / 订单查询可用；下单 / 撤单 / 平仓三条端点存在，但正式网一律被守卫拦截（403）。无划转 / 杠杆 / 转账能力。 | `app/main.py` `/api/real/*`；`app/binance_client.py` `_require_trading_allowed()`；`web/src/components/TradingDock.tsx` |
| 数据源 | Binance 永续 / 现货 / TradFi、OKX 公共行情与 K 线备用、腾讯财经 A股/美股/港股报价、Yahoo Finance K 线 / 正股 / 汇率；归档分片缓存与 404/空数据退避重试已接入。 | `app/sources/`、`config/sources.yaml` |
| 指标引擎 | 前端注册表 **14 项**：SMA / EMA / RSI / ATR / ATR% / Volume MA / RVOL / CVD / Swing High / Swing Low / BOS / CHoCH / FVG / VWAP；OI / 强平 / 资金费率仍为规划项。 | `web/src/indicators/registry.ts`（`REGISTRY` 14 项，`PLANNED` = oi/liquidation/funding） |
| 扫描器 | 已实现，正股溢价 / 5m / 24h 涨跌排序，工具栏雷达图标打开。 | `web/src/components/ScannerModal.tsx`、`App.tsx` |
| 健康面板 | 已实现，展示数据源状态 / 延迟 / 消息量 / 缓存命中。 | `web/src/components/HealthDashboard.tsx` |
| 指标判读 | 已实现，多周期（1D / 4H / 1H / 15m / 3m / 1m）指标方向汇总，仅辅助判断，不包装成交易信号。 | `web/src/components/IndicatorJudge.tsx`、`app/indicators/judge.py` |
| 模拟交易面板 | 已实现，模拟账户 / 持仓 / 订单；真实标签下正式网只读、测试网虚拟资金可下单。 | `web/src/components/TradingDock.tsx`、`app/paper_trading.py` |
| 归档缓存 | 进程内 FeedCache（上限 64 条）、单图历史 20k 根、闲置 feed 退出时回收；HTTP 200 但零有效行的分片按 60/120/300/600s 退避重试。 | `app/sources/futures_klines.py` |
| 数据目录迁移 | `~/.config/tboard` 已重命名为 `~/.config/finpulse`；`~/.local/share/tboard` 旧资讯缓存已迁入 `~/.local/share/finpulse/legacy-tboard-cache`。K 线库、自选、提醒、密钥、Kokoro 模型均已在新目录验证。 | `app/paths.py`、`scripts/backup_kline.sh`、`web/electron/main.cjs` |
| 命名兼容 | 默认目录改为 FinPulse / finpulse；旧 Tboard 目录与 `TBOARD_*` 环境变量继续兼容读取；`tboard_*` localStorage key、配置文件名与资讯库文件名保持不变。 | `app/paths.py`、`web/electron/main.cjs` |
| 现货胶囊 | 6 个真实现货基准：BTC / ETH / BNB / USDC / SOL / HYPE。USDT 无真实数据源，已从胶囊移除。 | `web/src/spotAssets.ts`、`config/sources.yaml` |
| 动效开关 | `motion` 参与两个闪烁 effect 依赖；关闭时立即清除 flash class，CSS 同时关闭伪元素动画；JS / CSS 时长统一 220ms。 | `web/src/App.tsx`、`web/src/styles.css` |
| 指标实时性 | 前后端指标 `dataVersion` 纳入末根 OHLCV，当前 K 线价量变化立即触发重算；状态栏 RVOL20 / ATR14 改为「已收盘历史暖机 + 末根临时增量更新」，tick 到达不再全量 warmup。 | `app/indicators/engine.py`、`web/src/indicators/engine.ts`、`web/src/Chart.tsx` |
| 本地安全边界 | HTTP Host / Origin 校验（默认宽松，仅拒绝明确跨站写请求；`FINPULSE_STRICT_ORIGIN=1` 启用严格模式）、WS Origin 校验、三处 logo 代理缓存统一 512 上限 FIFO、Telegram 队列上限与 429 退避上限、资讯广播任务登记与取消、Electron 外链域名白名单。`--no-sandbox` 改为 env 开关（默认保留，确保 Wayland 可用）。 | `app/main.py`、`app/telegram.py`、`app/live_news.py`、`web/electron/main.cjs`、`scripts/open-window.sh` |
| 布局收敛 | `singleChart` / `focusMode` 纳入 workspace 持久化；专注 tooltip 与真实行为一致；分析模式等价于单图并附带判读辅助条，切回四图自动回监控；删除重复的图表单列 CSS 规则。 | `web/src/workspace.ts`、`web/src/App.tsx`、`web/src/styles.css` |
| 消息量与内存 | **bookTicker（买一卖一）默认不订阅**：前端全仓无 `bid`/`ask` 消费方，而 BTC/ETH 的 bookTicker 实测约 981 条/秒、占全部 WS 消息七成以上。`FINPULSE_BOOK_TICKER=1` 可恢复。五分钟涨跌幅历史改为 **1 秒采样**（同桶只留最新一笔），6 分钟窗口样本数不再随成交速率增长（按实测速率从数千到数万条降到约 360 条，量级为几 MB）。线上实测：WS 消息 990 → 484 条/秒、后端 CPU 15.2% → 8.1%，`change_5m` 覆盖 296/296 标的。 | `app/sources/binance_futures.py`、`app/store.py`、`docs/PERFORMANCE_BACKEND_2026-12-03.md` |
| 全部页排序/删除 | 市场分组内先「正股」后「合约/永续」并按成交额排序；动态搜索的正股按 `item.market` 兜底归入中国内地/美国/香港，不再落入「欧洲及其他」；自选行删除按钮修复被网格挤出问题并常显；动态搜索标的删除时后端真删除，内置配置项才走内部过滤，界面不再出现「恢复隐藏」入口。 | `web/src/App.tsx`、`styles.css` |
| K线标题/健康/收藏分组/播报 | 股票图标题显示中文名；健康徽标只对加密 K 线显示，避免股票/TradFi 休市缺口误报「缺 N 根」；收藏页只显示默认收藏，不再按自定义分组拆段；新增资讯语音播报设置（Edge TTS 默认，Kokoro 本地兜底，浏览器语音最后兜底）。 | `web/src/Chart.tsx`、`web/src/App.tsx`、`NewsVoice.tsx` |
| 交易时段标记 | 美股 23/5 新规自动切换（2026-12-06 21:00 ET）；股票 K 线标 A股/港股开盘收盘、美股盘前/盘中/收盘/盘后/夜盘，合约不标。 | `app/config.py`、`market_sessions.py`、`web/src/Chart.tsx` |
| 资讯看板 | 自选详情卡默认折叠；收藏/全部工具栏新增「隐藏资讯/显示资讯」按钮，专注模式下一键退出并恢复资讯看板。 | `web/src/App.tsx`、`SymbolDetails.tsx` |
| 盘前/盘后 | 美股 pre/post 用新浪扩展行情自动写入 tick，图卡头部与自选右侧涨跌幅按交易时段切换为盘前/盘后；常规时段自动恢复 24h。 | `app/sources/stock_global.py`、`web/src/extended.ts`、`SymbolDetails`/`WatchRow` |
| 个股看板/四图工具栏 | 个股速览卡接入腾讯 PE/PB/成交/换手/振幅/52 周等字段；四图顶部改为 9 个内联周期按钮（1m…1M）并移除冗余布局/周期下拉。 | `web/src/components/SymbolDetails.tsx`、`web/src/App.tsx` |
| 搜索/加自选/正股K线 | 搜索并发 Binance + 腾讯 smartbox（美股/港股/A股 GP/ETF）；动态现货写入 watchlist `stocks`；加自选不再等待币安 WS/REST，接口毫秒级返回；美股/港股 K 线统一 Yahoo（腾讯无盘中接口），A股继续腾讯；腾讯负责实时报价/搜索/盘前盘后。详见 `docs/SEARCH_AND_KLINES.md`。 | `app/search.py`、`app/main.py`、`app/watchlist.py`、`app/sources/stock_global.py` |
| 合约正股联动 | 自选中的美股/港股/A股 TradFi 合约自动补入对应正股（27 个新正股），并按合约所在自定义分组归类；映射/生成脚本见 `docs/UNDERLYING_STOCKS.md`。 | `scripts/link_underlying_stocks.py`、`web/src/groups.ts`、`underlying-map.generated.json` |
| 图表交互（OpenBar 快赢） | 内联指标图例、区间预设、收盘倒计时、图表设置（图例/倒计时/区间/高低点/日期格式）、顶部 16 个周期、每张图独立 9 个快捷周期（1m…1M，图内只改本图；顶部周期选择四图联动）、5 色旗标与过滤、自选标的速览卡。 | `web/src/Chart.tsx`、`chartPrefs.ts`、`flags.ts`、`SymbolDetails.tsx` |
| WS 增量 | 快照按字段级 delta 下发（服务端每秒 diff，30 秒全量兜底），实测流量从 ~245KB/s 降到 ~95KB/s；客户端保留结构共享与 5 分钟采样。 | `app/main.py` `_snapshot_delta`、`web/src/store.ts` `applySnapshotDelta` |
| K 线本地优先 | Futures / Spot 都优先读本地 SQLite；本地不足/过期才请求币安 REST / Vision 归档。`bars` 主键含 `market`，旧库自动迁移且保留历史。活跃 Futures 图表额外保持专属币安 K 线 WS 增量更新。 | `app/kline_db.py`、`app/main.py`、`app/sources/futures_klines.py` |
| K 线修复与网关 | 缺口任务持久化、修复后重新 analyze、部分成功拆分、空响应/队列满恢复；REST 网关按 scope 做请求前权重预留、优先级队列、去重、418/429 封禁与 451 区域限制区分；ZIP 404 可由 REST 回填。 | `app/kline_repair.py`、`app/binance_gateway.py`、`app/binance_ratelimit.py` |
| K 线存储健康 | `/api/kline-storage` 返回 DB/WAL/磁盘剩余与保留策略预览；30 分钟 checkpoint；保留策略默认不删除，日线及以上永久保留，只有显式 `confirm=DELETE_OLD_KLINE` 才执行。 | `app/kline_db.py`、`app/main.py` |

## 待办

| 领域 | 待办内容 | 状态说明 |
|---|---|---|
| 指标/数据正确性（P0） | 1W/1M/1Y 混入日线、CVD `step()` 副作用、股票 K 线缺列补 0。详见 `docs/SYSTEM_AUDIT_2026-12-03.md` §1。 | **已修复**（2026-12-03）：`af245e0`（周期聚合，含本地库重建）、`3bbb9d2`（CVD）、本提交（股票/OKX 缺列改 None）。 |
| 跨进程缓存 | 归档 / K 线缓存目前仅进程内，重启后需重新下载；跨进程暖缓存未实现。 | 与内存上限策略需一起设计。 |
| 性能验收（W1/W2 后需复跑） | 60 分钟 T7 已实际运行，但第 52 分钟触发真实 418，**未通过**；根因（K 线权重低估）已修复，10 分钟低负载复测无 418，完整 60 分钟复跑未执行。详见 `docs/KLINE_T7_60MIN_RESULT.md`。 | `.venv/bin/python -m pytest -q` → **437 passed**（2026-12-03；含 W1/W2 修复）；`tsc` / `vite build` 通过。 |
| Windows 实机 | 自动化门禁覆盖打包后端启动/健康/前端/重启保留数据；真实 Win11 桌面安装、窗口显示与人工升级未验证。 | `.github/workflows/build-windows.yml` |

## 已废弃 / 不再成立的表述

| 旧表述 | 当前事实 |
|---|---|
| 「不实现 / 不调用 / 不暴露任何下单函数」 | 失实。三条交易端点与 `place_order` / `cancel_order` / `close_position` 存在；正式网被守卫拦截，测试网 / 模拟可用。 |
| 「USDT 现货基准胶囊，读 USDC 倒数」 | 已废弃。USDT 无真实现货源，胶囊已移除。 |
| 「7 个现货基准胶囊」 | 已改为 6 个真实现货基准。 |
| 「动效关闭开关只需 JS 控制 / 520ms / 450ms」 | 已废弃。必须同时关闭 CSS 伪元素动画；时长统一 220ms。 |
| 「指标仅 MA5 / MA10 / MA20 / MA60」 | 已废弃。注册表现有 14 项。 |
| 「扫描器是引入候选」 | 已废弃。扫描器已实现，从建议表移除。 |
| 「默认目录 / 首选环境变量为 Tboard / TBOARD_*」 | 已废弃。默认改为 FinPulse / `FINPULSE_*`；旧名仅保留兼容读取。 |
| 「指标 dataVersion 只看根数与末根时间戳」 | 已废弃。现纳入末根 OHLCV，实时价量变化会触发重算。 |
| 「Chart.tsx 每 tick 全量 warmup RVOL/ATR」 | 已废弃。改为已收盘历史暖机 + 末根临时增量更新。 |
| 「本地无 Origin / Host 校验、`--no-sandbox` 硬编码」 | 已废弃。已加宽松默认的边界校验与 sandbox env 开关。 |
| 「关注模式 / 分析模式是单图重复控件」 | 已废弃。布局状态持久化，分析模式有判读辅助条。 |
| `web/src/classification.json` | 生成产物已改为 `web/src/classification.generated.json`。 |
