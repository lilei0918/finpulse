# 指标公式规范（I1）

版本：2（2026-12-03：新增第 10 节 CVD；CVD 指标 `version` 升至 2。各指标公式版本以各小节为准）
适用代码：`app/indicators/`（Python）、`web/src/indicators/`（TypeScript）
校验数据：`tests/fixtures/indicator_golden.json`（由 `scripts/gen_indicator_fixture.py` 的独立参考实现生成）

> 本文件是双实现的唯一口径来源。任何公式改动必须同时：更新本文件 → 两侧代码 → 指标 `version` +1 → 重新生成 fixture。

---

## 0. 通用约定

| 项目 | 规定 |
|---|---|
| 输入字段 | 每根 K 线 `ts, open, high, low, close, volume`，`ts` 为开盘时间（毫秒 UTC） |
| 时间对齐 | 所有输出与输入 K 线**按下标一一对应**，长度相同 |
| 缺失值 | 一律 `null` / `None`；**禁止用 0 填充** |
| 预热不足 | 输出 `null`，并由引擎标记 `quality = insufficient` |
| 零值处理 | 分母为 0 时返回 `null`（RSI 的横盘特例见 3） |
| 浮点精度 | 全部 float64 / double，不做中间舍入；仅 fixture 落盘时保留 10 位小数 |
| 比较容差 | `abs(a-b) <= atol + rtol*abs(b)`，`atol=1e-8`，`rtol=1e-9`（跨语言交叉校验实测最大偏差 2.27e-13） |
| 序列输出 | `{times: number[], values: (number|null)[]}` |
| 公式版本 | 每个指标 `version` 字段，参与缓存 key |

**预热长度 vs 稳定长度**：`min_bars` 只表示"能算出第一个值"，不代表与拥有更长历史的平台数值一致。EMA/RSI/ATR 都是递归指标，初始种子会长期残留影响；跨平台对比必须说明历史长度。本规范选择"从序列起点开始算"，不做人为截断。

---

## 1. SMA（Simple Moving Average）

- **公式**：`SMA_t = (close_{t-n+1} + ... + close_t) / n`
- **输入**：`close`
- **参数**：`period ∈ [1, 5000]`，默认 20；内置预设 5/10/20/50/60/200
- **初始值**：第 `n` 根（下标 `n-1`）首次输出
- **预热长度**：`n`
- **批量**：滑窗求和，O(N)
- **增量**：保存最近 `n` 个收盘价，新值 = 窗口均值；未收盘只产生临时值
- **缺失/零值**：无除法，不涉及
- **输出**：单序列
- **版本**：1

---

## 2. EMA（Exponential Moving Average）

- **公式**：
  - 种子：`EMA_{n-1} = mean(close_0 ... close_{n-1})`
  - 递推：`EMA_t = close_t * k + EMA_{t-1} * (1-k)`，`k = 2/(n+1)`
- **输入**：`close`
- **参数**：`period ∈ [1, 5000]`，默认 21；内置 9/21/50
- **初始值**：SMA 种子（与 TA-Lib 的 `EMA` 一致），不是第一根收盘价
- **预热长度**：`n`
- **批量**：顺序递推；参考实现用闭式加权和独立校验
- **增量**：状态 `(n, seed_sum, ema)`；未收盘从已确认状态派生，不写回
- **缺失/零值**：无
- **输出**：单序列
- **版本**：1

---

## 3. RSI（Relative Strength Index，Wilder）

- **公式**：
  - `delta_t = close_t - close_{t-1}`
  - `gain_t = max(delta_t, 0)`，`loss_t = max(-delta_t, 0)`
  - 首个均值（第 `n` 个 delta，即下标 `n`）：`avg_gain = mean(gain_1..gain_n)`，`avg_loss = mean(loss_1..loss_n)`
  - 之后：`avg = (avg_prev*(n-1) + current) / n`
  - `RSI = 100 - 100/(1 + avg_gain/avg_loss)`
- **边界**（显式定义，避免平台差异）：
  - `avg_loss = 0 且 avg_gain > 0` → `100`
  - `avg_gain = 0 且 avg_loss > 0` → `0`
  - 两者都为 0（完全横盘）→ `50`
