# 交易系统审计（TRADING_AUDIT）

> 只记录**有证据**的结论：代码位置 + 实测/测试输出。没有证据的猜测一律标成「待验证」。
> 范围：`app/trading/**`、交易相关前端（`web/src/components/trading/**`）、交易库与凭据。
> 真实资金下单：**全程未发生**；所有交易验证走 paper / demo / 单元测试。

最后更新：2026-12-09 第四轮（线上幽灵单锁死账户 P0）

## 已确认并修复

| ID | 级别 | 模块 | 问题 | 证据 | 修复 | 回归 |
|---|---|---|---|---|---|---|
| TR-01 | P0 | 下单面板 | 「买一价」两侧共用买一：开空(sell@bid) 实际是**吃单立即成交**，开多(buy@bid) 变成**挂单等待**，同一按钮两种行为且标签不符 | 旧 `OrderTicket.tsx`：`bestBid` 同时用于买/卖 | 拆成 `对手价`（买→卖一/卖→买一）与 `排队价`（同向挂单），默认对手价 | `test-trading-ui.cjs` 锁方向映射 |
| TR-02 | P1 | 下单面板 | 新鲜度用 `交易所 ts − 本机 Date.now()`：本机时钟偏快会永远判过期（按钮长灰），偏慢则放过过期价 | 旧 `validation` 中 `age = Date.now() - liveBook.ts` | 记录本机 `recvAt`，`bookAgeMs()` 判新鲜、`bookSkewMs()` 只做时钟偏移提示 | 同上；`useLiveBook` 导出两个函数 |
| TR-03 | P1 | 行情链路 | 票面价格用 `books5`（100ms 快照），被交易所快照节拍量化 | 实测 SWAP books5 间隔 100ms | 改 `bbo-tbt`（实测 SWAP 10ms / SPOT 20ms），`books5` 仅作回退 | `test-trading-ui.cjs` 断言订阅通道 |
| TR-04 | P1 | 行情链路 | 盘口阶梯与点档位填价来自 REST（2s 轮询，实测单次往返 0.65–1.97s），真实是 2.6–4s 前快照且无提示 | `curl /market/.../depth` ×5；快照 ts 已 625ms 旧 | 阶梯标注「快照」，点旧档位弹「N 秒前快照」提醒 | 门禁断言文案 |
| TR-05 | P1 | 下单面板 | 「标记价」用买卖中点冒充，不是交易所 `markPx`；用它挂限价单会挂在盘口外 | 旧 `markPrice=(bid+ask)/2` | 订阅 OKX `mark-price`，取 `markPx`；拿不到才退回中点并标注「估算」 | 门禁断言 `markPx` |
| TR-06 | P1 | 下单 | 无 IOC：价格跑掉后 GTC 留幽灵挂单，用户以为已平仓 | 只有 GTC 路径 | 增加 GTC/IOC；IOC 报文层验证 `ordType=ioc` + `px` | `tests/trading/test_ccxt_order_identity.py::test_okx_limit_ioc_sends_ioc_ordtype_with_price` |
| TR-07 | P1 | 持久化 | 交易库 WAL + `synchronous=NORMAL`：掉电可能丢失刚提交的订单记录（交易所已成交、本地无记录） | `repository.py::_configure` | 默认 `synchronous=FULL`，可用 `TRADING_DB_SYNCHRONOUS` 显式放开 | `test_storage_identity.py` 三条 |
| TR-08 | P1 | 存储身份 | 便携数据盘（`FINPULSE_PORTABLE_DIR`）未挂载时数据目录**静默回退**，交易库换了一本账（订单历史、client_order_id 去重记录、对账基线全部不同），且无任何提示 | 实测：盘缺失时 `data_dir()` 从 `/run/media/lilei/DATATB/FinPulse` 变为 `~/.config/finpulse`，旧代码视为「没配置便携目录」继续跑 | 新增 `storage` 身份（db_path/portable_expected/degraded/reason），`/status` 暴露；降级时**禁止开仓、允许平仓**，前端横幅点名原因 | `test_storage_identity.py` + `test-trading-ui.cjs` |
| TR-09 | P1 | 私有 WS | `streams.connected` 是「曾经收到过消息」，不是「现在数据在动」；流静默 + REST 对账停摆时账户仍 READY 可下单 | `_refresh_account_health` 只看 `connected` | 新增 `_stream_silent()`：静默 >5min **且** 对账 >2min 未成功 → `DEGRADED / PRIVATE_WS_SILENT`；`/status.streams` 暴露 `last_message_age_s`、`silent` | `test_account_recovery.py::test_silent_private_stream_degrades_only_when_reconcile_also_stale` |
| TR-10 | P2 | 交易 API | 账户初始化/同步期间 `/account`、`/positions` 返回 **502 网关错误**；未捕获的 `TradingServiceError` 直接冒成框架 500（响应体不可读） | 重启时日志连续 `GET /api/trading/v1/account/okx-demo 502`；`orders` 路由无 try/except | `_trading_error()` 把 `not ready` 映射成 **409 + quality=not_ready + retryable**，其余保持 502；新增全局 `TradingServiceError` 异常处理器；前端把 409 视为「初始化中」，不再渲染「数据异常」 | `tests/test_trading_api_errors.py`；活体验证 `GET /account/no-such-account → 409` |

