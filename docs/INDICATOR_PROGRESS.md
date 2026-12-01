# 指标系统开发进度

最后更新：2026-12-02 06:20
当前阶段：I2（指标 UI 与图表集成）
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
| 🔄 | I1 遗留修复 | 归档 taker 列截断、VWAP 交易日历与标准差带、RSI 兼容模式 |
| ⬜ | v5 spike | lightweight-charts 5.x 验证，决定是否迁移 |
| ⬜ | I2 指标 UI | 选择器、图例、副图、参数、预设、持久化、多周期配置 |
| ⬜ | I3 衍生品 | OI / CVD / Liquidation / Funding / Premium + SQLite 采集 |
| ⬜ | I4 SMC | Swing / BOS / CHoCH / FVG（防未来数据） |
| ⬜ | I5 Snapshot + Event | `/api/indicators/snapshot`、事件去重与冷却 |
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
| `futures_klines.py` 归档解析 `r[1:6]` 截断 taker 列 | 待修（I1 遗留，CVD 前置） |
| 前端 `Candle` 映射只取 0–5 列 | 待修（CVD 前置） |
| VWAP `session` 模式无交易日历 | 待修（I1 遗留） |
| VWAP 标准差带未输出 | 待修 |
| 无 TA-Lib | 不阻塞，用独立参考实现 |
| `/api/indicators/*` 未实现 | 待做（I2/I3） |
| 指标 UI 未实现 | 待做（I2） |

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

1. 修复归档与前端 Candle 的 taker 列截断（CVD 前置）。
2. v5 spike：确认能否安装 5.x；能则验证，不能则记录并采用方案 A。
3. 指标 UI（选择器 + 图例 + 副图 + 持久化）。
