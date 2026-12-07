# 指标系统开发进度

## 2026-12-07 收藏页紧凑布局修订

三大期指名称与各自涨跌幅已成组居中，间距复核通过。

按反馈将三大期指收回为单行涨跌幅，个股列表由 48px 恢复为 34px。盘前盘后价格及涨跌幅分别对齐主报价各列，历史读数保留日期。

## 2026-12-07 收藏行情布局

收藏列表与常规尺寸卡片已区分主报价、扩展时段及合约溢折价；顶部展示道指、纳指、标普 500 期指的点位与涨跌幅。详见本轮 REVIEW.md。

## 默认监控页视觉交付

截至 161abea，日历重试修复已提交。普通桌面四图页尚未完成专项视觉改版，下一项由 DeepSeek 实现默认顶栏、图头、自选与资讯的层级调整。见 TASKS.md 顶部的截图对照与验收条件。

## 专业金融工作台 · bb71f96 复审

备注键盘操作与截断日历返工通过，Linux Chrome 正常重启后侧栏宽度恢复通过。日历配置保存失败后的重试操作需要修复，见 REVIEW.md 与 TASKS.md 顶部。

## 专业金融工作台 · 160d4a8 复审

凭证脱敏、报价列宽、日历缓存窗口及大文件解析心跳已复验。仍需修复备注按钮键盘激活与截断日历的错误状态，见 TASKS.md 与 REVIEW.md 顶部条目。

## 专业金融工作台 · b59ec00 复审

数字列、窄栏与只读日历已提交，结论为需要修复。下一项为日历凭证脱敏及 320px 扩展时段列修复，验收输入见 TASKS.md 和 REVIEW.md 顶部。分市场配色、资讯状态、四档分辨率、跨平台与长稳待验收。

## 2026-12-05 专业金融工作台专项

设计及执行单已就绪，详见 PLAN.md、TASKS.md 与 REVIEW.md 顶部同日条目。本专项下一项为 DeepSeek 记录四图基线并实施面板与行列调整；当前为设计交付阶段。

最后更新：2026-12-02 08:15
当前阶段：I6 最终回归与交付
工作模式：Autonomous Development Mode（见 `AGENTS.md`）

---

## 1. 总体目标

在只读终端内交付完整的指标系统：技术指标、成交量/波动率、永续资金面（OI/CVD/Liquidation/Funding/Premium）、SMC 市场结构、指标管理 UI、组合模板、多周期配置、Snapshot API 与 Event Engine，并保持 A0/A1 性能优化。

---

## 2. 任务板

| 状态 | 任务 | 说明 |
|---|---|---|
| ✅ | I0 源码审计与设计 | `docs/INDICATOR_AUDIT.md`、`docs/INDICATOR_DESIGN.md`（已按审核修订） |
| ✅ | I1 基础指标引擎 | SMA/EMA/RSI/ATR/VolumeMA/VWAP/RVOL 双实现 + fixture + 测试 |
| ✅ | I1 遗留修复 | 归档 taker 列截断、VWAP 交易日历与标准差带、RSI 兼容模式 UI 开关 |
| ⛔ | v5 spike | 环境无浏览器/Electron 截图，无法做可视化验证 → 保留 v4，采用方案 A（已记录） |
| ✅ | I2 指标 UI | 选择器、图例、副图、预设、持久化、参数编辑、多周期配置、结构指标覆盖、状态栏 |
| ✅ | I3 衍生品 | OI / Funding / Liquidation + SQLite 采集；CVD K 线口径双实现 |
| ✅ | I4 SMC | Swing / BOS / CHoCH / FVG（Python + TS，防未来数据） |
| ✅ | I5 Snapshot + Event | `/api/indicators/snapshot` 含 state/events、`/api/indicators/events`、事件去重与冷却 |
| ✅ | I6 回归与交付 | 性能回归、长稳、最终报告 `docs/INDICATOR_FINAL_REPORT.md` |

---

## 3. 已完成（可复用资产）

### Python `app/indicators/`
`types.py` / `base.py`（状态机）/ `trend.py` / `momentum.py` / `volatility.py` / `volume.py` / `vwap.py` / `registry.py` / `cache.py` / `engine.py`

### TypeScript `web/src/indicators/`
`types.ts` / `base.ts` / `compute/*` / `registry.ts` / `engine.ts` / `index.ts`

### 测试
- `tests/test_indicators_accuracy.py`（16）
- `tests/test_indicators_incremental.py`（26）
- `tests/test_indicators_engine.py`（9）
- `web/scripts/indicator-tests.cjs`（20，node:test）
- `tests/fixtures/indicator_golden.json`（10 组行情 / 130 序列）

### 脚本
`scripts/gen_indicator_fixture.py`、`scripts/indicator_bench.py`、`scripts/indicator_soak.py`、`web/scripts/dump-ts-series.cjs`

---

## 4. 关键决策记录

| 决策 | 结论 | 依据 |
|---|---|---|
| 副图方案 | 先 v5 spike；不通过则方案 A（单 Chart 分区，上限 2 副图） | v4 无原生 Pane；方案 B 多 Chart 成本高 |
| 计算分工 | 可见图表在 TS，快照/衍生品/事件在 Python | 调参即时性 vs 全市场覆盖 |
| 双实现一致性 | 共用 fixture，Python/TS 交叉校验（实测最大偏差 2.27e-13） | 防公式漂移 |
| RSI 横盘 | 取 50（TA-Lib 取 0），保留兼容模式开关 | 语义更合理，需显式声明 |
| 缓存 key | 完整身份 + 参数 + 版本 + 会话 | 防跨市场污染 |
| 数据保留 | OI 5m 365 天 / 聚合长期 / 强平原始 365 天 / 事件 365 天 | 容量可控 |

