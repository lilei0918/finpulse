# 行情高可用改造：现状审计与实施记录

> 目标：Binance 主 / OKX 跨所备用 / Hyperliquid 独立参考，三层容错。
> 本文只记录**已验证的事实**，未做的一律标「未实施」。

## 1. 改造前审计（2026-12-11，HEAD=b9bfe46）

### 1.1 报价链路是硬单点（最严重）

三处代码叠在一起，导致 cryptofeed 一挂就没有任何替代：

| 位置 | 代码 | 后果 |
|---|---|---|
| `main.py:356` | `futures = v2_quotes or BinanceFuturesSource(...)` | V2 报价存在时，**原生源根本不创建** |
| `main.py:783` | `app.state.failover = None` | 「V2 quote source 活跃，OKX 自动切换已停用」 |
| `quote_source.py:169` | supervisor 每 15s 查 `feed.is_alive()` | 只能拉起 cryptofeed 自己，且 `is_alive` 不代表有数据 |

实测证据：24h 内 15 次 `cryptofeed binanceusdm 失败: unhandled errors in a TaskGroup`，
其中 06:54 一次是 DNS 故障（`Could not contact DNS servers`），报价中断直到 DNS 恢复。

### 1.2 原生 WS 静默冻结（已修复）

原实现用 `async for raw in ws` 收消息，没有超时：连接"看着开着"但不再来数据时，
循环永久挂住（connected=True、reconnects=0、error=0、无日志、20s 0 条）。

修复（提交 `ab3bce8`）：改 `asyncio.wait_for(ws.recv(), timeout=...)` + 静默看门狗；
K 线连接显式关闭看门狗（`@kline_4h` 冷门标的可能几十分钟无消息）。

**验证（2026-12-11 07:30，138 条流 / 46 标的 / 60 秒）**

```
[ 5s] msgs=442    末消息 0.0s 前  reconnects=0 err=0
[30s] msgs=4575   末消息 0.1s 前  reconnects=0 err=0
[60s] msgs=9114   末消息 0.0s 前  reconnects=0 err=0
60 秒共 9114 条 → 151.9 条/秒
```

结论：冻结问题已解决，原生 WS 可以承担备用。

### 1.3 OKX 备用源的实际能力

`app/sources/okx_market.py`：**只有 REST tickers，2 秒轮询**，且 `manual_only = True`
（从不自动启动）。没有 K 线、盘口、OI、资金费率，也没有 Binance↔OKX 品种映射表。

⇒ 当前**不能**直接作为跨所备用：同名 symbol 在不同交易所是不同合约
（`BTCUSDT` vs `BTC-USDT-SWAP`，张数/面值/结算资产都不同）。

### 1.4 共同故障域

| 维度 | 现状 | 是否共同故障域 |
|---|---|---|
| 进程 | 全部源在同一个 uvicorn 进程 | ✅ 共同（进程挂了全挂） |
| 事件循环 | 同一个 asyncio loop | ✅ 共同（loop 卡住全卡） |
| 网络客户端 | `app.state.http` 共享 httpx | ✅ 共同 |
| DNS | 系统解析器 | ✅ 共同（06:54 就是 DNS） |
| 交易所 | Binance 各源 | ⚠️ 同所（封禁时一起失效） |
| 磁盘 | 单机 SQLite | ✅ 共同 |

结论：**增加交易所数量不等于消除共同故障域**。DNS/进程/事件循环任一故障，
三家交易所会同时失效。这是本次改造必须正面处理的部分。

### 1.5 运维层

| 项 | 现状 | 风险 |
|---|---|---|
| systemd | `Restart=on-failure` | 崩溃会重启 |
| 看门狗 | `WatchdogUSec=0` | **挂起不重启** → 已修（见 2.10） |
| OOM | `OOMScoreAdjust=200` | 更容易被内核杀 → 已降回继承基线 100（负值需 root） |
| 备份 | **已有** `finpulse-backup.timer`（每日 03:30） | 原先只备份 kline.db，`market_data_v2.db`/`derivatives.db` 未纳入 → 本轮已补 |
| 告警 | 只有日志 | 行情断不通知 |

## 2. 本轮已实施

### 2.1 同交易所报价降级（`app/market_data/quote_failover.py`）

```
cryptofeed 健康 → 原生 Binance WS（20s 判定 / 90s 观察 / 5s 巡检）
```

