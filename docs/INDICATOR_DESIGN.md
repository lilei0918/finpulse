# I0 指标引擎设计（修订版）

日期：2026-12-02（依据审核意见修订）
配套审计：`docs/INDICATOR_AUDIT.md`
公式口径：`docs/INDICATOR_FORMULAS.md`
状态：I0 设计修订完成，I1 已实现（见 `docs/INDICATOR_I1_REPORT.md`）

---

## 0. 已确认的四项决策

| 决策 | 结论 |
|---|---|
| 副图方案 | 长期目标 v5 原生 Pane；I1 不升级；I2 前执行独立 **I2-spike**，通过则方案 C，否则方案 A；**不采用方案 B**；未经确认不合并 v5 迁移 |
| 计算分工 | TS 负责可见图表与即时调参；Python 负责后台快照、衍生品、事件、扫描、回测；两侧共用公式规范 + 参数 Schema + 版本 + Golden Fixture |
| 默认指标 | 四图：EMA9 / EMA21 / Volume MA20；单图：EMA9/21/50 + VWAP + Volume MA20 + RSI14 + ATR14（状态栏）+ RVOL20（状态栏）；合约额外支持 OI/CVD/Liquidation/Funding/Premium；SMC 默认关闭 |
| 旧均线 | 保留 MA5/10/20/60，迁移为 SMA5/10/20/60，新增「经典均线」预设，用户配置版本化迁移，不删除 |

---

## 1. 目标与边界

**目标**：只读终端内的统一指标计算能力，覆盖技术指标、成交量/波动率、永续资金面、SMC 结构，并为扫描与回测预留结构化输出。

**边界**：不下单、不接管账户、不重构工作区、不擅自升级图表库、不为目录美观重排文件。

---

## 2. 分层

```text
行情源（WS / REST / 归档）
        │
        ▼
Candle Integrity Layer（连续性、重复、乱序、缺口、未收盘标记、来源标记）
        │
        ├──► Indicator Engine (Python) ──► Indicator Cache ──► Snapshot API / Event Bus
        │
        ▼
/api/klines（原始数组，保持兼容）
        │
        ▼
Indicator Engine (TS) ──► ChartPanel（主图 + 副图 + 图例）
```

---

## 3. 递归指标状态机（修订）

### 3.1 状态字段

| 字段 | 含义 |
|---|---|
| `confirmed_state` | 上一根已确认 K 线之后的状态，只能由收盘事件推进 |
| `confirmed_ts` | 已确认 K 线时间戳 |
| `confirmed_candle` | 已确认 K 线的 OHLCV，用于幂等与修正判定 |
| `state_prev` | 提交上一根**之前**的状态，用于单根修正 |
| `provisional_value` / `provisional_ts` | 当前未收盘 K 线的临时值，**不写回状态** |
| `checkpoints[]` | 每 256 根保存 `(index, confirmed_state)` |
| `revision` | 修正计数 |
| `candle_revision` | 由调用方提供的 K 线修订号（可选，用于识别同一时间戳的多次修正） |
| `data_source` | 参与缓存 key，数据源切换即失效 |
| `calculation_version` | 指标 `version`，公式改动必须 +1 |

### 3.2 事件处理表

| 事件 | 行为 | 返回标记 |
|---|---|---|
| 未收盘更新 | 从 `confirmed_state` 计算临时值；不追加序列、不推进 `confirmed_ts` | `provisional=true` |
| 收盘提交 | 从 `confirmed_state` 用最终 OHLCV 计算；追加序列；推进 `confirmed_ts` | `committed=true` |
| 同一根重复收盘（OHLCV 相同） | 幂等，不改变状态与序列 | `committed=false` |
| 同一根收盘但 OHLCV 不同 | 用 `state_prev` 重算该根，不重新初始化 | `corrected=true` |
| 未收到临时值直接收盘 | 直接从 `confirmed_state` 计算 | 正常 |
| 新 K 线先于收盘确认到达 | **不自动提交**上一根，标记需要补齐 | `unconfirmed_gap=true` |
| 跳根 | 照常提交，标记需要回补 | `needs_backfill=true` |
| 乱序（早于 `confirmed_ts`） | 抛 `OutOfOrderCandle` | 调用方整体重算 |
| 深层修正 | `apply_correction(candles, index)`：取 `index-1` 之前最近 checkpoint 重放；无 checkpoint 从起点重放 | `revision += 1` |

### 3.3 伪代码（与实现一致）

```python
def update(candle, closed):
    if confirmed_ts is not None and candle.ts < confirmed_ts:
        raise OutOfOrderCandle

    if candle.ts == confirmed_ts:
        if confirmed_candle.same_bar(candle):
            return idempotent_result()
        correct_last(candle)          # 用 state_prev 重算
        return corrected_result()

    if not closed:
        unconfirmed_gap = provisional_ts is not None and candle.ts > provisional_ts
        _, value = step(confirmed_state, candle)   # 纯函数，不写回
        provisional_ts, provisional_value = candle.ts, value
        return provisional_result(unconfirmed_gap)

    needs_backfill = interval and confirmed_ts and candle.ts > confirmed_ts + interval
    commit(candle)                     # state_prev = state; state, value = step(state, candle)
    return committed_result(needs_backfill)
```

