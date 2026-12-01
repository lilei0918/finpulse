# I1 交付报告：基础指标引擎

日期：2026-12-02
范围：SMA / EMA / RSI / ATR / Volume MA / VWAP / RVOL（另含 ATR%），Python 与 TypeScript 双实现
状态：**完成，等待审核。未进入 I2。**

---

## 1. 七类指标实现情况

| # | 指标 | Python | TypeScript | 版本 | 预热 | 备注 |
|---|---|---|---|---|---|---|
| 1 | SMA | ✅ `app/indicators/trend.py` | ✅ `compute/trend.ts` | 1 | n | 支持任意合法周期 |
| 2 | EMA | ✅ 同上 | ✅ 同上 | 1 | n | SMA 种子，与 TA-Lib 口径一致 |
| 3 | RSI | ✅ `momentum.py` | ✅ `compute/momentum.ts` | 1 | n+1 | Wilder；横盘=50（显式约定） |
| 4 | ATR | ✅ `volatility.py` | ✅ `compute/volatility.ts` | 1 | n | Wilder；另出 ATR% |
| 5 | Volume MA | ✅ `volume.py` | ✅ `compute/volume.ts` | 1 | n | 与 SMA 同构，作用于 volume |
| 6 | VWAP | ✅ `vwap.py` | ✅ `compute/vwap.ts` | 1 | 1 | day_utc / day_local / week_utc / anchored / session |
| 7 | RVOL | ✅ `volume.py` | ✅ `compute/volume.ts` | 1 | n+1 | 均值不含当前 K 线 |

附加：`atr_pct`（ATR 占收盘价百分比）单独成指标，避免把两个量塞进一条序列。

**未实现（按计划属 I3）**：OI、CVD、Liquidation、Funding、Premium。注册表中以 `NOT_IMPLEMENTED` 占位，UI 可正确显示"官方支持但未接入"。

---

## 2. Python ↔ TypeScript 一致性

| 项目 | 结果 |
|---|---|
| 比对数据点 | 19,571 |
| 最大绝对偏差 | 2.27e-13（`volatile/sma:20`） |
| 判定 | float64 精度内一致 |

两侧逐行同构：状态变量顺序、边界处理、种子规则、零值规则完全对应。交叉校验脚本已固化，可随时复跑。

---

## 3. 与独立参考实现的对比

- **参考实现来源**：`scripts/gen_indicator_fixture.py`，不导入 `app.indicators`。
  - SMA / Volume MA / RVOL：numpy 滑窗均值
  - EMA：闭式加权和（不依赖递推）
  - RSI / ATR：对每个下标从头重算的 O(n²) 暴力实现
  - VWAP：按 session 分组的 cumsum
- **fixture**：`tests/fixtures/indicator_golden.json`，10 组行情、130 条序列、约 19,600 个点。
- **行情场景**：micro（手算量级）、trend_up、trend_down、range、flat、gap（跳空）、zero_volume（零成交）、volatile、short（历史不足）、cross_day（跨 UTC 日界）。
- **容差**：`|a-b| <= 1e-8 + 1e-9*|b|`（组合容差，不是统一绝对误差）。
- **TA-Lib**：环境无 TA-Lib（需要 C 库），未做逐点比对。EMA 的 SMA 种子规则与 TA-Lib 一致；RSI 横盘取 50 是与 TA-Lib（返回 0）的**显式差异**，已写入公式文档第 3 节。

---

## 4. 批量 vs 增量

- 断言：`warmup(candles)` 与"逐根 update(closed=true)"的**完整序列**逐点相等（不只是最后一个值）。
- 覆盖 8 个指标实例 × 240 根，Python 与 TS 各一组用例。
- 结果：全部通过，差异 ≤ 1e-9（实际为 0，因为走同一 `step`）。

---

## 5. 重复更新与收盘幂等