| TR-11 | **P0** | 订单状态机/对账 | **一笔从未到达交易所的订单会永久锁死整个账户**：ccxt 通用 `ExchangeError`（OKX 业务码 51008 类）被判成 UNKNOWN → 对账按 client id 查无此单 → `unresolved` → `quality=partial` → `record_reconciliation(False)` → `can_submit=False` → 之后每笔开仓在 `set_leverage` 被自己拦住（界面只显示 `set leverage failed: SubmitRejected`） | 线上 12:29 一笔 DOGE 单 UNKNOWN；12:30:14/37/54 三笔 BTC 开仓全部 REJECTED，reason 一模一样；`/consistency` 显示 `exchange_open=0`（交易所根本没有这些单） | ① `is_definitive_rejection()` 区分「明确拒绝」与「状态未知」，业务错误码一律 REJECTED；② 对账对「按 client id 查无此单且已过 60s 宽限」的 UNKNOWN 收敛为 EXPIRED（`expired_phantom`）；③ 无 client-id 通道（paper）长期 UNKNOWN 同样收敛；④ 对账不完整时记录卡住的订单号 | `tests/trading/test_phantom_unknown.py`（7 条）；活体验证：`ord-eaf75b… → EXPIRED「交易所查无此单（client id，1137s）：code 51603」`，两账户对账恢复 `quality=ok` |
| TR-12 | P1 | 可观测性 | 提交失败只写 `type(exc).__name__`，OKX 的 `51008 Order failed. Insufficient USDT margin` 在界面上只剩 `SubmitRejected`；`set_leverage` 被闸门拦住时也不说原因 | 订单表 reason 全为类名；用户无法判断是余额、参数还是权限 | `describe_error()` 输出「类型 + 错误码 + 原文摘要」并脱敏密钥片段；`set_leverage` 被拦时明确说明「对账未确认…」 | 同上单测 + `test_locked_reconciliation_says_why` |
| TR-13 | P1 | 撤单 | 对没有 `exchange_order_id` 的 UNKNOWN 单点撤单，`cancel()` 直接 `return`，界面因此**永远停在「状态未知」**；撤单时交易所回「订单不存在」也被一律判 UNKNOWN | 用户实测点击撤单/确认无任何变化 | 撤单前先按 client id 对账：找到就补回真实状态再撤，明确查无此单则 EXPIRED；撤单遇「不存在」走 `_settle_gone_order()` 查真实状态 | `test_cancel_phantom_resolves_instead_of_staying_unknown` |

## 已核查、未发现缺陷（有测试背书）

