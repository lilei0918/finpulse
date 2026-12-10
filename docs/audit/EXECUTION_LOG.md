# 整改执行日志（基准 852d472）

> 规则：**先复核、再动手**。每条记录写清"审计怎么说 → 实际源码是什么 → 结论（确认/部分误报/不成立）→ 处理"。
> 未运行过的验证一律标「未执行」，不写"已通过"。

## 第一轮复核（2026-12-10 17:00，HEAD=852d472）

复核方式：直接读当前工作树源码 + 现有测试，未依赖报告的行号（行号与 852d472 已不完全一致）。

| ID | 审计结论 | 实际复核结果 | 判定 | 处理 |
|---|---|---|---|---|
| **DQ-01** | bars() 只看末根新鲜度与相邻间隔，50 根可冒充 1500 根 | 确认。`engine.bars()` 判据仅 `max+step+30s>=now` 且相邻跳变≤1.5×step，**命中即 return**，既不标记也不入队 | ✅ 确认（真缺陷） | 待修（需 expected 根数逻辑） |
| **DQ-02** | 最近窗口查询不带 closed/source 元数据，转换层硬编码 | 确认。`load_bars/load_recent` 只回 12 列数组，第 6 列恒为 None，`source/rank/closed/updated_at` 全部丢弃 | ✅ 确认 | 待修（需接口扩展，属契约变更） |
| **DQ-03** | 标的解析失败后放宽到其他市场 | 部分确认。`engine.bars()` 把非 spot 一律映射为 futures，并按 `native_symbol` 查库；跨市场同名是否真被命中取决于上层 Instrument 解析，**未复现** | ⚠️ 部分确认 | 待写复现用例再动 |
| **DQ-04** | 新鲜度/缺口/close time 用固定时长近似，月/年边界不符 | 确认。`engine.bars()` 用 `INTERVAL_MS[interval]` 固定步长；`kline_integrity.expected_next` **已**对 1M/1y 走真实日历，但这条读路径没用它 | ✅ 确认（读路径） | 待修（复用 expected_next） |
| **DQ-05** | Shadow 只按共同部分判 ok | 未复核（P1，留待下一轮） | ⏳ 未验证 | — |
| **DQ-06** | 聚合只累加实际出现的子行 | 确认。`aggregate_rows` 只在「子行存在但字段为 None」时给 None；**整个子周期缺失时无从发现**，不会标不完整 | ✅ 确认 | 待修（加栅格覆盖检查） |
| **DQ-08** | UPSERT 对已有未收盘根无条件覆盖；规则不含事件时间 | 部分确认。`closed=1 → closed=0` 的回退**已被守卫挡住**（报告未提）；`closed=0 → closed=0` 确实无条件覆盖，且不含 event_ts，晚到的旧快照可覆盖新快照 | ⚠️ 部分确认（比报告轻，但仍需 event_ts） | 待修（需加 event_ts 列，属迁移） |
| **WS-01** | 发完 SUBSCRIBE 即报"已订阅"，ACK/拒绝被跳过 | 确认。原代码 `self.state.connected = True` 紧跟发送；收循环 `if "data" not in msg: continue` 把 ACK 和拒绝一起丢掉 | ✅ 确认（已修） | **本轮已修** |
| **WS-03** | REST 轮询与成交流都发 Tick，REST 无事件时间 | 部分确认。WS 成交流 `ts_exchange` 取 `data["E"]` ✓；REST 轮询路径是否补事件时间**未逐行核对** | ⏳ 未验证 | 待下一轮 |
| **SEC-01** | 默认宽松 Origin，GET/WS 免检 | 确认。`_origin_guard_verdict` 宽松模式下 GET/HEAD/OPTIONS/WS 全放行；`/ws` 只记录不拒绝（`/ws/trading` 已严格） | ✅ 确认（已修一部分） | **`/ws` 本轮已改默认拒绝跨站 Origin**；HTTP GET 仍宽松（需产品决策） |
| **CI-01** | 基准提交带 `[skip ci]` | 确认存在（`852d472`/`6fcd5f8` 由自动化生成）；但这两条是我上一个 agent 会话的修补提交，**并非本轮绕过 CI** | ⚠️ 事实存在、归因需澄清 | 后续核心提交不再带该标记 |

## 本轮实际修改（2 项）

### WS-01 · 订阅 ACK 才置 ready

`app/sources/binance_ws.py`
- 发送 SUBSCRIBE 后不再立即 `connected=True`；
- 记录 `pending_ids`，收齐 ACK 或收到第一条行情才 `_mark_ready(reason)`；
- 拒绝帧（`error`）单独告警，不再被静默丢弃；
- 10 秒兜底：既无 ACK 也无数据时按已连接处理**并告警**（避免某些场景永不就绪）。