| 用例 | 断言 | 结果 |
|---|---|---|
| 同一未收盘 K 线连续更新 100 次 | 值恒定；序列长度不变；`confirmed_ts` 不变 | 通过（Python + TS） |
| 同一收盘 K 线重复提交 | `committed=false`；序列逐元素不变 | 通过 |
| 未收到临时值直接收盘 | 结果与正常路径一致 | 通过 |
| 新 K 线先于收盘确认到达 | `unconfirmed_gap=true`；不推进正式状态 | 通过 |
| 跳根 | `needs_backfill=true` | 通过 |
| 乱序 K 线 | 抛 `OutOfOrderCandle` | 通过 |

---

## 6. 历史修正

| 用例 | 断言 | 结果 |
|---|---|---|
| 最后一根 OHLCV 被改 | `corrected=true`；结果等于用修改后序列重算 | 通过 |
| 中间某根被改（index 100，无 checkpoint） | 从起点重放；修正点之前的值完全不变 | 通过 |
| 长序列修正（720 根，index 400，有 checkpoint） | 从 checkpoint 重放，结果与全量重算一致 | 通过 |
| 修正后再次修正 | 不重复初始化，无漂移 | 通过 |

**关键实现**：`state_prev` 用于单根修正；checkpoint 每 256 根保存一次；无可用 checkpoint 时从序列起点重放（而不是在修正点重新初始化）。

---

## 7. 性能结果

| 场景 | 预算 | Python p50 | TS p50 |
|---|---|---|---|
| 5000 根 × 8 指标批量 | < 60ms | 28.52ms | 15.10ms |
| 8 指标单根增量 | < 2ms | 0.0146ms | 0.0129ms |
| 参数修改重算 | < 80ms | 2.01ms | 0.93ms |
| 深层修正 | — | 0.79ms | 0.55ms |
| 四图 24 序列保留内存 | < 30MB | 3.66MB | 2.69MB |

详见 `docs/INDICATOR_PERFORMANCE.md`（含 60s × 3 + 300s 长稳结果）。

---

## 8. 新增与修改文件清单

### 新增（Python）

```text
app/indicators/__init__.py        64 行
app/indicators/types.py          174 行   Candle / SeriesIdentity / 质量与能力常量
app/indicators/base.py           252 行   状态机（confirmed/provisional/checkpoint）
app/indicators/trend.py           74 行   SMA / EMA
app/indicators/momentum.py        88 行   RSI
app/indicators/volatility.py      94 行   ATR / ATR%
app/indicators/volume.py          74 行   Volume MA / RVOL
app/indicators/vwap.py           118 行   VWAP + session 解析
app/indicators/registry.py       260 行   注册表 + 7 态能力判定
app/indicators/cache.py           84 行   引用计数 LRU 池
app/indicators/engine.py         226 行   批量计算 + 结果缓存 + 快照
```

### 新增（TypeScript）

```text
web/src/indicators/types.ts            56 行
web/src/indicators/base.ts            234 行   与 Python 同构的状态机
web/src/indicators/compute/trend.ts     72 行
web/src/indicators/compute/momentum.ts  62 行
web/src/indicators/compute/volatility.ts 86 行
web/src/indicators/compute/volume.ts    69 行
web/src/indicators/compute/vwap.ts     108 行
web/src/indicators/registry.ts         152 行
web/src/indicators/engine.ts           195 行
web/src/indicators/index.ts             13 行
```

### 新增（测试与脚本）

```text
tests/fixtures/indicator_golden.json       10 组行情 / 130 序列（约 373 KB）
tests/test_indicators_accuracy.py          16 项
tests/test_indicators_incremental.py       26 项
tests/test_indicators_engine.py             9 项
scripts/gen_indicator_fixture.py           独立参考实现生成 fixture
scripts/indicator_bench.py                 性能 + 交叉校验
scripts/indicator_soak.py                  长稳测试
web/scripts/indicator-tests.cjs            TS 测试（node:test）
web/scripts/dump-ts-series.cjs             TS 结果导出
web/tsconfig.indicator-tests.json          TS 测试编译配置
```

