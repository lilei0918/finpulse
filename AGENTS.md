# AGENTS.md — FinPulse 开发规则

本文件是任何 Agent（Codex / DeepSeek / Claude / 其他）在本仓库工作时的**唯一工作规则来源**。
状态记录见 `docs/INDICATOR_PROGRESS.md`，恢复开发前必须先读它。

---

## 1. 项目定位

FinPulse 是个人自用的跨市场行情终端（加密现货/永续、Binance TradFi 永续、A股/港股/美股）。

**交易边界**：正式网只读查询（账户 / 持仓 / 订单）；测试网 / 模拟交易可下单。`/api/real/order`、`/api/real/cancel`、`/api/real/close/{symbol}` 三条端点存在，但正式网一律被 `BinanceRealTradingDisabledError` 守卫拦截，返回 403；`BINANCE_REAL_TRADING` 已失效，禁止设置为 true。不存在划转 / 调整杠杆 / 转账功能。
指标与分析结果只用于辅助人工判断，不得包装成确定性交易信号。

---

## 2. 工作模式

处于 **Autonomous Development Mode**：

- 不等待阶段审批，不输出"下一步计划"后就停下。
- 每完成一个可独立回滚的功能 → 跑测试 → 更新文档 → 提交 Git → 继续下一项。
- 允许回头修复此前实现的问题。
- 只有在真正阻塞（缺 API Key、需付费、不可逆数据操作、真实交易、无法解决的环境问题）时才停下询问。

每轮开始固定动作：

1. 读 `docs/INDICATOR_PROGRESS.md`，确认上次进度与下一项任务。
2. `git status` + `git log --oneline -5` 确认工作区干净、无他人未提交修改。
3. 读相关源码与文档后再动手。

---

## 3. 硬性约束（不可违反）

### 3.1 性能

必须保留 A0/A1 已完成的优化：

- Structural Sharing（`store.ts` 的 `applySnapshot`）
- Zustand 精细订阅（`useTick` / `useWatchTick`，App 根不订阅 `ticks`）
- 虚拟滚动（`@tanstack/react-virtual`）
- `ChartPanel` 为 `memo`
- 图表 `series.update()` 增量更新，不重建实例
- 有界缓存（`KlineCache` / `IndicatorPool`）

禁止：

- 每次行情更新重算全部历史指标
- 每次指标更新重建 chart 实例
- 每个指标重复请求同一份 K 线
- 每张图重复建立 WebSocket
- 无上限缓存
- 高频同步写 SQLite
- 阻塞 FastAPI 事件循环（重计算走 `asyncio.to_thread`）
- 指标状态进入 `ticks` 或 App 根订阅

### 3.2 数据真实性

- 缺失值一律 `null`，**禁止用 0 填充**。
- 不得插值伪造 OI / 强平 / 主动成交量。
- 不得把部分强平推送声称为"全市场清算总额"。
- 不得无标记混合现货/永续/不同交易所/不同计价币种/不同成交量口径。
- 数据不足时返回 `insufficient` 并说明，不伪造历史指标。

### 3.3 Git

- 一个功能一个提交，提交信息清晰、可独立回滚。
- 不覆盖用户未提交的修改，不删除用户文件，不使用 force push / reset --hard。
- 不提交 `.env`、API Key、Token、账户信息。
- 不擅自执行生产发布。

### 3.4 安全

允许模拟交易、测试网下单与真实账户只读查询。正式网禁止真实下单、撤单、调杠杆、转账、划转、修改真实账户权限、泄露密钥；三条交易端点仅服务测试网，正式网始终由守卫拦截为只读。

---

## 4. 代码约定

### 4.1 指标实现（Python + TypeScript 双实现）

- 公式唯一来源：`docs/INDICATOR_FORMULAS.md`。
- 改公式必须同步：文档 → Python → TypeScript → 指标 `version` +1 → 重新生成 fixture。
- `step()` 必须是纯函数；临时值（provisional）不得写回状态。
- 缓存 key 必须含：`exchange / market_type / instrument_id / timeframe / data_source / indicator / params_hash / version / session_config`。
- 视觉配置（颜色、线宽、高度）不得进入计算缓存 key。
- 数据源切换、历史修正、公式版本变化必须使缓存失效。