| 项目 | 现有证据 |
|---|---|
| 订单状态机非法迁移被拒 | `test_state_machine_rejects_illegal_edges` |
| 重复提交同一 `client_order_id` 不会二次发单 | `test_oms_idempotent_submit_does_not_send_twice` |
| 提交超时进入 UNKNOWN 且**不重试** | `test_oms_timeout_is_unknown_and_not_retried` |
| 重启后 UNKNOWN 凭 client id 找回交易所订单 | `test_unknown_after_restart_recovers_by_client_id` |
| 部分成交只增不减、重复事件幂等 | `test_partial_fills_persist_and_never_decrease` |
| 撤单与成交竞态（撤单失败/已成交） | `test_cancel_requires_exchange_confirmation` 参数化 |
| 外部网页下单被对账导入 | `test_reconcile_updates_local_and_imports_external`、`test_external_fill_creates_local_order` |
| 密钥环未解锁 → 后台恢复 → READY | `test_keyring_locked_then_ready_recovers`、`test_startup_loop_retries_locked_keyring_then_ready` |
| 只读账户永不获得交易权限 | `test_readonly_account_never_gets_trading_permission` |
| 账户删除/禁用后不被自动重新注册 | `test_delete_is_persistent_and_not_reseeded`、`test_disable_stops_recovery_and_prevents_init` |

## 已知缺口（未修复，需要产品决策）

1. **双向持仓（hedge mode）无法从 UI 下单**：`_parse_intent` 支持 `position_side`，但 `OrderPayload` 不带该字段，UI 永远发 `both`；在 long/short 模式账户上会被交易所拒绝。需要 UI 增加持仓方向选择，属功能补齐而非缺陷修复。
2. **重复下单护栏只有 2 秒窗口**：`_check_duplicate` 比对 2 秒内完全相同的订单参数；用户隔 3 秒再点一次会真的下两笔。UI 侧有 `inFlight` + 二次确认，接口侧无更强约束（强约束会误伤正常的连续加仓）。
3. **私有订单推送通道可能长时间为空**：OKX 无挂单时不下发订单事件，`orders_connected=false` 属正常；就绪判定已改为依赖仓位快照，文档与状态字段已标明。
4. **`mark-price` 只有约 200ms 更新**：标记价通道本身低频，这是交易所特性，已在 UI 注明「标记价通常不会立即成交」。

## 复现方式

```bash
# 交易域全部测试（含 IOC 报文、存储身份、私有流静默）
.venv/bin/python -m pytest tests/trading -q

# 前端结构门禁（含价格语义、逐笔通道、存储横幅）
cd web && node --test scripts/test-trading-ui.cjs
```


---

## 2026-12-12 第五轮：币安 Demo 接入后的审计

> 本轮首次在 **Binance Demo Mode**（`demo-fapi.binance.com`）真实下单，
> 期间发现并修复 4 个 P0。实盘仍由代码硬锁禁止（`allow_live` 构造即抛错）。

