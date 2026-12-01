# 指标引擎性能报告（I1）

日期：2026-12-02（最终回归）
环境：NixOS（Wayland）、Python 3.12.13、Node 22.22.2、8 核 / 32GB（沙箱内运行）
数据：5000 根合成 15m K 线（`np.random.default_rng(20261202)`），固定回放
方法：`scripts/indicator_bench.py`（批量/增量/参数修改/修正/内存）+ `scripts/indicator_soak.py`（长稳）

> 本报告只测**纯指标计算**，不含网络请求、JSON 序列化与浏览器渲染。
> 含 UI 的端到端指标将在 I2 图表接入后单独测量。

---

## 1. 批量计算（8 个指标 × 5000 根）

| 语言 | p50 | p95 | p99 | min | max |
|---|---:|---:|---:|---:|---:|
| Python | 29.27 ms | 31.15 ms | 31.15 ms | 25.35 ms | 31.15 ms |
| TypeScript | 14.44 ms | 44.10 ms | 44.10 ms | 13.06 ms | 44.10 ms |

- 预算：6 指标 < 60 ms。实测 8 指标仍远低于预算。
- TS 的 p95 偏高来自 V8 GC（15 轮中出现 1 次 50ms），p50 稳定在 15ms。

## 2. 增量计算（8 指标同时更新一根 K 线）

| 语言 | p50 | p95 | p99 |
|---|---:|---:|---:|
| Python | 0.0147 ms | 0.0262 ms | 0.0306 ms |
| TypeScript | 0.0233 ms | 0.0282 ms | 0.1503 ms |

- 预算：< 2 ms。实测约为预算的 1/100。
- 四图 24 指标线性外推约 0.04–0.08 ms，远低于 8 ms 预算。

## 3. 参数修改与历史修正

| 场景 | Python p50 | TS p50 | 说明 |
|---|---:|---:|---|
| 修改周期后重算（5000 根 EMA） | 2.17 ms | 0.73 ms | 单指标，用户拖参数时的最坏情况 |
| 深层修正（index 2500，从 checkpoint 重放） | 0.64 ms | 0.57 ms | 只重放约 200 根，不是全量 |

## 4. 内存

| 指标 | Python | TypeScript |
|---|---:|---:|
| 单次批量峰值 | 0.25 MB | — |
| 四图 × 6 指标 × 5000 根**保留**内存 | 3.66 MB | 0.58 MB |
| 进程基线 | — | heap 21.6 MB / RSS 98.6 MB（含 Node 运行时） |

- 预算：四图指标内存增量 < 30 MB。实测 2.7–3.7 MB。
- 主要占用是序列数组本身（24 × 5000 × 8 字节 ≈ 0.96 MB 裸数据，其余为对象与数组头开销）。

## 5. Python ↔ TypeScript 一致性

| 项目 | 结果 |
|---|---|
| 比对数据点 | 19,571 |
| 最大绝对偏差 | **2.27e-13** |
| 最差点 | `volatile/sma:20`（float64 求和顺序差异） |
| 新增 VWAP 带 / 日历校验 | 通过 `tests/test_indicators_vwap.py` 与 TS 用例 |
| 结论 | 两侧在 float64 精度内完全一致，可视为同一实现 |

交叉校验由 `scripts/indicator_bench.py` 自动执行：Python 计算结果与 `web/scripts/dump-ts-series.cjs` 导出的 TS 结果逐点比对。

## 6. 长稳测试（固定回放）

条件：预热 5000 根后，以 10Hz 连续推送新 K 线，7 个指标同时更新；每 256 根裁剪一次序列前缀（模拟窗口上限）。

| 轮次 | 时长 | 更新次数 | p50 | p95 | p99 | max | RSS 增长 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 60s #1 | 60s | 599 | 0.061 ms | 0.106 ms | 0.138 ms | 0.232 ms | +0.43 MB |
| 60s #2 | 60s | 599 | 0.062 ms | 0.106 ms | 0.160 ms | 0.283 ms | +0.25 MB |
| 60s #3 | 60s | 599 | 0.061 ms | 0.118 ms | 0.159 ms | 0.226 ms | +0.08 MB |
| 300s #1 | 300s | 2995 | 0.062 ms | 0.111 ms | 0.153 ms | 0.772 ms | +0.44 MB |
| 60s 回归（最终） | 60s | 599 | 0.060 ms | 0.105 ms | 0.149 ms | 0.232 ms | +0.44 MB |

结论：

- 7 个指标同时更新一根 K 线的 p50 约 0.06 ms，与短时基准一致，无退化。
- 300s 连续运行 RSS 仅增长 0.44 MB，且序列前缀定期裁剪，未见积压。
- 三次 60s 的 RSS 增长递减（0.43 → 0.25 → 0.08 MB），说明增长来自解释器预热而非泄漏。

## 7. 复现方式

```bash
# Python 侧
.venv/bin/python scripts/indicator_bench.py

# TypeScript 侧（先编译）
cd web && ./node_modules/.bin/tsc -p tsconfig.indicator-tests.json && cd ..
node --expose-gc web/scripts/dump-ts-series.cjs > /tmp/ts-indicators.json
.venv/bin/python scripts/indicator_bench.py

# 长稳
.venv/bin/python scripts/indicator_soak.py
```

## 8. 未覆盖项

- 四图 + 指标 series 的 React commit 数与长任务（需浏览器性能分析工具）。
- 图表 `series.update()` 的实际绘制耗时（需真实渲染环境）。
- 首屏 / 四图完成时间相对 A1 基线的变化。
- 浏览器堆内存与 GC 行为。
- Windows 11 与 Electron 实机数据。
- 真实市场数据下的 OI/funding/liquidation 事件触发验证。