实测日志（重启后）：`[market] 就绪(first-data)`、`[chart] 就绪(subscribe-ack)`，
另有一条 `已有行情但订阅 ACK 未齐：[4,5,6,7]` —— 正是原先会谎报"已订阅"的场景。

### SEC-01 · 行情 WS 默认拒绝跨站 Origin

`app/main.py` `/ws`
- WS 不受浏览器同源策略约束，任意网页都能连 `ws://127.0.0.1` 读到全量行情/持仓；
- 改为：非本机客户端，或 Origin 不在白名单 → 直接 1008；
- 本机 Electron（`http://127.0.0.1:<port>`）与无 Origin 的 CLI 不受影响。

## 证据

- `pytest` **751 passed**（新增 3 条 ACK 测试）
- 重启后 `health: ok`，报价三源 connected，K 线 193/193（本轮未触碰数据链路）
- 提交：见 git log（本文件与代码同一提交）

## 第二轮（2026-12-10 17:20）：DQ-01 / DQ-04 / DQ-06

### DQ-01 + DQ-04 合并修：V2 读窗口改为真实周期栅格

`app/market_data/engine.py::bars()`

- 旧判据：末根新鲜 + 相邻间隔 ≤ 1.5×step，命中就 return。**问题**：本地 50 根连续
  新鲜数据满足条件，请求 1500 根也照样返回；1M/1y 用固定步长还会在月末/跨年错位。
- 新判据：`window_slots(interval, newest, limit)` 生成**真实周期起点**（1M/1y 走日历），
  逐槽位核对；完整条件 = 新鲜 ∧ 无缺槽 ∧ 槽位数 ≥ limit。
- 不完整时：`missing_ranges(slots, missing)` 按槽位切成连续区间 → 交给现有修复队列，
  然后**返回空**，让 `/api/klines` 回退 V1（REST + 归档 + 限频 + 修复）。
  窗口延伸到"上市前"的那一段不入队（无从判断，避免刷无意义任务）。

新增可复用纯函数（`app/kline_integrity.py`）：
- `window_slots(interval, newest_ts, limit)`：向前取真实周期起点
- `missing_ranges(slots, missing)`：**槽位相邻**才算连续（1M 相邻两根差 28~31 天）

端到端实测（临时库，50 根新鲜连续，请求 200 根）：
```
返回根数: 0（窗口不完整 → 回退 V1）
自动入队任务: 1
```

### DQ-06：聚合加子周期栅格校验

`app/sources/futures_klines.py::aggregate_rows(..., source_interval=None)`

- 旧行为：只在"子根存在但字段为 None"时给 None；**整个子周期缺失发现不了**，
  15m 成交量会凭空少一截且看不出来。
- 新行为：传入 `source_interval` 时校验桶内子根数；不足则成交量/成交额/笔数/
  主动买卖一律置 **None（未知）**，不写残缺总和。
- 正在形成的桶（如 3d 的第 1 天）保留部分和——它本来就不全，抹成 None 反而是错的。
- 日历周期（1w/1M/1y）不参与子根数校验（长度不固定）。
- 三处"日线→3d/1w/1M/1y"的调用点已接入 `source_interval="1d"`。

## 第三轮（2026-12-10 17:21）：DQ-08 加 event_ts + DQ-02 部分

### DQ-08：同槽位仲裁看事件时间

- `bars` 新增 `event_ts INTEGER`（可空）。来源：行内 `close_time`（币安第 6 列），
  没有则按 `ts + 周期 - 1` 推算。**只用于同槽位仲裁，不参与业务计算。**
- 迁移：`_ensure_column()` 幂等加列（`PRAGMA table_info` 判定），历史行保持 NULL ——
  不伪造事件时间，老数据按原来的"写入时刻"规则仲裁。
- UPSERT 守卫改写：
  - 已收盘：仍按 rank/updated_at（原规则不变，`closed` 不会退回开放）
  - 未收盘：**事件时间不得倒退**（`excluded.event_ts >= bars.event_ts`）；
    旧实现这一分支无条件放行，晚到的 REST 旧快照会把 WS 新快照盖掉
  - `event_ts=COALESCE(excluded.event_ts, bars.event_ts)`：后到的行没带时间也不抹掉证据

**迁移演练（在生产库副本上跑，不动线上）**

| 项 | 结果 |
|---|---|
| 备份 | `sqlite3 backup()` 在线备份 658 MB，0.8s |
| 迁移前 | 3,112,008 行，无 event_ts 列 |
| 迁移耗时 | **0.00s**（ALTER TABLE ADD COLUMN 只改元数据） |
| 迁移后 | 3,112,008 行（差 **0**），event_ts 为 NULL 的 3,112,008 行（历史行不伪造） |
| 二次打开 | `event_ts_added=False`（幂等） |