### 新增（文档）

```text
docs/INDICATOR_FORMULAS.md
docs/INDICATOR_PERFORMANCE.md
docs/INDICATOR_I1_REPORT.md
```

### 修改

```text
docs/INDICATOR_AUDIT.md      新增「十三、审核后修订」
docs/INDICATOR_DESIGN.md     按审核意见重写状态机/缓存/能力/保留策略/事件语义
.gitignore                   忽略 web/.tmp-indicator-tests/
```

**未修改**：`Chart.tsx`、`App.tsx`、`store.ts`、`styles.css`、`app/main.py`、任何交易逻辑、任何现有 API。

---

## 9. 新增依赖

**无。** Python 仅用标准库 + 已有 numpy/pandas；TypeScript 仅用 tsc 编译产物 + Node 内置 `node:test`，未引入 vitest / jest / TA-Lib / 任何量化框架。

TS 测试采用「tsc 编译到 `.tmp-indicator-tests`（CommonJS）+ `node --test`」的方式，原因：仓库没有 `@types/node`，引入会新增 devDependency；该方案零新增依赖且能真实执行编译后的代码。

---

## 10. 已知问题与限制

| 问题 | 影响 | 计划 |
|---|---|---|
| 无 TA-Lib 比对 | 缺少第三方数值背书 | 有网络/依赖许可时补一次离线比对 |
| RSI 横盘取 50，与 TA-Lib 的 0 不同 | 跨平台对比会有差异 | 已在公式文档显式声明；如需对齐可加参数 |
| VWAP `session` 模式无交易所日历 | 只能用 day_utc 回退并标 partial | I3 引入交易日历后再启用 |
| VWAP 标准差带未输出 | 任务书 4.3 提到的可选带 | 状态已保留 `cum_pv2`，后续版本加 |
| 未做指标 UI 与图表接入 | 用户暂时看不到 | I2 |
| 未接入后端 HTTP 接口 | `/api/indicators/*` 尚未实现 | I2/I3 按需 |
| EMA200 类长周期预热不足时结果与长历史平台不同 | 数值不可直接横向对比 | 公式文档已说明；UI 需显示 Insufficient Data |
| TS 批量 p95 受 GC 影响（50ms） | 偶发尖峰 | I2 接入后观察是否需要对象池 |

---

## 11. Git commit

见提交记录：

- `docs: revise I0 indicator audit and design per review`
- `feat(indicators): I1 base indicator engine (Python + TypeScript)`

（提交 ID 见 `git log --oneline -2`。）

---

## 12. I2-spike 计划

1. 分支 `spike/lwc-v5`，只升级 `lightweight-charts` 到 5.x。
2. 迁移 `Chart.tsx`：`addCandlestickSeries/addLineSeries/addHistogramSeries` → `addSeries(...)`。
3. 验证清单：四图、成交量、RSI、OI、CVD 多副图、十字光标同步、时间轴同步、副图高度拖拽、主题切换、四图同跑。
4. 对比：首屏、四图完成时间、React commits、内存、FPS（对照 A1 基线）。
5. 兼容：Electron 38、Windows 11、NixOS Wayland。
6. 产出 `docs/INDICATOR_V5_SPIKE.md` 给出 go/no-go，**不合并**，等确认。

未通过则 I2 采用方案 A（单 Chart 多 priceScale 分区，上限 2 个副图，高度三档预设）。

---

## 13. 验证命令

```bash
# 后端
.venv/bin/python -m pytest -q                  # 155 passed
# 前端类型与构建
cd web && ./node_modules/.bin/tsc --noEmit     # 0 error
cd web && ./node_modules/.bin/tsc -b && ./node_modules/.bin/vite build
# TS 指标测试
cd web && ./node_modules/.bin/tsc -p tsconfig.indicator-tests.json
node --test web/scripts/indicator-tests.cjs    # 20 passed
```