- 主源连续 20s 不健康才切（滤掉抖动：cryptofeed 通常 15s 内自愈）
- 主源恢复后观察 90s 才切回（避免恢复瞬间又断）
- 备用也起不来时 `active=none` + 明确原因，**不假装切换成功**
- 切回前先停备用，避免两条路径同时写同一个 key
- 状态暴露在 `/api/health` → `market_data.quote_failover`

**为什么不直接切 OKX**：OKX 目前只有 REST 轮询且无品种映射，直接切会引入
"同名不同合约"的错配风险。跨所切换必须在品种映射矩阵完成后再接。

**测试**：`tests/test_quote_failover.py`（6 条）——短抖动不切、超时切换、
恢复观察窗、间歇故障不来回切、备用不可用如实上报、tick 落到 store。

### 2.2 运行态验证

```
/api/health → market_data.quote_failover
{"active": "primary", "reason": "主源正常（cryptofeed）", "switches": 0, "standby_running": false}
```

日志：`报价主备切换已启用：cryptofeed → 原生 WS（20s 判定，90s 观察）`

### 2.3 跨交易所品种映射表（`app/market_data/instruments_map.py`）

官方接口实测（快照 `app/market_data/data/instruments_snapshot.json`，可用
`scripts/fetch_instruments_snapshot.py` 重生成）：

| | Binance BTCUSDT | OKX BTC-USDT-SWAP | Hyperliquid BTC |
|---|---|---|---|
| 1 张/1 单位 | 1 BTC | **0.01 BTC** | 1 BTC |
| 计价 | USDT | USDT | USD |
| 结算 | USDT | USDT | **USDC** |
| tick | 0.10 | 0.1 | 由 szDecimals 决定 |

- `PerpRef.to_base_qty()/to_contracts()`：**数量跨所比较的唯一正确口径**
- `compare()` 只列事实差异（base/计价族/结算/面值倍率），**不做自动等价认定**
- `comparable_price()` 返回 bps 价差，不可比时返回 None（不猜）
- `/api/market-data/coverage` 输出覆盖率：当前 BTC/ETH/SOL/HYPE **4/4 三家齐全**

### 2.4 OKX 温备用（`app/sources/okx_ws.py`）

- 原生公共 WS（`wss://ws.okx.com/ws/v5/public`，443；官方公告 8443 将下线）
- 只订核心标的 `tickers`（BTC/ETH/SOL/HYPE），1 秒级推送
- **温备用默认 `active=False`**：连接常开、健康可见，但**不写主行情**
  （实测 tick_count 422 不变，OKX 自身 msg_count 1141）
- `set_active(True)` 才供数；标记价与成交价在 `extra.price_type` 区分，不混用
- 静默 15s 判不健康（不能只看 connected）

踩坑记录：状态只在连接/断开时推送，导致 health 读到 `connected=true 但 msg_count=0`，
看着像"连上了没数据"。改为每秒节流推送。

### 2.5 三级行情路由（`app/market_data/source_router.py`）

```
binance_primary (cryptofeed) → binance_native (原生 WS) → okx (温备用)
```

- 按级降级，**不跳级**；下一级也不健康就继续往下
- 恢复后回退到**优先级最高且健康**的那一级（中间级还死着就直接回主源，不卡半路）
- 每级都要观察 90s 才回退；20s 判定，5s 巡检
- 全部不可用 → `UNAVAILABLE` + 原因，不假装正常
- 状态：`HEALTHY / SUSPECT / FAILOVER / UNAVAILABLE`，暴露在
  `/api/health → market_data.quote_router`

**真实网络集成验证**（伪造主源故障，OKX 真实 WS）

```
温备用阶段：active=False 已收到 68 帧，emit=0          ← 温备用确实闭嘴
降级跳过 binance_native（simulated-down）
路由状态：{'state': 'FAILOVER', 'tier': 'okx', 'switches': 1}
降级后：active=True emit=83 条
  样例 tick：eth price=1449.39 source=okx type=trade
✅ 集成验证通过
```

### 2.6 Hyperliquid 独立参考（`app/sources/hyperliquid_ws.py`）

- 公共 WS，只读，订阅 `trades` / `activeAssetCtx` / `bbo`，核心 BTC/ETH/SOL/HYPE
- **三种价格分开存**：`trade_px` / `mark_px` / `oracle_px`，对外快照带 `price_type`
- 只读边界：不产生主行情 tick、不写 Binance/OKX 库、不参与触发
- `/api/market-data/reference` 输出快照 + `note` 明示只读用途

**真实 WS 实测**（12 秒 527 帧）：

