# 审计进度（AUDIT_PROGRESS）

> 恢复审计时**以本文件为准**，不以聊天记录为准。
> 规则：一轮只推进一个阶段；每阶段「读源码 → 拿实测/测试证据 → 修可确认的问题 → 补回归 → 提交」。
> 没有证据的猜测必须标记「待验证」，不得写成结论。

环境：NixOS，Python 3.13（`.venv`），FastAPI/Uvicorn 单 worker，SQLite WAL；
数据目录 `/run/media/lilei/DATATB/FinPulse`（autofs + NTFS，便携盘），交易库 `trading.db`。
真实资金下单全程禁用（live readiness = false）。

## 阶段状态

| 阶段 | 内容 | 状态 | 产出 |
|---|---|---|---|
| 0 | 文档体系与证据口径 | ✅ 完成 | 本文件、`TRADING_AUDIT.md`、`SECURITY_AUDIT.md`、`TRADING_PRICE_SYNC.md`、`DATA_QUALITY_AUDIT.md` |
| 1 | 交易与凭据（P0）：订单状态机、外部下单同步、UNKNOWN 恢复、密钥环启动竞态、存储身份 | ✅ 完成 | TR-01…TR-13（含线上幽灵单锁死 P0） |
| 2 | 行情数据（P1）：K 线合并/聚合、OI/CVD 口径、REST 覆盖 WS、缺口回填 | ✅ 完成 | DQ-01…DQ-04 全部已修（DQ-02 走方案 A）；OI/CVD/双所边界已实测；遗留 ETH/SOL 历史空洞 |
| 3 | 异步与限频（P1）：事件循环阻塞、任务监管、429/418、客户端复用 | ✅ 完成 | AR-01/AR-02/AR-03 均已修 |
| 4 | 性能与可观测（P2）：soak 基线、健康面板、结构化日志 | 🟡 部分 | 短窗口基线 + `/api/health` 聚合已完成；**≥24h 长跑经用户决定暂不做** |
| 5 | 安全与跨平台（P1/P2）：凭据边界、Electron、Windows/NixOS 差异 | 🟡 部分 | SEC-01/02/03 全部已修（SEC-01 已实机确认）；Windows 与依赖审计未跑 |

## 重启验证（2026-12-09 12:14 / 12:18）

`systemctl --user restart finpulse-backend` 后逐项核对，全部符合预期：

```text
GET /api/trading/v1/status
  storage.db_path = /run/media/lilei/DATATB/FinPulse/trading.db
  storage.portable_active = true   storage.degraded = false
  paper READY / okx-demo READY(trading=true) / binance-readonly READY(trading=false)
  streams.okx-demo.last_message_age_s = 28   positions_connected = true

日志
  [app.market_data.history_guard] V2 history guard 已启动：3 symbols × 4 intervals
  [app.trading.service] 交易库就绪：/run/media/lilei/DATATB/FinPulse/trading.db

1m 缺口回填（DB 只读复核）
  repair_tasks#211 BTCUSDT 1m 1796731980000..1796785620000  status=done attempts=1
  原缺口区间现有 895 行（预期 ~894），缺口消失；仅剩当前未走完的尾根

错误语义（活体验证）
  GET /api/trading/v1/account/no-such-account -> 409 {"quality":"not_ready","retryable":true}
```

## 阶段 3 发现

| ID | 级别 | 问题 | 证据 | 状态 |
|---|---|---|---|---|
| AR-01 | P1 | V2 行情不共享 V1 的币安封禁状态：V1 已知被封到某个时刻，V2 仍每 300s 继续请求，可能延长封禁 | `app/market_data/ccxt_adapter.py` 只依赖 ccxt 内部 limiter，未引用 `binance_ratelimit` | 已修：`CcxtAdapter(limiter=...)`，封禁窗口内直接抛 `RateLimited` 不发请求；撞 418/429 回喂共享限频器 |
| AR-02 | P2 | 交易接口把「账户初始化中」当 502（网关错误），前端显示「数据异常」、运维误判 | 重启时 `GET /account/okx-demo` 连续 502 | 已修：`_trading_error()` 映射 not_ready→409；新增全局 `TradingServiceError` 处理器，未捕获也不再冒 500 |
| AR-03 | P2 | 资讯源 429 无冷却：coindesk 每轮都请求、每轮都 429（10 分钟 6 次） | `app/news/feeds.py` 仅 `raise_for_status()`，无 Retry-After/冷却 | 已修：`fetch_one` 入口检查冷却，429/403/503 解析 `Retry-After`（秒或 HTTP 日期）+ ±20% 抖动，默认 600s、上限 1h；冷却状态进 `/api/news/status.feed_cooldowns` |

已核查、未发现问题：凭据读取 `resolve()` 走 `to_thread` + timeout（不阻塞事件循环）；调度器三个同步任务持有引用并各自兜异常；`_attach_source` 有内部 try/except；限频器本身（滚动 60s 权重、90% 余量、418/429/451 区分、Retry-After、解禁唤醒）实现完整。

## 阶段 4 进展：可观测与基线

### `/api/health` 聚合（新增字段）

```json
{
  "problems": ["人类可读的跨模块故障，正常时为空"],
  "trading": {"enabled": true,
              "storage": {"db_path": "...", "degraded": false, "writable": true},
              "accounts": [{"account_id": "okx-demo", "status": "READY", ...}],
              "silent_streams": [], "reconciliation": {"runs": 4, "last_error": ""}},
  "repair": {"pending": 0, "running": 0, "done": 21, "failed": 0, ...}
}
```

