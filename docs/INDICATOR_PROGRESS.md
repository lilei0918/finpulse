# 指标系统开发进度

最后更新：2026-12-02 07:50
当前阶段：I2 / I3 / I4 / I5 并行收尾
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
| 🔄 | I1 遗留修复 | 归档 taker 列截断 ✅；VWAP 交易日历与标准差带、RSI 兼容模式待做 |
| ⛔ | v5 spike | 环境无浏览器/Electron 截图，无法做可视化验证 → 保留 v4，采用方案 A（已记录） |
| 🟡 | I2 指标 UI | 选择器、图例、副图、预设、持久化、参数编辑、多周期配置、结构指标覆盖已完成；状态栏待做 |
| ✅ | I3 衍生品 | OI / Funding / Liquidation + SQLite 采集；CVD K 线口径双实现 |
| ✅ | I4 SMC | Swing / BOS / CHoCH / FVG（Python + TS，防未来数据） |
| ✅ | I5 Snapshot + Event | `/api/indicators/snapshot` 含 state/events、`/api/indicators/events`、事件去重与冷却 |
| ⬜ | I6 回归与交付 | 性能回归、长稳、跨平台、最终报告 |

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
| VWAP `session` 模式无交易日历 | 待修（I1 遗留） |
| VWAP 标准差带未输出 | 待修 |
| 无 TA-Lib | 不阻塞，用独立参考实现 |
| `/api/indicators/*` | ✅ 已实现 meta/series/snapshot/events |
| 指标 UI | 🟡 主图/副图/选择器/参数编辑已实现；状态栏 funding/rvol/premium 待做 |

---

## 7. 测试与性能基线

- `pytest -q` → 155 passed
- `tsc --noEmit` → 0 error
- `node --test web/scripts/indicator-tests.cjs` → 20 passed
- `vite build` → 成功（index.js 715.36 kB / gzip 215.67 kB）
- 批量 5000 根 × 8 指标：Python 28.5ms / TS 15.1ms
- 单根增量：0.013–0.015ms
- 四图 24 序列内存：3.66MB / 2.69MB

---

## 8. Git

| Commit | 内容 |
|---|---|
| `831a538` | docs: 外部功能候选 |
| `45ab397` | feat(indicators): I1 基础指标引擎 |
| `77ea290` | docs(indicators): I0 修订 |

---

## 9. 下一项任务

1. 状态栏：Funding Rate / RVOL / Premium（接入 snapshot）。
2. VWAP 交易日历与标准差带。
3. RSI TA-Lib 兼容模式开关。
4. 最终回归：性能、长稳、文档（INDICATOR_FINAL_REPORT.md）。

## 10. 本轮新增

- `app/indicators/cvd.py` + `web/src/indicators/compute/cvd.ts`：K 线口径 CVD（base/quote），缺失值 null。
- `app/indicators/events.py`：事件引擎 + cooldown + state 汇总；`main.py` snapshot 返回 state/events，新增 `/api/indicators/events`。
- `app/indicators/__init__.py` / `engine.py`：导出 EventEngine，修正指标 label（`vwap:day_utc`、`cvd:base`）。
- 前端：`config.ts` 支持多周期/模式独立 key + 旧 key 迁移；`IndicatorPicker.tsx` 支持参数编辑（周期/模式/颜色）与结构指标添加；`chartIndicators.ts` 改用 registry CVD 实例，支持结构覆盖线渲染。
- 实测 snapshot：返回 EMA/RSI/VWAP/RVOL/BOS/CHoCH/FVG/CVD，触发 FVG_CREATED / LIQUIDATION_SPIKE 事件。