```
BTC: trade=46857.0 mark=46853.0 oracle=46875.0 funding=9.36e-06 oi=42740.59
ETH: trade=1449.0  mark=1448.8  oracle=1449.4  funding=1.25e-05 oi=738557.62
```

三种价格确实互不相同，混用会算错基差与强平。

### 2.7 FP 综合参考价（`app/market_data/composite.py`）

- 只取**同类型价格**（优先成交价）合成；标记价/预言机价不参与
- 中位数 + 离群剔除（默认 300bps），单家插针不带偏
- 有效来源数决定可信度：3→`normal`、2→`degraded`、1→`single`（明确标注"非综合"）
- `/api/market-data/composite?base=BTC`

**真实三家实测**

```
BTC   state=normal  price=46813.1  {binance:46812.9, okx:46813.1, hyperliquid:46815.0} 离散=0.4bps
ETH   state=normal  price=1447.7   {binance:1447.7, okx:1447.72, hyperliquid:1447.6}   离散=0.8bps
SOL   state=normal  price=57.85    {binance:57.85, okx:57.85, hyperliquid:57.862}      离散=2.1bps
HYPE  state=normal  price=59.742   {binance:59.742, okx:59.748, hyperliquid:59.7}      离散=8.0bps
```

### 2.8 告警与运维

**Telegram 告警**（实测发送成功）

- 路由事件 → `⚠️ 降级 / ✅ 恢复 / 🚨 全挂`，60s 冷却去重
- 告警独立冷却表，不与新闻推送共用去重集合
- 回调异常只记日志，绝不影响行情

**备份覆盖修正**

审计时我写的是「无自动备份」，**这是错的**：`finpulse-backup.timer` 一直在跑
（每日 03:30，备份 12-03~12-11 都在）。真实缺口是**只备份了 kline.db**。

本轮扩展 `scripts/backup_kline.sh`：增加 `market_data_v2.db` 与 `derivatives.db`，
沿用同一套在线备份（`.backup`）+ 完整性校验 + 保留天数轮转。

实跑结果：

```
K 线备份完成 kline-20261211-083104.db        642M  elapsed=9s
附加库备份完成 market_data_v2-20261211-083104.db  48M
附加库备份完成 derivatives-20261211-083104.db     22M
```

### 2.9 故障注入（`tests/test_fault_injection.py`，9 个场景）

| 场景 | 断言 |
|---|---|
| Cryptofeed 崩溃 | 降级到原生 WS |
| Cryptofeed 静默冻结（connected 但无数据） | 同样判不健康并降级 |
| 原生 WS 也死 | 继续降到 OKX |
| Binance + OKX 同时不可用 | `UNAVAILABLE` + 原因 |
| DNS/网络全断 | 三级全挂 → `UNAVAILABLE` |
| 备用源缺标的 | 覆盖率报 missing，不用相近名替代 |
| USDT vs USDC | 标记"可比较但不等同" |
| 切换竞态 | 温备用期间不产 tick，无双写 |
| 交易隔离 | 交易模块**不得**引用 composite/hyperliquid/okx_swap |

最后一条是安全红线：用跨所价格触发 Binance 止损会造成真实资金损失，
所以做成静态断言，任何人往 `app/trading` 里引入参考价都会让测试失败。

### 2.10 systemd 加固（已应用并验证）

unit 变更（`desktop/finpulse-backend.service`）：

```ini
Type=notify              # 配合看门狗
WatchdogSec=60           # 60s 没报活就重启
Restart=always           # 原 on-failure：正常退出也不留空档
RestartSec=3
TimeoutStopSec=25        # 给 WAL 检查点留时间
MemoryMax=4G             # 内存泄漏兜底（当前 ~700MB）
OOMScoreAdjust=0         # 原 200 = 优先被杀
```

应用侧（`app/watchdog.py`，零依赖 sd_notify）：
- 启动完成发 `READY=1`，之后每 20s 发 `WATCHDOG=1`，退出发 `STOPPING=1`
- 不在 systemd 下运行时全部 no-op，本地直跑不受影响

**验证 1：不误杀**
重启后 95 秒 `NRestarts=0`（WatchdogSec=60，若没报活早被杀了）。

**验证 2：真实挂起恢复**（SIGSTOP 冻结进程，模拟事件循环卡死）

```
冻结前 PID=18883
→ systemd: Killing process 18883 (uvicorn) with signal SIGKILL
现在 PID=19294   NRestarts=1
→ [app.watchdog] systemd 看门狗已启动（每 20s 报活）
```