反例记录（本轮踩到并修掉）：第一版把「私有流静默」直接写进 `problems`，安静行情下
OKX 不推持仓变动 → 立刻出现 `私有流静默：okx-demo` 的假警（15/24 个样本命中）。
现改为：流静默只作为**观察值**（`silent_streams`），是否算故障由
`TradingService._stream_silent()`（静默 **且** 对账停摆）单独判定，账户状态只有
`DEGRADED/CREDENTIAL_ERROR/KEYRING_LOCKED` 才进 `problems`。

### 短窗口基线（`scripts/soak_probe.py`，真实执行，不是估算）

环境：NixOS，单 uvicorn worker，重启后开始采样，`/proc/<pid>` 外部采样。

| 窗口 | 时长 | RSS | 线程 | fd | health 中位 | trading 中位 |
|---|---|---|---|---|---|---|
| A 重启后立即 | 5.0 min | 503.8 → 657.7 MB（+154 MB） | 44 → 35 | 148 → 110 | 6 ms | 3 ms |
| B 启动 7 分钟后 | 3.9 min | 657.8 → 667.9 MB（+10 MB） | 35 → 35 | 111 → 109 | 7 ms | 3.7 ms |

判读（明确写清边界）：

- **窗口 A 是预热期**：K 线历史装载、归档扫描、缓存填充，RSS 上升不代表泄漏。
- **窗口 B 才接近稳态**：4 分钟 +10 MB，线程/fd 已平稳，`ws_clients=1` 不变。
- 4 分钟不足以判定内存泄漏，**不能写成"无泄漏"**；需要 ≥24h 样本复核。
- `health_ms` 偶发 262/277/350 ms 尖刺（约每 100 秒一次），中位 6–7 ms。尖刺出现在
  周期任务做重活时，探活超时若设 1s 仍安全；是否值得优化留待长跑后判断。

复现：

```bash
.venv/bin/python scripts/soak_probe.py --minutes 5 --interval 10 --json /tmp/soak.json
```

样本文件：`/tmp/soak-2026-12-09.json`（窗口 A）、`/tmp/soak-2.json`（窗口 B）。

## 阶段 1 已完成核查（含证据）

见 `TRADING_AUDIT.md` 的「已确认并修复」与「已核查、未发现缺陷」两张表。要点：

- 价格链路 6 条（TR-01…TR-06）：有实测数据（books5 100ms / bbo-tbt 10ms / REST 往返 0.65–1.97s）与报文层断言。
- 存储与持久化 2 条（TR-07、TR-08）：`synchronous=FULL`；便携盘未挂载时禁止开仓并给出原因。
- 私有流有效性 1 条（TR-09）：静默 + 对账停摆 → DEGRADED。
- 状态机、幂等、UNKNOWN 恢复、外部订单导入、密钥环恢复：**已有测试覆盖，逐条读过实现，未发现缺陷**。

## 待验证 / 未覆盖（不得当成已修复）

1. Windows 11 实机（密钥环 DPAPI、打包、Electron 进程管理）——本轮未验证。
2. 真实 OKX demo 下单链路的端到端时序（本机无可用 demo key 轮换权限，未执行）。
3. 长时间 soak（>24h）与内存曲线——未运行，`scripts/indicator_soak.py` 只覆盖指标侧。
4. 交易所侧 429/418 的真实退避效果——未构造实盘限频。
5. 便携盘掉线（运行中断开）时 SQLite I/O 失败的表现——只在启动期做了身份校验，运行期未做故障注入。
6. hedge 模式下单（见 `TRADING_AUDIT.md` 缺口 1）。
7. 前端 `storage.degraded` 横幅只在代码层验证，未在真实降级环境下目视确认（本机便携盘正常）。

## 收尾状态（2026-12-09 13:0x）

用户决定：**暂不做 ≥24h 长跑**；DQ-02 选**方案 A**；其余按顺序收尾。

已完成：

1. **DQ-02 方案 A**（`c15df0c`）：v2 权威库接入 V1 K 线 WS，落盘 30min→1min，
   启动预热 + 90s 保活。活体验证：未收盘 5m 根 25s 内 close/volume 均在变，
   `source=ws`，落盘延迟 0–7s，`/api/kline-health` missing=0 quality=ok。
2. **OI/CVD + 双所边界**（`398d009`）：实测 OKX 日线按 **UTC+8** 分桶
   （16:00 UTC），与项目 UTC 口径冲突 → `okx_klines.fetch()` 源头拒绝 1d 及以上；
   Binance OI 支持 5m–1d（~29 天），OKX rubik 也支持 5m；CVD 仅 Binance 可算。
3. **SEC-01 实机确认**（`8d89c0c`）：本机 chrome-sandbox 非 setuid，但
   userns 可用，探针在 X11/Wayland 下都能以 sandbox 启动（require/process 均 undefined）
   → 启动脚本默认开启沙箱，保留 `FINPULSE_ELECTRON_NO_SANDBOX=1` 回退。
4. **UI 抖动**（`27c798f`）：毫秒数改定宽 + tabular-nums，价格模式按钮不再跳。

仍开放（按优先级）：

1. ETHUSDT / SOLUSDT 历史空洞（Vision 对账显示该日 compared=0）。
2. 22h 以上的 soak 与 health 尖刺来源（用户暂缓）。
3. Windows 11 实机：DPAPI 凭据、安装包、打包签名。
4. `pip-audit` / `npm audit` / gitleaks 全历史扫描未执行。
5. hedge（long/short）模式下单：API 支持 `position_side`，UI 未接。

## 已知的运维风险（记录，不在本轮修复）

- 交易库位于 autofs 挂载的 NTFS 便携盘：盘未挂载已在启动期拦截（TR-08），但**运行中断开**仍会让 SQLite 报 I/O 错误；需要在阶段 3 增加运行期检测与只读降级。
- 服务用单 worker 运行，多 worker 会被 `TradingService.start()` 拒绝（已实现）。