| ID | 级别 | 模块 | 问题 | 证据 | 修复 | 回归 |
|---|---|---|---|---|---|---|
| TR-14 | **P0** | 下单/幂等 | **并发双击会下两笔单**：两个几乎同时到达的相同请求全部成交，等于双击开双倍仓 | 并发两请求实测 `FILLED` + `FILLED`，余额多出 0.002 持仓 | `_claim_intent()` 在**风控之前**用 `asyncio.Lock` + TTL 原子占位；DB UNIQUE 作第二道 | `trading_demo_acceptance.py` T002：并发 → `REJECTED`(9ms) + `FILLED` |
| TR-15 | **P0** | 下单/幂等 | 重复检测只查"在途"状态，**已成交订单不在视野内**：市价单几百毫秒 FILLED，"提交后 1 秒再点"不会被拦 | 顺序提交相隔 1s 的两笔全部成交 | 查全部状态（仅排除 REJECTED）；占位窗口改为**完成后重新计时**，覆盖"点了没反应再点" | 同上 T002 + 手工顺序复测 |
| TR-16 | **P0** | 交易规则 | **tickSize/stepSize/MIN_NOTIONAL/MARKET_LOT_SIZE 一条都没校验**：精度错、名义不足、超市价单上限全靠交易所拒单，用户只看到 `-1013`/`-4164`/`-4003` | 0.001 BTC（47.8 USDT）被币安 `-4164` 拒；代码中无任何 tickSize 引用 | 新增 `app/trading/rules.py`（源自 exchangeInfo，经 ccxt 归一化），下单前校验并给**修正建议** | `tests/test_trading_rules.py` 9 条；实测 0.001 → "至少需 0.0011 张" |
| TR-17 | **P0** | 持久化 | 规则拒单落库时 `client_order_id` 为空 → `UNIQUE constraint failed` 裸抛给用户 | API 返回 `{"quality":"error","error":"UNIQUE constraint failed..."}` | 落库前 `intent.ensure_client_id()` | T005/T006 通过（拒单可审计落库，不再 500） |
| TR-18 | P1 | 性能 | 下单确认 3.5–8s（冷启动 8s）：风控前置 5.7s + 发送确认 2.3s | 分段日志 `下单耗时 7.99s（风控前置 5.71s，发送/确认 2.28s）` | 账户快照 1.5s 短缓存；挂单查询带 symbol（不带会走异常路径）→ 热态 3.55s | 日志复测 |
| TR-19 | P1 | 私有 WS | **无 `ORDER_TRADE_UPDATE` 私有流**，成交回报靠 `poll_fills()` 轮询 + REST 对账兜底 | 全仓无 listenKey / ORDER_TRADE_UPDATE 引用 | 未实现（**实盘阻断**） | — |
| TR-20 | P1 | 平仓 | 平仓按 symbol 精确匹配，传交易所代码 `BTCUSDT` 报 `no open position`（持仓实为 `BTC/USDT:USDT`），用户会误以为仓位消失 | 实测 `{"error":"no open position: BTCUSDT"}` | 先别名解析再匹配；失败时错误里列出当前持仓 | T007 传 `BTCUSDT` 平仓成功 |

### 本轮经实测确认「已具备」的安全属性

| 属性 | 证据 |
|---|---|
| 实盘硬锁 | `CcxtAdapter.__init__` 中 `allow_live=True` 直接 `raise AdapterError("production trading is disabled")` |
| 环境绑定 | `binance-demo` 只接受 `mode=demo`；凭据前缀 `BINANCE_DEMO_*` 与实盘 `BINANCE_*` 分离 |
| 订单唯一 | `UNIQUE(account_id, client_order_id)` |
| 未知态不重试 | `SubmitUnknown` → UNKNOWN，等对账，不盲目重发 |
| 空仓再平仓不反向开仓 | T010：`rejected: no open position` |

### 补充（同日）：私有 WS 打通

| ID | 级别 | 模块 | 问题 | 证据 | 修复 |
|---|---|---|---|---|---|
| TR-21 | **P0** | 私有 WS | 私有流**连的是老 testnet** 而非 Demo Mode，demo 密钥认证失败 → 无限重连、订单状态只能靠轮询 | 日志 `[binance-demo] private stream 重连: unhandled errors in a TaskGroup`；ccxt.pro 显示 `ws.future = wss://fstream.binancefuture.com/ws` | `streams.py::make_pro_client` 显式覆盖 `ws["future"]="wss://demo-fstream.binance.com/ws"`。实测：`orders_connected=true`、一笔单收到 2 个事件（NEW+FILLED）、`reconnects=0` |
| TR-22 | P1 | 性能 | 下单前置里的 `fetch_ticker` 走 24hr 全量行情（权重 40），单次 3s | 风控分段日志 `ticker 3.04s` | 改用 `/fapi/v1/ticker/price`（权重 1）→ 2.0s；仍偏高，见 TR-18 |

**结论修正**：私有 WS 已不再是"未实现"，但延迟（TR-18）仍未达标，
且 `orders_connected` 在冷启动初期为 false（订阅完成前），UI 需区分"连接中"与"不可用"。