### 4.2 状态机（递归指标）

| 事件 | 行为 |
|---|---|
| 未收盘更新 | 从 confirmed_state 派生临时值，不推进状态 |
| 收盘 | 用最终 OHLCV 从 confirmed_state 计算并提交 |
| 同一根重复收盘（OHLCV 相同） | 幂等，`committed=false` |
| 同一根 OHLCV 变化 | 用 `state_prev` 重算，不重新初始化 |
| 新 K 线先于收盘确认 | 不自动提交，`unconfirmed_gap=true` |
| 跳根 | `needs_backfill=true` |
| 乱序 | 抛 `OutOfOrderCandle` |
| 深层修正 | 从最近 checkpoint 重放；无 checkpoint 从起点重放 |

**禁止**在修正点重新初始化 EMA/RSI/ATR（会产生长期漂移）。

### 4.3 前端

- 指标状态放独立 store，按 chartId 分片订阅。
- 一个 ChartPanel 只发一次 K 线请求，所有指标共用同一 `Candle[]`。
- 主题取色统一走 `palette(theme)`，不硬编码颜色。
- 配置持久化走 `web/src/storage.ts`，新增 key 需版本化。

### 4.4 后端

- `/api/klines` 保持原样（原始数组透传），新增能力走新端点。
- 新端点返回必须带 `quality` / `source` / `coverage_start`。
- 重计算不阻塞事件循环。

---

## 5. 测试要求

每次提交前至少运行：

```bash
.venv/bin/python -m pytest -q
cd web && ./node_modules/.bin/tsc --noEmit
cd web && ./node_modules/.bin/tsc -p tsconfig.indicator-tests.json
node --test web/scripts/indicator-tests.cjs
cd web && ./node_modules/.bin/tsc -b && ./node_modules/.bin/vite build
```

（`pnpm` 在沙箱内可能不可用，用 `node_modules/.bin/` 直接调用等价命令。）

必须覆盖：

- 指标准确性（golden fixture，独立参考实现生成期望值）
- 批量 vs 增量逐点一致
- 重复更新 / 重复收盘幂等
- 历史修正
- 防未来数据泄漏（逐根回放）
- 性能（批量 / 增量 / 修正 / 内存 / 长稳）

无法实测的部分（如 Windows 11）必须如实标记"未验证"，不得虚构。

---

## 6. 环境备忘

- 工作目录：`/home/lilei/Documents/finpulse`
- Python：`.venv/bin/python`（3.12）
- 沙箱内无 `systemctl`、`cat`、`grep`、`tail`、`pnpm` 在 PATH 上；`git` 需用
  `/nix/store/rq1vg974qcxzb9dazz9dbq2qm72r9fa4-git-2.55.0/bin/git`
- Node：`node` 可用（22.x），TS 测试走 `tsc` 编译 + `node --test`
- 无 TA-Lib（需 C 库），不作为阻塞项
- 后端端口 8765，systemd 用户服务 `finpulse-backend.service`

---

## 7. 文档职责

| 文档 | 作用 | 何时更新 |
|---|---|---|
| `docs/INDICATOR_PROGRESS.md` | 任务状态、当前进度、下一项 | 每完成一项立即更新 |
| `docs/INDICATOR_AUDIT.md` | 源码审计与能力矩阵 | 发现新事实时 |
| `docs/INDICATOR_DESIGN.md` | 架构与决策依据 | 架构变化时 |
| `docs/INDICATOR_FORMULAS.md` | 公式与口径唯一来源 | 改公式时 |
| `docs/INDICATOR_PERFORMANCE.md` | 性能数据 | 每次性能测试后 |
| `docs/INDICATOR_FINAL_REPORT.md` | 最终交付报告 | 全部完成时 |

**恢复开发时以 `INDICATOR_PROGRESS.md` 为准，不以聊天记录为准。**