- **输入**：`close`
- **参数**：`period ∈ [2, 500]`，默认 14；参考线 30/50/70 仅用于渲染，不参与计算
- **初始值**：下标 `n` 首次输出
- **预热长度**：`n + 1` 根
- **批量/增量**：状态 `(n, prev_close, avg_gain, avg_loss, acc_gain, acc_loss, deltas, seeded)`
- **缺失/零值**：`avg_loss = 0` 走边界，不产生 inf
- **输出**：单序列
- **版本**：1
- **测试**：连续上涨（→100）、连续下跌（→0）、完全横盘（→50）均有 fixture 用例

---

## 4. ATR（Average True Range，Wilder）

- **公式**：
  - `TR_0 = high_0 - low_0`
  - `TR_t = max(high-low, |high - close_{t-1}|, |low - close_{t-1}|)`
  - 首个 `ATR_{n-1} = mean(TR_0..TR_{n-1})`
  - 之后 `ATR_t = (ATR_{t-1}*(n-1) + TR_t) / n`
- **ATR %**：`ATR_t / close_t * 100`；`close = 0` 时返回 `null`
- **输入**：`high, low, close`
- **参数**：`period ∈ [1, 500]`，默认 14
- **初始值**：下标 `n-1` 首次输出
- **预热长度**：`n`
- **批量/增量**：状态 `(n, prev_close, atr, tr_sum, count, seeded)`
- **缺失/零值**：`high/low` 缺失视为数据错误，不静默补 0（由数据层保证）
- **输出**：`atr`、`atr_pct` 两个独立指标
- **版本**：1
- **测试**：跳空行情（gap 用例）显著抬高 ATR

---

## 5. Volume MA

- **公式**：`VMA_t = mean(volume_{t-n+1} ... volume_t)`
- **输入**：`volume`（口径由数据源声明：base / quote，不得混用）
- **参数**：`period ∈ [1, 500]`，默认 20
- **初始值 / 预热**：下标 `n-1` / `n`
- **批量/增量**：与 SMA 同构，作用于 `volume`
- **缺失/零值**：成交量 0 是合法值，参与均值
- **输出**：单序列
- **版本**：1

---

## 6. VWAP

- **公式**：
  - `HLC3 = (high + low + close) / 3`
  - `VWAP_t = Σ_{i∈session} HLC3_i * V_i / Σ_{i∈session} V_i`
  - 成交量加权方差：`var_t = (Σ HLC3_i² * V_i / Σ V_i) - VWAP_t²`
  - 标准差带：`band_t(k) = VWAP_t ± k * sqrt(max(0, var_t))`，`k ∈ {1, 2, 3}`
- **口径声明**：基于 K 线的近似 VWAP，**不等于**逐笔成交口径
- **锚定方式**：
  | mode | Session 起点 |
  |---|---|
  | `day_utc` | UTC 00:00（加密默认） |
  | `day_local` | 本地 00:00（按 `tz_offset_minutes` 偏移） |
  | `week_utc` | UTC 周一 00:00 |
  | `anchored` | 固定 `anchor_ts`，之前返回 `null` |
  | `session` | 传入交易时段表或内置市场日历匹配；两者皆无回退 `day_utc` 并标记 partial |
- **内置市场日历**（`market` 参数）：`crypto`、`us`、`hk`、`cn`、`jp`、`tw`、`kr`；按固定 UTC 偏移生成每日重复时段，周末休市（不含节假日）。DST 期间可能有 1h 误差，精确时段请显式传入 `sessions`。
- **输出线**（`output` 参数）：`vwap`（默认）、`upper_1/lower_1`、`upper_2/lower_2`、`upper_3/lower_3`
- **参数**：`mode`、`output`、`market`、`tz_offset_minutes ∈ [-720, 840]`、`anchor_ts`、`sessions`
- **参数校验（Python/TS registry 一致）**：`mode`、`output`、`market` 只接受枚举值；`anchor_ts` 为整数毫秒时间戳（`>= 0`）；`sessions` 为 `[[start, end], ...]`，start/end 是相对市场本地 00:00 的分钟数，要求 `0 <= start < end <= 1440`。非法参数抛 `ValueError`，不得静默忽略。
- **质量语义**：
  - `anchored` 缺 `anchor_ts`：无法确定锚点，quality=`insufficient`（detail 说明缺参），值为 `null`；
  - `session` 同时缺 `market` 与 `sessions`：回退 `day_utc`，`session_fallback=true`，quality=`partial` 并在 detail 透出 `session_fallback`；
  - 预热窗口之外的值全部为空 → quality=`insufficient`；部分为空（如锚点之前）→ quality=`partial`；
  - 数据源能力为 `UNSUPPORTED` / `NOT_IMPLEMENTED` 时原样透传 quality=`unsupported`，不降级成 `partial`。