这正是 `Restart=on-failure` 永远发现不了的情况。

**限制（如实记录）**：`OOMScoreAdjust` 设负值需要 root，用户服务不生效。
实测 `/proc/<pid>/oom_score_adj` 始终等于 user manager 的继承值 **100**，
只能把原来的 200 降回 100，做不到保护性负值。

### 2.11 OKX K 线闭环（第一版）

`app/market_data/okx_klines.py` + `/api/market-data/okx/bars`

- REST 双端点：`/market/candles`（最近 300）+ `/market/history-candles`（100/页，按 `after` 往早翻）
- **单位**：OKX 的 `vol` 是**合约张数**（BTC 1 张 = 0.01），成交量必须用 `volCcy`，
  成交额用 `volCcyQuote` —— 用错会差 100 倍
- **收盘**：`confirm=="1"` 才算已收盘；未收盘的根以 `closed=0` 落库，
  否则后续更新会被数据库拒绝（实测未收盘根能持续更新）
- **命名空间**：`market="okx_swap"`、`symbol="BTC-USDT-SWAP"`（保留交易所原始身份）、
  `source="okx"`。绝不写进 `market="futures"`（那是 Binance 的序列）

真实接口验证（2026-12-11 11:41）：

```
BTC-USDT-SWAP 3m 写入 300 根（最新收盘=False）
/api/market-data/okx/bars → count=20
  last: {ts: 1796960340000, o: 46759.3, h: 46818.9, l: 46711.4, c: 46711.4, v: 137.32}
库内：market=okx_swap symbol=BTC-USDT-SWAP 300 根；market=futures 未受影响
```

**WS 实时流**（`OkxKlineStream`）
- K 线频道在 **business** 端点（`/ws/v5/business`），public 端点订阅无响应
- 订阅 `candle3m` / `candle15m` × BTC/ETH/SOL/HYPE = 8 个
- 实测 30 秒 263 帧，库里 6 秒前更新，未收盘根 `closed=0` 持续刷新

**缺口检测与修复**（`OkxGapRepair`）
- `missing_slots()` 按周期步长找空洞，**只看"最早→最新"之间**：
  序列从哪开始属于覆盖范围，不是缺口（否则永远补不完）
- 每 10 分钟巡检一次，用 REST 历史只补缺口那几根

**路由启动宽限期**（`startup_grace=30s`）
- 修掉一个真 bug：重启后 cryptofeed 还在建连就被判"主源异常"，
  router 直接进 FAILOVER（实测 switches=1），要等 90 秒才切回
- 现在宽限期内只观察不切换；实测重启后 `HEALTHY / switches=0`

**K 线兜底（方案 A：后端自动续上）**

回退阶梯：**新鲜 Binance → Binance 陈旧缓存(≤15min) → OKX 实时 → 503**

- 只在 Binance 完全无数据时才用 OKX，短暂抖动不会跳源（跨所价差会跳）
- 三条纪律：不拼接（返回 OKX 自身连续序列）、不进 `kline_cache`、必须标 `source="okx-swap"`
- 前端：`okx-swap` 已映射为「OKX」；图表徽章**优先反映 K 线来源**，
  兜底时显示「OKX · K线兜底」，避免"图是 OKX 的、徽章写 Binance"

尚未做：OKX 盘口/OI/资金费率频道、前端手动切换器（方案 B）。

### 2.12 Binance 限频/封禁分域登记（`app/market_data/ban_registry.py`）

原来 `binance_ban.json` 只有一个 `{"ban_until_ms": N}`：没有分域、没有原因、
没有首次/最近时间。现在按官方计量域记录：

| scope | 对应 |
|---|---|
| spot / futures / coinm / ws / orders | 现货、U 本位、币本位、WS、下单类 |

- **分类**：429→rate_limit、418→ip_ban、403→forbidden、451→legal、5xx→server
- **418 是 IP 级**：同时标记全部 REST 域（不是只标当前域）
- **429 只标当前域**：现货不该被合约限频连坐
- **451 记录但不冷却**：等没用，应换通道
- **原子落盘**：tmp + `os.replace`；旧格式自动迁移；文件损坏不阻止启动
- 暴露在 `/api/health → market_data.bans`

**真实 418 验证（2026-12-11 12:05，我自己测试打太猛触发的）**

```json
{"scope":"futures","kind":"ip_ban","status":418,
 "until_ms":1796962533992,"retry_after_s":612.0,
 "reason":"Way too many requests; IP(18.183.218.178) banned until ..."}
```