---

## 5. 当前阻塞

无。

---

## 6. 已知问题

| 问题 | 状态 |
|---|---|
| ~~归档解析截断 taker 列~~ | ✅ 已修复（保留 12 列，缺失补 None） |
| ~~前端 Candle 映射只取 0–5 列~~ | ✅ 已修复（带出 quoteVolume / takerBuyBase） |
| ~~VWAP `session` 模式无交易日历~~ | ✅ 已修复（内置 us/hk/cn/jp/tw/kr/crypto 日历） |
| ~~VWAP 标准差带未输出~~ | ✅ 已修复（输出 upper_1/2/3、lower_1/2/3） |
| ~~RSI 兼容模式 UI 开关~~ | ✅ 已修复（flatMode: finpulse/talib） |
| 无 TA-Lib | 不阻塞，用独立参考实现 |
| `/api/indicators/*` | ✅ 已实现 meta/series/snapshot/events |
| 指标 UI | ✅ 主图/副图/选择器/参数编辑/状态栏 已实现 |

---

## 7. 测试与性能基线

- `pytest -q` → 368 passed
- `tsc --noEmit` → 0 error
- `node --test web/scripts/indicator-tests.cjs` → 22 passed
- `vite build` → 成功（index.js 747.97 kB / gzip 223.99 kB）
- 批量 5000 根 × 8 指标：Python 29.3ms / TS 14.4ms
- 单根增量：Python 0.0147ms / TS 0.0233ms
- 四图 24 序列内存：Python 3.66MB / TS 0.58MB（保留序列）
- 60s 长稳：599 ticks，p50 0.060ms，p95 0.105ms，RSS +0.44MB

---

## 8. Git

| Commit | 内容 |
|---|---|
| `831a538` | docs: 外部功能候选 |
| `45ab397` | feat(indicators): I1 基础指标引擎 |
| `77ea290` | docs(indicators): I0 修订 |

---

## 9. 下一项任务

1. v5 spike 环境具备后，评估 lightweight-charts 5.x 多副图方案。
2. 接入真实 OI / funding / liquidation 数据源并验证事件触发。
3. Windows 11 / Electron 实机端到端性能测试。
4. 与 TA-Lib 做一次离线数值比对（依赖环境）。

## 10. 本轮新增

- 真实币安账户强制只读：`/api/real/*` 仅查询账户/持仓/订单，真实下单/撤单/平仓固定返回不可用；testnet 仅作模拟练习。
- 新增每张 K 线图的「判读」按钮与 `/api/indicators/judge`：一次汇总 1D / 4H / 1H / 15m / 3m / 1m 的 EMA/SMA/RSI/VWAP/RVOL/ATR/CVD/BOS/CHoCH/FVG 方向，并统计各周期与总体的做多/做空/中性指标数量；附 OI / Funding / Liquidation 资金面信息。
- 指标选择器补上 Swing High / Swing Low；CVD 能力判定修复：CVD 已从 `PLANNED` 移除，Binance 合约/现货返回 `SUPPORTED`；OKX/腾讯/Yahoo/股票返回 `UNSUPPORTED`，`registry_payload()` 不再重复输出 CVD。
- 指标选择器补上已实现的 **Swing High / Swing Low** 结构覆盖线。
- `app/indicators/cvd.py` + `web/src/indicators/compute/cvd.ts`：K 线口径 CVD（base/quote），缺失值 null。
- `app/indicators/events.py`：事件引擎 + cooldown + state 汇总；`main.py` snapshot 返回 state/events，新增 `/api/indicators/events`。
- `app/indicators/__init__.py` / `engine.py`：导出 EventEngine，修正指标 label（`vwap:day_utc`、`cvd:base`）。
- 前端：`config.ts` 支持多周期/模式独立 key + 旧 key 迁移；`IndicatorPicker.tsx` 支持参数编辑（周期/模式/颜色/输出线/市场日历/横盘模式）与结构指标添加；`chartIndicators.ts` 改用 registry CVD 实例，支持结构覆盖线渲染。
- 实测 snapshot：返回 EMA/RSI/VWAP/RVOL/BOS/CHoCH/FVG/CVD，触发 FVG_CREATED / LIQUIDATION_SPIKE 事件。
- VWAP：`session` 模式内置 us/hk/cn/jp/tw/kr/crypto 日历；输出 1σ/2σ/3σ 标准差带。
- RSI：`flatMode` UI 开关（finpulse=50 / talib=0）。
- 新增测试：`tests/test_indicators_vwap.py`、`web/scripts/indicator-tests.cjs` 扩展 VWAP 与 RSI 兼容模式用例。

## 2026-12-04 联合审查

本次实测后端 451 项通过，前端指标 fixture 与生产构建通过。指标测试已加入 CI；系统时段、图卡市场身份和 Windows 端到端验收见 TASKS.md 最新执行单，证据见 REVIEW.md。

## 2026-12-04 工作区界面改进

工作区界面与交互改进通过 Chromium 验收。图表、列表过滤与行情源选择验收见 REVIEW.md 本日记录；前后端回归通过。

## 2026-12-04 按钮与图标

指标管理、图卡工具栏与其他终端按钮完成视觉统一，浏览器与回归验收见 REVIEW.md。