- **初始值**：Session 内首根有成交量的 K 线
- **预热长度**：1（但 Session 初期数值不稳定）
- **零成交量**：`cum_volume = 0` 时返回 `null`；成交量为 0 的 K 线不改变累计值
- **跨 Session**：`session_start` 变化即重置累计量
- **输出**：VWAP + 3 组标准差带（通过 `output` 选择单线输出）
- **版本**：2

---

## 7. RVOL（Relative Volume）

- **公式**：`RVOL_t = V_t / mean(V_{t-n} ... V_{t-1})`
- **关键点**：历史均值**不包含当前 K 线**
- **参数**：`period ∈ [2, 500]`，默认 20
- **初始值**：下标 `n` 首次输出
- **预热长度**：`n + 1`
- **未收盘值**：`update(closed=false)` 得到的是临时 RVOL，调用方必须标记；不得与收盘值直接比较
- **零值**：均值 `<= 0` 时返回 `null`，不返回 inf
- **参考分级**（仅 UI 文案，不参与计算）：`<0.5 明显缩量 / 0.5–1 缩量 / 1–2 正常 / 2–3 明显放量 / 3–5 异常放量 / >=5 极端放量`
- **输出**：单序列
- **版本**：1

---

## 8. 状态机（所有递归指标共用）

```
状态：
  confirmed_state       上一根已确认 K 线之后的状态
  confirmed_ts          已确认 K 线的时间戳
  provisional_value     当前未收盘 K 线的临时值（不写回状态）
  checkpoints[]         每 256 根保存 (index, confirmed_state)
  revision              修正计数
```

| 事件 | 处理 |
|---|---|
| 未收盘更新 | 从 `confirmed_state` 计算临时值；不追加序列、不推进 `confirmed_ts`；重复调用结果恒定 |
| 收盘提交 | 从 `confirmed_state` 用最终 OHLCV 计算；追加序列；推进 `confirmed_ts` |
| 同一根重复收盘 | OHLCV 相同 → 幂等，返回 `committed=false` |
| 同一根收盘但 OHLCV 不同 | 从"上一根状态"重算该根（`_state_prev`），不重新初始化 |
| 未收到临时值直接收盘 | 直接从 `confirmed_state` 计算，结果正确 |
| 新 K 线先于收盘确认到达 | 不自动提交上一根，返回 `unconfirmed_gap=true`，由调用方补齐 |
| 跳根（时间间隔 > 1 根） | 照常提交，返回 `needs_backfill=true` |
| 乱序（早于 `confirmed_ts`） | 抛 `OutOfOrderCandle`，调用方整体重算 |
| 深层历史修正 | `apply_correction(candles, index)`：找 `index-1` 之前最近的 checkpoint，从该状态重放；无 checkpoint 则从序列起点重放 |

**禁止**：在修正点重新初始化 EMA/RSI/ATR（会因种子变化导致数值漂移）。

---

## 9. 双实现一致性

- 两侧实现逐行同构，状态变量顺序一致。
- 交叉校验：19,571 个数据点，最大绝对偏差 `2.27e-13`（`volatile/sma:20`），属于 float64 求和顺序差异。
- fixture 由独立参考实现生成：SMA/VolumeMA/RVOL 用 numpy 滑窗；EMA 用闭式加权和；RSI/ATR 用 O(n²) 从头重算；VWAP 用分组 cumsum。**不使用待测实现生成期望值**。
- 未安装 TA-Lib（无 C 依赖），因此未做 TA-Lib 逐点比对；EMA 的 SMA 种子规则与 TA-Lib 一致，RSI 横盘取 50 为显式约定（TA-Lib 此处返回 0），已在第 3 节标注。

---

## 10. CVD（累计主动成交量差）

> 2026-12-03 修复：CVD 指标 `version` 由 1 升至 2。旧实现把累计值放在实例字段并在
> `_step` 里直接累加，provisional / 收盘 / 末根修正三条路径会重复累加（10 根 K 线实测
> 40.0，而批量参考为 20.0；末根 tick 修正实测 22.0，而应为 21.0）。v2 改为纯函数状态：
> `_initial_state()` 返回 `0.0`，`_step(state, candle)` 返回
> `(state + delta, state + delta)`，不读也不写实例字段。