**关键约束**：`step` 必须是纯函数（不得修改传入 state）。这样临时值不会污染正式状态，也保证批量与增量结果逐点相同。

### 3.4 历史修正

```python
def apply_correction(candles, index):
    cp = 最近的 (i, state) 满足 i <= index - 1
    if cp 不存在: 从起点完整重放（series 清空）
    else: 保留 series[:cp.i+1]，从 cp.state 重放 candles[cp.i+1:]
    重建 checkpoints（只保留 <= cp.i 的，重放过程中每 256 根重新写入）
```

**禁止**在修正点重新初始化递归状态。EMA 的种子、RSI 的平均涨跌幅、ATR 的平均 TR 都会因重新初始化产生长期漂移。

---

## 4. 缓存与共享

### 4.1 Key

```text
(exchange, market_type, instrument_id, timeframe, data_source,
 indicator_name, params_hash, calculation_version, session_config)
```

可选追加 `data_version`（K 线长度 + 末根时间）与 `history_revision`。

- `params_hash`：规范化 JSON 的 sha1 前 12 位（Python）/ djb2（TS，仅内部一致性需要）。
- 计算结果可共享；**视觉配置（颜色、线宽、高度）不得进入 key**。
- 数据源切换、历史修正、公式版本变化都会自然失效。

### 4.2 共享实例生命周期

- `IndicatorPool` 引用计数 + LRU（默认上限 512）。
- 关闭一张图只 `release`，不销毁；引用归零后才可被淘汰。
- 淘汰只发生在 `acquire` 时，且只淘汰 `refs <= 0` 的条目。

---

## 5. 跨市场数据隔离

| 风险 | 处理 |
|---|---|
| 现货 vs 永续混用 | `market_type` 进入 key；现货与永续的 volume 口径不同 |
| 交易所混用 | `exchange` + `data_source` 进入 key |
| 计价币种不同 | `instrument_id` 保留原始符号；汇率换算只在 Premium 层做，并标注 |
| 成交量口径（base/quote/张数） | 由数据源显式声明，`Volume MA`/`VWAP`/`RVOL` 不跨口径复用 |
| 复权方式 | 股票 K 线需在数据层声明；未声明时 VWAP/RVOL 标 `partial` |
| 交易时段 | `session_config` 进入 key；VWAP 的 `session` 模式依赖外部时段表 |

`/api/klines` 保持原样；来源与质量通过响应头（`X-Tboard-Kline-Source`）与新增指标接口的 `quality/source/coverage_start` 字段表达，不破坏旧接口。

---

## 6. Capability Registry（七态）

判定维度：`exchange + market_type + instrument_id + indicator + data_source`。

| 状态 | 含义 | 触发条件示例 |
|---|---|---|
| `SUPPORTED` | 官方支持且已实现，数据可用 | BTC 永续 EMA |
| `NOT_IMPLEMENTED` | 官方支持，项目尚未接入 | I1 阶段的 OI / CVD / Liquidation / Funding |
| `UNSUPPORTED` | 数据源本身不提供 | OKX 的 CVD；股票市场的 OI |
| `INSUFFICIENT` | 历史长度不足 | 新合约算 SMA200 |
| `PARTIAL` | 可得但口径/覆盖不完整 | Yahoo 的 VWAP；TradFi 永续的 VWAP 时段 |
| `STALE` | 数据过期 | 运行时判定，由数据层提供时间戳 |
| `ERROR` | 计算或取数失败 | 异常兜底 |

**重要**：不得因为"当前代码未接入"就判定交易所不支持。已核对 Binance USD-M 官方能力（见审计文档 §5.2）：OI 历史、强平流、资金费率历史、K 线主动成交量均官方提供，属于 `NOT_IMPLEMENTED`。

---

## 7. CVD 实施优先级（I3）

1. **首选 K 线口径**：
   - `Delta_t = 2 * taker_buy_base_t - volume_t`（等价于 `taker_buy - taker_sell`）
   - `CVD_t = Σ Delta`
   - 分别支持 base 与 quote 两套口径，不得混用。
2. **必须修复的三处截断**：
   - REST K 线解析：保留第 9/10 列
   - 归档解析：`futures_klines.py` 当前 `r[1:6]` 截断，需保留 9/10
   - 前端 `Candle` 映射：当前只取 0–5，需带出 taker 字段
3. **OKX / 股票**：OKX K 线 taker 列补 0，**必须区分"真实 0"与"缺失"**（`null` vs `0`），CVD 标 `UNSUPPORTED`。
4. **aggTrade 逐笔**：作为后续精细实时方案，不默认落盘全部逐笔。