**生产应用**：重启后日志 `bars 新增 event_ts 列`，5 分钟内新写入 2,716 行带 event_ts；
抽样 `BTCUSDT 1m` 最新行 `event_ts=1796894459999`（= 该根收盘时刻）。

### DQ-02（部分）：末根不再硬编码"已收盘"

`_bar_from_row(..., closed=...)` 由调用方按 `expected_next(ts) <= now` 判定；
正在形成的那根现在返回 `closed=False`。**完整修**（读窗口带 source/rank/closed
元数据）仍需要把 `load_bars` 的返回结构扩展，留作下一轮。

## 第四轮（2026-12-10 17:30）：DQ-03 严格来源匹配

`_v2_instrument()` 原来在首选来源缺失时**放宽到 spot/okx**：

```python
item = next((it for it in items if it.symbol == symbol and it.source == preferred), None)
if item is None:
    item = next((it for it in items if it.symbol == symbol
                 and it.source in ("binance_futures", "binance_spot", "okx")), None)
```

后果：自选里少了首选条目时，`spot=false` 的请求会拿到**现货序列**（或 OKX 的
native_symbol），价格差 0.04~0.05%，但序列完全不同 —— 前端无从察觉。

实测（同一分钟、同一标的）：

```
/api/klines?symbol=BTCUSDT&interval=1h&spot=false  末收 47690.9
/api/klines?symbol=BTCUSDT&interval=1h&spot=true   末收 47716.53
```

改为严格匹配：找不到首选来源就返回 None，让调用方走 V1 的精确路径
（`spot` 参数显式控制）。测试 4 条（精确匹配 / 不借现货 / 不借合约 / 不借 OKX）。

## 三、P0 剩余项的"是否必须"复核（2026-12-10 17:32）

| ID | 报告定位 | 实际核查 | 结论 |
|---|---|---|---|
| **DQ-03** | P0 跨市场误命中 | 确认可触发（见上），已修 | **必须修，已修** |
| **SEC-02** | P0 真实账户只读边界 | 写路径有**两层**守卫：`capabilities_for()` 对非 demo/testnet/paper 强制 `read_only` 并清空 rest_order/edit/cancel/batch；`ccxt_adapter` 在多处 `raise SubmitRejected("只读/未授权模式禁止…")`；交易代码中**没有**绕过 adapter 的直连交易所调用；Binance 默认 `readonly`、OKX 默认 `demo` | **P0 过重**：写路径已封。真正待查的是"凭据是否进日志/存储/IPC"，属 P1 定向核查，不必全链审计 |
| **FE-01** | P0 前端切换竞态 | `Chart.tsx` 每轮请求持有 `AbortController`，cleanup 时 abort，且每个 `await` 后都检查 `signal.aborted`；`item.key`/`interval`/`klineEpoch` 都在 deps 里 | **可降级**：残留风险是视觉抖动，5 秒轮询自愈，不构成数据错误 |

## 第五轮（2026-12-10 18:15）：DQ-02 补完整

### 读窗口保留权威元数据

- `KlineStore.load_recent(..., with_meta=True)` 额外返回每根
  `{source, rank, closed, updated_at, event_ts}`，全部来自库，不由转换层编造。
- `engine.bars()` 改用它；`_bar_from_row` 的 `source`/`closed` 由调用方从元数据传入。
- `/api/market-data/v2/bars` 顶层 `source` 不再写死 `"ccxt"`（V2 早就不写 CCXT 行了），
  改为按实际来源汇总：单来源给该来源，多来源给 `mixed`，并新增 `sources` 数组。

**实测（真实服务）**

```
quality ok | source mixed | sources ['rest', 'ws']
  1796896800000 closed True  src rest
  1796897700000 closed False src ws
```

改造前这两根都会是 `closed=True` + `source="kline-local"`。

**既有测试的一处断言也要改**：`test_engine_uses_local_kline_window` 原本断言
`source == "kline-local"` —— 那正是被 DQ-02 认定为错误的写死行为，现改为断言
真实来源 `archive`。

## 下一轮计划（按 P0 价值排序）

1. DQ-01 + DQ-04：把 `engine.bars()` 的完整性判定换成 `expected_next` 栅格 + 覆盖根数，短路返回必须带 `partial` 标记并入队（有现成 `kline_integrity` 可复用）
2. DQ-06：`aggregate_rows` 增加子周期栅格覆盖校验，缺桶即标不完整
3. DQ-08/DQ-02：需要 `event_ts` 列 + 读取侧元数据 —— 属 schema 变更，先写迁移与回滚演练，不动生产库
4. WS-03/SEC-01（HTTP 侧）：逐路径核对后再改