- **公式**：
  - `Delta_t = 2 × TakerBuy_t − Total_t`（等价于 `主动买 − 主动卖`）
  - `CVD_t = Σ_{i=0..t} Delta_i`（从传入序列起点累计）
  - `basis=base`：`TakerBuy = taker_buy_base`、`Total = volume`（基础币量口径）
  - `basis=quote`：`TakerBuy = taker_buy_quote`、`Total = quote_volume`（计价币口径）
- **输入**：`volume`、`quote_volume`、`taker_buy_base`、`taker_buy_quote`（Binance K 线第 5/7/9/10 列）
- **参数**：`basis ∈ {base, quote}`，默认 `base`
- **缺失值**：taker 或对应总量为 `null` 时该根输出 `null`，累计状态保持不变（绝不按 0 计入）；
  整段都缺失时 `quality = partial`
- **初始值 / 预热长度**：第 1 根有完整 taker 数据的 K 线 / 1
- **批量 / 增量**：状态只有一个累计值 `cum`，`step(cum, candle) -> (cum + Delta, cum + Delta)`；
  `warmup` 逐根提交，结果与 `cvd_series` 一致
- **未收盘（provisional）**：用 `confirmed_cum + Delta` 派生临时值，不追加序列、不推进
  `confirmed_ts`，重复 tick 结果恒定
- **收盘提交**：用最终 taker / 总量从 `confirmed_cum` 计算并提交
- **幂等判定**：`same_bar` 比较 `open/high/low/close/volume + quote_volume + taker_buy_base + taker_buy_quote`；
  OHLCV 相同但 taker 变化时必须走 corrected 路径（该判定对全部指标生效）
- **末根修正**：从 `state_prev`（上一根确认后的累计值）重算该根，不重新初始化；结果等于用
  修正后的 K 线批量重算
- **历史修正**：`apply_correction(candles, index)` 全段重放并同步 `state`（CVD 无需 checkpoint）
- **输出**：单序列
- **版本**：2（2026-12-03：修复 provisional / 修正路径重复累计；`same_bar` 纳入 taker 字段）

---

## 11. Swing High / Swing Low

- **参数**：`left=5`、`right=5`（均 >= 1）
- **窗口**：最近 `left + right + 1` 根；候选点为窗口下标 `left` 的那一根。
- **确认条件**：
  - Swing High：`high[候选]` 严格大于窗口内其余所有 `high`（相等不算）；
  - Swing Low：`low[候选]` 严格小于窗口内其余所有 `low`。
- **防未来数据**：只有当候选点右侧 `right` 根都收盘后，才能确认；信号在确认当根输出，
  不回溯到候选点。
- **输出**：最近一次已确认的 swing 价格；未确认前为 `null`。
- **版本**：1

## 12. BOS（Break of Structure）

- **参数**：`left=5`、`right=5`，与 Swing 共用状态。
- **突破定义**：用**收盘价**判断，不用影线：
  - `close > last_swing_high` → 向上突破（`event = +1`）；
  - `close < last_swing_low` → 向下突破（`event = -1`）。
- **BOS 判定**：`previous_trend == 0`（首次突破）或 `event == previous_trend`（顺势突破）。
- **状态更新**：突破后对应的 swing 失效（置空），趋势方向更新；同一根只输出一次。
- **输出**：`+1` / `-1`，其余 `null`。
- **版本**：1

## 13. CHoCH（Change of Character）

- **参数 / 突破定义**：与 BOS 相同。
- **CHoCH 判定**：`previous_trend != 0` 且 `event != previous_trend`（逆势突破）。
- **输出**：`+1` / `-1`，其余 `null`；只在反转当根出现。
- **版本**：1

## 14. FVG（Fair Value Gap）

- **构成**：第 `i-2`、`i-1`、`i` 三根；只在第 `i` 根收盘后成立。
- **多头缺口**：`low[i] > high[i-2]`，缺口 `top = low[i]`、`bottom = high[i-2]`，
  指标值 `= low[i] - high[i-2]`（正）。
- **空头缺口**：`high[i] < low[i-2]`，缺口 `top = low[i-2]`、`bottom = high[i]`，
  指标值 `= high[i] - low[i-2]`（负）。
- **输出**：仅形成当根输出缺口大小，其余 `null`；不把后续填补写回历史。
- **填补进度**：`fvg_events()` 用后续 K 线计算 `fill_ratio`（0~1）与 `filled`，
  只用于事件/扫描，不改变指标序列。
- **版本**：1

> 以上结构类指标均要求输入按时间升序、只使用已收盘 K 线计算；未收盘末根只能派生
> provisional 值，不得回填到更早的 bar。