---

## 8. 数据保留策略

| 数据 | 保留 | 说明 |
|---|---|---|
| OI 5m | 365 天（可配） | 官方只给 30 天，超出部分依赖本地积累 |
| OI 1H / 1D 聚合 | 长期 | 由 5m 聚合，写入时生成 |
| Funding Rate | 长期 | 结算点数据量小 |
| Liquidation 原始事件 | 365 天 | 带 `coverage_start` |
| Liquidation 聚合 | 长期 | 1m/5m/15m/1H/4H/24H |
| Indicator Event | 365 天 | 去重 + 冷却 |
| 常规技术指标结果 | 内存 LRU | 不落盘 |

必须实现：容量上限、批量写入、定期清理、数据库大小监控。禁止无限增长。

---

## 9. 指标事件时间语义

| 字段 | 含义 |
|---|---|
| `candle_timestamp` | 信号所在 K 线的开盘时间 |
| `signal_timestamp` | 指标值满足条件的时刻（未确认时为该 K 线内） |
| `confirmed_timestamp` | 信号被收盘确认的时刻；未确认时为 `null` |
| `exchange_timestamp` | 交易所事件时间 |
| `received_timestamp` | 本机接收时间 |
| `calculated_timestamp` | 计算完成时间 |

SMC 与 RSI 背离必须区分：**图形所在时间**（可在历史图上标记过去的 Swing 位置）与**确认时间**（不得回填到过去）。事件 ID 必须包含 `exchange + market_type + instrument_id + timeframe + data_source + indicator + params_hash + version`，避免现货/永续/跨所冲突。

---

## 10. API

```text
GET  /api/indicators/meta
GET  /api/indicators/series?symbol=&interval=&names=ema:9,21|rsi:14&limit=1500&source=
GET  /api/indicators/snapshot?symbols=&interval=&set=
GET  /api/derivatives/oi|funding|liquidation|cvd   （I3）
```

返回结构：

```json
{
  "series": {
    "ema:9": { "times": [], "values": [], "quality": "ok", "version": 1,
               "source": "binance-contract", "coverage_start": 1796000000000, "detail": "" }
  }
}
```

`/api/klines` 不变。

---

## 11. 前端结构

```text
web/src/indicators/
  types.ts base.ts registry.ts engine.ts index.ts
  compute/{trend,momentum,volatility,volume,vwap}.ts
web/src/components/  （I2）
  IndicatorPicker.tsx IndicatorLegend.tsx IndicatorPane.tsx
```

I1 只交付 `web/src/indicators/`，不改 `Chart.tsx`、不加 UI。

### 副图（I2 决策前）

- 方案 A：单 Chart 多 priceScale + scaleMargins，最多 2 个副图，高度三档预设。
- 方案 C：v5 原生 Pane，需 I2-spike 通过。

---

## 12. 性能预算与实测

| 场景 | 预算 | Python 实测 p50 | TS 实测 p50 |
|---|---|---|---|
| 5000 根 × 8 指标批量 | < 60ms | 28.5ms | 15.1ms |
| 8 指标单根增量 | < 2ms | 0.015ms | 0.013ms |
| 参数修改重算 | < 80ms | 2.0ms | 0.93ms |
| 深层修正（index 2500） | — | 0.79ms | 0.55ms |
| 四图 24 序列保留内存 | < 30MB | 3.66MB | 2.69MB |

详见 `docs/INDICATOR_PERFORMANCE.md`。

---

## 13. 路线

| 阶段 | 交付 | 状态 |
|---|---|---|
| I0 | 审计 + 设计（修订） | 完成 |
| I1 | 7 类基础指标双实现 + fixture + 测试 | 完成，待审核 |
| I2-spike | v5 Pane 验证（独立分支，不合并） | 待启动 |
| I2 | 指标 UI、预设、持久化 | 待 I2-spike 结论 |
| I3 | OI / CVD / Liquidation / Funding / Premium | 待审核 |
| I4 | SMC 结构 | 待审核 |
| I5 | Snapshot + Event | 待审核 |
| I6 | 全量回归 | 待审核 |

---

## 14. I2-spike 计划（待执行）

1. 独立分支 `spike/lwc-v5`，仅升级 `lightweight-charts` 到 5.x。
2. 迁移 `Chart.tsx` 的 `addLineSeries` / `addHistogramSeries` / `addCandlestickSeries` 到 `addSeries(...)`。
3. 验证：四图、成交量、RSI、OI、CVD 多副图、十字光标同步、时间轴同步、副图高度拖拽、主题切换、四图同时运行。
4. 与当前版本对比：首屏、四图完成时间、React commits、内存、FPS。
5. 兼容性：Electron 38、Windows 11、NixOS（Wayland）。
6. 产出 `docs/INDICATOR_V5_SPIKE.md`，给出 go / no-go；**不合并**，等确认。