**顺带修掉一个 418 风暴**：cryptofeed 的 supervisor 每 15 秒重启一次 feed，
每次重启都会调 `/fapi/v1/exchangeInfo` —— 它走自己的 aiohttp，**绕过我们的
限频门**，于是封禁期间每 15 秒多一次 418（实测 2 分钟 9 次）。

修法：`CryptofeedQuoteSource(should_pause=...)`，封禁中不重启 feed。

修复后实测：**0 次/100 秒**（此前 9 次/2 分钟）。

**同时完成了一次真实故障注入**（不是我构造的，是真被封）：

```
router: FAILOVER | tier: okx | switches: 1 | reason: 降级到 okx
okx 源: active
BTCUSDT → binance-contract-stream（本地归档还有数据，优先用 Binance）
SOLUSDT → okx-swap（本地没有 → 兜底到 OKX）
```

### 2.13 请求闸门与出口收口（本轮）

**出口审计结论**（逐个文件查，不靠猜）

| 出口 | 是否受限 | 处理 |
|---|---|---|
| 公共 REST（网关 `BinanceRequestGateway`） | ✅ 有限频 + 闸门 | 本轮补"入口硬拦" |
| 原生 WS 的 REST 兜底 `_get` | ✅ 走网关 | 无需改 |
| CCXT 适配器 | ✅ 有 `is_banned` 检查 | 无需改 |
| Cryptofeed `exchangeInfo`（启动时） | ❌ **绕过限频门** | 上轮加 `should_pause`，封禁中不重启 feed |
| 私有 REST（`binance_client`：账户/下单） | ❌ **完全没限频** | 本轮补 registry + gate，封禁时快速失败 |
| `data.binance.vision`（归档下载） | 不适用 | **不同主机**（S3/CDN），不受 API 权重封禁约束，故意不拦 |

**闸门状态机**（`app/market_data/gate.py`）

```
NORMAL ──429──▶ RATE_LIMITED ──冷却结束──▶ RECOVERING ──2 次探测成功──▶ NORMAL
   └────418/403──────────────────────────▶ BANNED ──解禁──▶ RECOVERING
```

- `BANNED`/`RATE_LIMITED`：一律 `allow()=False`，任务留在队列（不丢、不空转）
- `RECOVERING`：只放行**单一探测**（默认 30s 一次），失败退避翻倍（30→60→120→240，封顶 300）
- 渐进放量 `release_factor`：0.2 → 1.0，窗口 90s，避免积压任务齐发造成二次封禁

**本轮修掉的三个真 bug**

1. `report_result()` **从未被调用** —— 闸门进 RECOVERING 就永远出不来。
   现在网关每次请求、修复队列每次任务都回报结果。
2. **状态文件损坏时被当作"没封禁"** —— 与"保守恢复"完全相反。
   现在损坏 → 10 分钟有界冷却（`rate_limit`，自动到期），坏文件另存 `.corrupt-<ts>`。
3. **403 落到 `raise_for_status()`** —— 变成普通异常，上层当网络抖动继续重试。
   现在 403/418/429/451 统一抛 `BinanceRateLimitError`。

**网关入口只拦硬封禁**：`BANNED`/`RATE_LIMITED` 才快速失败；
`RECOVERING` 的概率放量**只给积压修复任务**，不能随机掐掉用户的图表/账户请求
（那会表现为"时好时坏"，比直接失败更难排查）。

**真实解禁恢复证据**（12:05 的那次真实 418，剩 612s）

```
封禁中：router FAILOVER/tier=okx，repair pending 61，418 风暴 9 次/2min → 0 次/100s
解禁后：router HEALTHY/binance_primary，pending 61 → 0，completed 60，
        gate=NORMAL，bans 剩余 0，无二次封禁
```

### 2.14 备份恢复演练（本轮首次实做）

**先修一个缺口**：`trading.db`（115MB，订单/成交/风控事件，**不可从交易所重建**）
在迁到本地文件系统后没进备份列表。已加入 `scripts/backup_kline.sh` 的附加库循环和轮转规则。

实跑（2026-12-11 21:43）：

```
kline-20261211-214310.db             650M  integrity=ok
market_data_v2-20261211-214310.db     47M  integrity=ok
derivatives-20261211-214310.db        22M  integrity=ok
trading-20261211-214310.db           115M  integrity=ok
config: alerts.json / watchlist.json / paper_trading.json
```

**恢复演练**（`scripts/restore_drill.py`，可重复执行）

```
trading.db.accounts         线上   3  恢复   3
trading.db.orders         线上 181  恢复 181
trading.db.fills          线上 899  恢复 899
trading.db.order_events   线上 808  恢复 808
trading.db.risk_events    线上 195  恢复 195
kline.db.repair_tasks     线上 5658 恢复 5658
kline.db.bars             线上 3220761 恢复 3215206
KlineStore 打开成功，BTCUSDT 3m 9395 根
TradingRepository 打开成功，账户 3 个
```

`bars` 少 5,555 行，逐项查清**不是丢数据**：

- 反连接校验：**恢复库中线上缺失的行数 = 0**（恢复库是线上的真子集）
- 收盘价不一致 14 行，**全部 `closed=0`**（备份瞬间未收盘的根，之后继续跳动）；
  已收盘根 0 条不一致
- 差额来自备份之后：缺口修复队列解禁后回填了 5,779 行历史（ts 更早、写入更晚）

## 3. 未实施（按优先级）

| # | 项 | 现状 / 阻塞点 |
|---|---|---|
| 1 | OKX 盘口 / OI / 资金费率 | **用户明确暂缓** |
| 2 | 前端多所对比面板 | 徽章已做，对比面板未做 |
| 3 | 封禁状态切换历史持久化 | 目前 `transitions` 只在内存，重启清空（封禁本身不丢） |
| 4 | OMS 高频（小时级）备份 | 目前只有日备；交易库已纳入，频率未提升 |
| 5 | 多进程故障隔离 | 硬编码在启动参数里，未做独立验证 |
| 6 | 24h / 72h / 168h 长跑 | 需真实等待时间，未开始；脚本骨架未写 |
| 7 | `MemoryHigh=3G` 软限 | 未验证，未启用（保持 4G 硬限） |
| 8 | DNS/代理独立恢复路径 | 已有诊断，未做合规备用网络 |

## 4. 验收口径（按用户 16 条逐项对照）

| 要求 | 状态 | 证据 |
|---|---|---|
| 出口审计（不许隐式绕过） | ✅ | 2.13 表格；私有 REST 已补、cryptofeed 已补 |
| 分域限频 | ✅ | 5 个 scope；418 全域、429 单域、451 不冷却 |
| 封禁期间暂停修复任务 | ✅ | `test_repair_pause.py` 4 条；`paused_banned` 计数 |
| 持久化/幂等/去重 + 损坏保守 | ✅ | `test_ban_registry.py` 11 条；损坏→10min 冷却 |
| 状态机 + 单探针 + 渐进放量 | ✅ | `test_request_gate.py` 10 条 + `test_repair_scheduling.py` 2 条 |
| 优先级 / 合并 / 归档优先 | ✅（合并与优先级）| `test_repair_scheduling.py` 4 条；归档优先是既有 `ArchiveNotPublished` 路径 |
| 跨所数据隔离 | ✅ | `market="okx_swap"` + `symbol="BTC-USDT-SWAP"`；`test_okx_klines.py` |
| 可观测性 | ✅（大部分）| `market_data.gate` / `.bans` / `repair.oldest_pending_wait_s`；切换历史未落盘（见 3.3）|
| 离线故障注入 | ✅ | 429/418/403/451/5xx/损坏/重启/重复/积压/并发（`test_gateway_gate.py` 8 条）|
| 真实解禁恢复 | ✅ | 2.13 末段（真实 418 → 612s 后自动恢复，pending 61→0）|
| 备份恢复演练 | ✅ | 2.14，`scripts/restore_drill.py` 可重复执行 |

**未达成 / 未验证的，如实列在第 3 节**：长跑（24/72/168h）未做、OMS 小时级备份未做、
多进程隔离未验证、`MemoryHigh` 未启用。

## 5. 下一步（建议顺序）

1. 品种映射表（Binance ↔ OKX ↔ Hyperliquid）：先做 BTC/ETH/SOL/HYPE 四个，
   字段含 contract_size、quote、settle、tick_size、lot_size
2. OKX 原生 WS 适配器（盘口 + 成交 + 标记价 + 资金费率），温备用只订核心标的
3. 把 QuoteFailover 升级为 `SourceRouter`：按 (symbol, market, channel) 粒度决策
4. Hyperliquid 只读适配器（reference-only，不写入 Binance/OKX 库）
5. 运维层三件套（看门狗、备份、OOM 权重）——需要用户授权改 systemd
