# 前端功能审计（2026-12-09）

> 逐条对照任务书，只写实际查到的结果。**已实现**=能在源码与运行界面找到；
> **部分**=有壳但缺关键能力；**缺失**=没有。涉及后端的「缺失」在末尾单列。

## 一、已实现（保留，不动）

| 能力 | 位置 | 说明 |
|---|---|---|
| 十字光标 / OHLC 读数 | `Chart.tsx` | `crosshair: mode 0` + 顶部 OHLC 行（含涨跌、量、额） |
| 缩放 / 拖动 / 时间轴 | `Chart.tsx` | 原生手势；`subscribeVisibleLogicalRangeChange` 驱动 |
| 对数坐标 | `Chart.tsx:1690` | `PriceScaleMode.Logarithmic` 切换 |
| 自动价格轴缩放 | `Chart.tsx` | `rightPriceScale.autoScale` |
| 全部历史 / 自适应当前窗口 | `Chart.tsx` `toggleShowAll` | |
| 实时最新价线 + 已收盘价线 | `Chart.tsx` `livePriceLineRef` | tick 驱动，不随 K 线滞后 |
| 技术指标（叠加 + 副图） | `indicators/*` | 注册表 + 面板管理，参数与显隐可配置，`IndicatorPicker` |
| 指标读数与图例 | `Chart.tsx` `legendItems` | |
| 盘前/盘后/夜盘分隔与标签 | `sessionBoundaries.ts` | 美股时段正确处理 |
| 图表健康徽标 | `KlineHealthBadge` | 缺口/来源/质量 |
| 交易叠加：持仓均价、强平、委托、止盈、止损 | `Chart.tsx` `omsLinesRef` | |
| 拖动委托线改单 | `Chart.tsx` `dragOrderRef` | 本地预览 → 松手 PATCH `/modify` |
| 点击盘口/图表填价 | `OrderBook` → `pick` | 不成交、只填价 |
| 多图（2×2 / 单图）+ 四图周期联动 | `App.tsx` `chart-grid`、`linkedPeriod` | |
| 表格列显隐 / 排序 | `PositionsTable`、`prefs.ts` | |
| 虚拟滚动 | `LiveNews`、列表 | `@tanstack/react-virtual` |
| 命令面板 | `CommandPalette` | Ctrl/⌘+K |
| 提醒 | `AlertModal` + `AlertManager` | 价格类提醒、声音、桌面通知 |
| 收藏 / 全部 / TradFi / 分组 / 批量 / 备注 / 颜色 | `App.tsx` + `groups.ts` | |
| 系统健康面板 | `HealthDashboard`、`/api/health` | 含 DQ/修复队列/交易账户/problems |
| 交易工作区（下单/持仓/委托/盘口/风控） | `components/trading/*` | 上一轮已完成布局 v3 |

## 二、本轮新增

### 「对账未确认」误杀连续下单（本轮，用户报错）

用户连续下空单，第二笔报 `set leverage failed: 对账未确认…已禁止改杠杆/下单`。

- 日志坐实：`[okx-demo] 对账不完整，暂停下单：ord-af69a4ed02`。
  那笔单 21:05:47 提交、21:05:55 对账时**还在 60s 宽限期内**（按 client id 查不到），
  于是整轮对账被判 `partial` → `record_reconciliation(False)` → 闸门关闭，
  第二笔（21:06:06）直接被拒；再过几秒那笔单自己 EXPIRED 了。
- 修法：区分「刚提交还没被交易所索引」与「确实卡住」——
  unresolved 记录 `age_ms`，只有 `age >= 60s` 或本地应用出错才算阻断；
  宽限期内的部分未决不再关闭闸门（`report["pending"]` 单独计数，日志降为 info）。
- 报错文案补上「最近一次成功对账在 Xs 前（阈值 120s）」，并说明通常几秒自动恢复。
- 测试：`test_young_unknown_order_does_not_close_order_gate`（3 秒龄的 UNKNOWN 单
  必须 `record_reconciliation(True)`）。
- 实测：连续下两笔市价空单，均 `FILLED`，第二笔不再被拒。

### 一键止盈/止损平仓按钮（上一轮，用户要求 + 一次纠偏）

下单面板「止盈止损」区底部两个按钮：**止盈平仓 / 止损平仓**。

> 第一版做成了"挂条件单等触发"，用户指出「这两个按钮就是纯粹的止盈止损平仓」。
> 已改为**立即市价全平**：点一下就把当前持仓按市价全部平掉。

- `reduce_only` 市价单，数量 = 全部持仓，不弹确认框（用户要求）
- 止盈/止损只是标签与通知口径；按钮 title 与下方提示显示当前浮盈浮亏
- 无持仓时禁用；结果走通知栈（成功含成交均价与本次盈亏，失败带交易所原话）
- 与上方"随单止盈止损"用虚线和标题分开：那里是挂条件单，这里是平已持仓
- 实测：paper 空 1 张（-66.80 U）→ 点「止盈平仓」→ 仓位立即归零，
  通知「平多 4 张 成交成功 · 成交均价 49648.9」+「止盈平仓 成功 · 4 张 市价全平 · 本次盈亏 +18.60 U」

### K 线画了"没有订单的委托线"（上一轮，用户反馈）

用户重启 FP 后没有订单，K 线上却还有多条「委托买」和「止损」。

查到三个原因，全部修掉：

1. **图上的线不区分账户**：`/api/trading/v1/chart` 返回所有账户的挂单，
   而「当前委托」只显示选中账户。纸交易账户里 5 条限价买单（测试遗留）就被画到了
   okx-demo 的图上。→ 接口新增可选 `account_id`，前端把当前交易账户传下去
   （`tradingAccount.ts` 小 store，工作台写入、App 读给 Chart）。
2. **请求失败时旧线不清**：`if (!response.ok) return;` 让上一轮的线留在图上
   （后端重启/500 期间就会看到幽灵线）。→ 改为先清空再取数，失败时保持空。
3. 接口按账户过滤时踩到类型坑：`list_orders` 返回 `OrderState` 对象而非 dict，
   我用 `row.get("symbol")` 直接 500。→ 分开 `keep_dict` / `keep_order` 两个判定。

实测：paper 有 1 条挂单时，`account_id=okx-demo` 返回 0 条、`paper` 返回 1 条；
图上只剩「提醒」线（用户自己的价格提醒），委托买线消失。
截图 `docs/shots/chart-account-filter.png`。

### 持仓/委托表列宽自适应（上一轮，用户要求）

用户：各列固定宽度太宽，希望按内容自适应。

- 去掉写死的 `min-width`（品种 112 / 止盈止损 148 / 操作 126），改为
  `th,td { width: 1px }` 让每列收缩到「表头或数字里较长者」
- 剩余宽度统一给**占位列** `.c-filler`（`width:100%`）。为什么不用「某一列吃剩余」：
  那样会在宽屏上把 品种 撑到 486px，比原来更难看
- 表头缩写 + `title` 保留全称：开仓均价→开仓价、未实现盈亏→盈亏、名义价值→名义、
  数量(张)→数量；列设置浮层仍显示全称
- 实测（持仓 12 列）：品种 112 / 方向 30 / 杠杆 30 / 数量 34 / 开仓价 66 / 标记价 66 /
  保证金 60 / 名义 66 / 盈亏 52 / ROI 48 / 强平价 51 / 距强平 40 / 止盈止损 174 /
  操作 97，总宽 971 = 面板宽，无横向滚动；委托表同款
- 截图 `docs/shots/table-autofit.png`

### 改止损后 OKX 上出现两条（上一轮，用户再次反馈）

用户：-10% 改成 -0.5% 后，OKX 网页端仍有两条（计划委托 + 止损），
且 K 线要显示后设置的止损线。

查到的真正原因（比上一轮的"失败残留"更关键）：
1. `attach_protection` 只按 `linked_local_id` 去重，而**手动**设的保护单没有这个字段，
   于是下一轮监控循环又把订单原本的 -10% 挂回来了 —— 每 1 秒一轮，必然出现两条。
2. 前端"先撤旧再建新"，撤单失败被 `catch {}` 吞掉，然后照建新单，也会留下两条。

修法：
- `attach_protection` 去重范围改为「同账户 + 同标的 + reduce_only」（不再看 linked_local_id）
- 新增 `replace_existing`：手动改止损走替换式创建，后端在同一流程里先撤同类
  （`side + trigger_direction` 唯一区分止损/止盈），**撤不掉就直接报错**，不建新单
- 图表：同一「止损/止盈」只画最新一条（按 `created_at` 排序去重），
  并在快照里补 `created_at`
- 实测：-10% 自动挂出 43,676.6 → 改成 -0.5% 后 12 秒内（多轮循环）始终只有
  48,328.4 一条；K 线止损线也随之移到 48,328.40，截图 `docs/shots/sl-replaced-on-chart.png`
- 测试：`test_protection_replace.py` 2 条（只撤同类、改过后不再回挂）

### 预计保证金比可用少一截（上一轮，用户反馈：还是 2878）

不是没刷新，是**下单缓冲**：100% 仓位按「可用 × 缓冲」算，避免吃满被
InsufficientFunds 拒单。

- 原来固定 5%（`SIZE_BUFFER`），30 倍杠杆时手续费只占 1.5%，缓冲偏保守，
  低杠杆又白白少开 → 改成 `sizeBufferFor(leverage)`：`1 − (2×fee×杠杆 + 1%)`，
  夹在 95%–98.5%
- 界面写清来源：数量提示行「最大仓位按可用 96% 算，预留 4% 给手续费/滑点」，
  「预计保证金」与「最大」按钮都有 title 说明
- 实测 30 倍：预计保证金 2,913.70 / 可用 3,038.81（差额 = 手续费 43.7 + 滑点余量）
- 测试：`sizeBufferFor` 4 条 + 缓冲内张数校验

### 权益口径对不上（上一轮，用户反馈：FP 2864 / OKX 3038）

- 原因：旧实现用 ccxt `balance['total']['USDT']`，那是 **USDT 现金口径**；
  OKX 的「权益」是 `details[USDT].eq`，含未实现盈亏。两者差额正好等于持仓浮亏
  （本例 174 U）。
- 修法：`okx_account_metrics()` 解析 `/account/balance` 原始返回，
  权益取 `USDT.eq`，可用取 `USDT.availBal`（缺失才退回 availEq），
  并保留 `totalEq`（全币种折算，本例 61,280）作为另一个口径单独展示。
- 界面：可用/权益加 title 说明「USDT 权益（含未实现盈亏）/ 全币种折算 / 快照时间 / 来源」，
  数字不一致时用户能自己对齐，而不是以为算错。
- 实测：FP 3,038.81 = OKX 3,038。截图 `docs/shots/equity-source.png`。
- 测试：`tests/trading/test_equity_source.py` 3 条。

### 「改完止损出现两条」的清理（上一轮，用户反馈）

现象：持仓页改止损后看到两条 —— 一条「止盈止损」、一条「计划委托」。

原因：改之前那两个 51205 请求把记录写成了 `UNKNOWN` 并永久停留；条件委托列表
把它们当"在挂"展示，而持仓表只显示 ARMED 的那条，于是看起来是两条。

- 交易所**明确拒绝**（带 sCode / InvalidOrder）→ 直接落 `FAILED`；
  只有超时/网络这类"结果未知"才留 `UNKNOWN`（`_is_definitive_rejection()`）
- 对账补漏：`UNKNOWN` 且没有 algo_id、交易所也查不到，超过 2 分钟判 `FAILED`，
  不再无限期挂着
- 条件委托列表只列 `ARMED / TRIGGERING`；有失败记录时在空态里说明"另有 N 条失败记录"
- 持仓表「未生效」提示只在**该方向确实没有有效保护**时出现（已有 ARMED 止损就不再提示
  上次失败），文案降级为 `⚠ N 条未生效`，详情进 tooltip
- 实测：paper 开仓带 -10% → ARMED；改成 -0.5% → 旧单撤销，只剩一条 ARMED

### OKX 51205：算法单 reduceOnly 兼容（上一轮，用户报错）

用户设 -3% 止损时交易所回 `51205 Reduce Only is not available.`。

- 原因：OKX 的算法单（trigger / move_order_stop）并不总接受 `reduceOnly`；
  双向持仓模式下必须改用 `posSide` 表达"平哪个方向"。
- 修法：新增 `CcxtAdapter.position_mode()`（读 `account/config` 的 posMode，缓存）+
  `build_algo_params()`（纯函数，按模式决定 posSide / reduceOnly）；
  提交失败且错误含 51205 时，去掉 reduceOnly **重试一次**（只对这一个错误码重试，
  其它错误绝不重试，避免重复下单）。
- 配套安全网：`cancel_orphan_protection()` —— 去掉 reduceOnly 后，若仓位已平而条件单
  还在，触发会反手开新仓；所以每轮检查中，若该标的已无持仓（60 秒宽限），撤掉保护单。
- 实测（okx-demo，虚拟资金）：94 张持仓设 -3% 止损 → 51205 回退 → `ARMED`，
  交易所 algoId `4171219598219563008`；随后撤销测试单，持仓与仓位未受影响。
- 测试：`tests/trading/test_algo_reduce_only.py` 5 条（单向/双向参数、51205 重试、
  其它错误不重试、孤儿清理）。

### 止盈止损闭环 + 图表交易线 + 右侧留白（上一轮，用户要求）

用户反馈三件事，查下来是四个独立缺陷：

1. **下单时设的止损永远不会挂到交易所**：`stop_loss/take_profit` 只写进订单行，
   从来没有人把它变成条件单（ticket 上那句"由后端在成交后挂出"是假的）。
   → 新增 `TradingService.attach_protection()`：成交后按订单的 SL/TP 创建 reduce-only
   条件单，能力允许时 `native=True`（交易所托管），并按「触发价在入场价哪一侧」
   去重（每笔订单只尝试一次，失败记审计不无限重试）。
2. **设置失败却提示成功**：交易所拒绝时后端把状态存成 UNKNOWN 就正常返回，
   前端拿不到 error → 显示「已设置」。→ 后端改为抛 `TradingServiceError`
   （"交易所拒绝该条件单：..."），前端再把「非 ARMED」一律当失败，
   走通知栈（成功/失败都留痕）。
3. **持仓表 TP/SL 标签是反的**：`protectionFor` 用 `isLongSide(p.qty)` 判断多空，
   而 `p.qty` 是 `"1"` 这种数字字符串，`isLongSide` 恒为 false → 多头被当空头，
   止损标成 TP、止盈标成 SL（会让人把止损价看成止盈价）。→ 改按数量正负判断；
   同一处错误在 `createProtection` 里也有，一并修掉。
4. **持仓表不显示保护 / 显示陈旧失败**：非 ARMED 的保护单原本完全不显示；
   现在显示「设置失败 ×N」（只统计最近 24h，hover 给出交易所原话）。
   另外「修改止损」原来是再挂一条（同一仓位两条止损，先触发哪条看运气），
   现在先撤旧单再挂新的。

图表与留白：
- K 线上条件单线原来一律标「原生/本地条件触发」，现在按方向标 **止损 / 止盈**
  （止损红色、止盈蓝色），并且只画 ARMED 的——失败的单不画，避免"图上有线实际没保护"。
- `RIGHT_OFFSET_BARS` 6 → 12：最新一根 K 线右侧留出约 96px，不再贴着
  「现价/持仓/止损」等右侧价签。
- 强平价：交易所未返回时不画线，表格里给出原因（全仓权益远大于仓位时没有爆仓价），
  不编造一个数字。

实测（paper）：市价开多 1 张并带 SL/TP → 成交后自动挂出两条 ARMED 条件单
（SL 47,716.3 / TP 50,637.7），持仓表显示 `TP 50,637.70` `SL 47,716.30`，
K 线出现「止损(本地)」虚线。截图 `docs/shots/position-tpsl-chart.png`。

### 模拟盘亏损上限：只提示、不拦开仓（上一轮，用户要求）

- 后端 `RiskEngine` 增加 `SIMULATED_MODES`（demo/paper/sim/testnet）：亏损触顶时
  返回 `allowed=True, rule="daily_loss_warn"` + `warnings`，不再 `daily_loss` 拒绝；
  实盘（live）行为不变，仍然拦截。
- **顺带修掉一个更危险的行为**：原实现把「减仓/平仓」也一起拦了——账户亏到上限时
  连平仓都不允许，风险被锁死。现在 `reduce_only` 一律放行。
- 前端：警告随提交按钮钉在底部（`.tw-submit-dock`），滚到按钮时必定看到；
  提示文案写明「当日亏损 X 已达上限 Y（模拟盘仅提示，不限制开仓）」。
- 实测：okx-demo 账户当前 亏损 919.98 / 上限 739.52，预览返回 allowed=true + 警告，
  开多按钮仍可点。截图 `docs/shots/demo-loss-warning.png`。
- 测试：`test_risk_daily_loss_blocks_new_orders_in_live`、
  `test_risk_daily_loss_only_warns_in_simulated_accounts`、
  `test_risk_daily_loss_never_blocks_closing`。

### 提醒中心补全（§10，本轮）

- **有效期**：新建时可设 永不 / 1h / 24h / 3d / 7d；后端校验必须未来、上限 1 年，
  到期由 `AlertEngine._tick` 自动停用并写 `expiredAt`，列表显示「已过期」而不是继续假监控。
- **分组**：列表可在「按时间 / 按标的」之间切换，按标的分组带「N 条」计数，
  不改变用户原有的创建顺序（默认仍按时间）。
- **已读/未读**：触发历史带未读点与「N 未读」计数，「全部已读」一键清；
  已读状态只存本地 `finpulse_alert_read_v1`（历史本身在后端）。
- 实测：接口拒绝过去的时间戳（400）、接受未来有效期并在列表显示「剩余 59m」；
  分组标题 BTCUSDT 7 条 / ETHUSDT 6 条。截图 `docs/shots/alert-manager.png`。

### 交易动作通知（用户新增需求 + §10）

覆盖「下单成功/失败/撤单」等所有交易状态变化：

- **全局订阅**：App 启动即连 `/ws/trading`（交易面板关着也能收到）；
  `order.status` 映射为「已挂单 / 部分成交 / 已成交 / 已撤销 / 被拒绝 / 已过期 / 状态未知」，
  `order.external` 映射为「发现外部委托」。
- **三路投递**：应用内通知栈（始终）+ 桌面系统通知（需授权，仅页面不在前台时弹）
  + 提示音（成功两声上行、失败一声下行，WebAudio 合成，无音频资源）。
- **去重**：本机动作（提交/撤单/改单）先 `announceTrade()` 登记，WS 同一条到达时抑制，
  同一订单同一状态 60 秒内只播一次；`CREATED/VALIDATING/SUBMITTING/CANCEL_PENDING` 不打扰。
- **可读性**：内部流程标记（`cancel response`、`private websocket`）不展示给用户。
- **开关**：交易顶栏「提示音 / 桌面通知」两个按钮，偏好存 `finpulse_trade_notify_v1`。
- **后端配合**：`order.status` 载荷补充 symbol/side/qty/price/avg_price/account_id
  （原来只有 local_id，关面板时前端查不到上下文），向后兼容的加法。
- 单测：`scripts/test-trade-notify.cjs` 5 条；实测：模拟盘下单 → 「已挂单」、
  撤单 → 「已撤销 · 委托已从交易所撤下」，截图 `docs/shots/trade-notifications.png`。

### 图表绘图工具（任务书 §2）

- 工具：**水平线 / 趋势线 / 射线 / 矩形 / 斐波那契回撤 / 两点测量**。
- 交互：点一次落点（两点工具点两次）；`tool=null` 时为选择模式，点中对象选中并可拖动；
  `Delete/Backspace` 删除选中对象（锁定对象不删）；再点同一工具取消。
- 存储：**按「交易所@标的@周期」隔离**，切换品种/周期不会串图；
  只存 `{t(秒), p}` 数据点，窗口缩放后自动重算像素；坏数据整条丢弃（不半渲染）。
- 显示：SVG 覆盖层，默认 `pointer-events: none`（不抢图表的缩放拖动），
  只有正在画或已选中时才接管指针。
- 工具栏常驻在周期条下方，不塞进「指标」菜单。
- 单测：`web/scripts/test-drawing.cjs`（8 条：key 隔离、坏数据、点数校验、斐波那契、
  测量、射线、命中距离、空文档），纳入 `npm run test:trading`。
- 实测（Electron 真实渲染）：5 种图形全部落库
  `finpulse_drawings_v1|binance_futures@BTCUSDT@15m`，刷新后仍在。
  截图 `docs/shots/drawing-tools.png`。

## 三、部分实现（有壳缺能力）

| 能力 | 现状 | 缺口 |
|---|---|---|
| 图表截图 | 已接 UI：每张图工具栏「截图」→ 下载 PNG（`takeScreenshot`，仅 canvas，不含绘图对象） | 未支持复制到剪贴板 |
| 图表最大化 | 只有分析区双击 | 单图没有独立最大化按钮/快捷键 |
| 图间联动 | 周期联动 + 十字光标联动已实现 | 无「标的联动（一键套用到全部）」与「可视范围联动」 |
| 指标联动 | 各图独立配置 | 无「把当前图指标套用到全部」 |
| 提醒 | 价格/涨跌幅条件、窗口、重复触发、冷却（30s–24h）、**有效期**、开关、分组视图、触发历史与已读/未读均已实现 | 缺：成交量/OI/资金费率/RSI/EMA 交叉等条件类型（需先定数据口径） |
| 工作区 | 单一 `Workspace`（布局尺寸） | 无多命名工作区、无导入导出 |
| 复盘统计 | 有 `fills`/`orders` 接口 | 无胜率/盈亏比/回撤/日历等统计视图 |

## 四、缺失（本轮未做）

1. 绘图对象的**平行通道、时间测量、风险收益比测量**；对象属性面板（颜色/线宽/隐藏/锁定 UI）。
2. ~~多图布局预设与图间十字光标联动~~ **已补**：1 / 2∥ / 2= / 3 / 4 五种预设
   （超出张数的槽位不挂载、不取数），十字光标可跨图联动（默认关，可随时切换；
   休市或不同周期的时间点不动，不伪造）。
3. 交易复盘与账户统计（§11）。
4. 命名工作区管理（§12）。
5. ~~交易辅助计算器 UI（§8）~~ **已补**：`calc.sizeByRisk()` + 下单面板内
   「仓位计算器」（入场/止损/止盈/最大亏损 → 张数·保证金·名义·盈亏比·保本价·
   双边手续费·告警），一键填入草稿但不提交。强平价交给交易所预览，前端不估算。
6. 收藏列表的异动高亮、列宽拖拽、多条件筛选（§4）。
7. 跨市场相关性/相对强弱（§6）。
8. 资讯与图表的双向联动、事件标记（§15）。
9. 统一金融格式化模块（§17）：`components/trading/format.ts` 已可用，
   但全局仍有零散 `toFixed`，未收敛成单一入口。

## 五、缺失的后端能力（前端无法自造）

| 需求 | 缺什么 |
|---|---|
| 交易复盘 | 无「按日/按周聚合的已实现盈亏」接口；`/fills` 需前端全量拉取再算，长历史不可行 |
| 资金流水（充值/提现/资金费） | 无接口；无法区分盈亏与出入金 |
| 多空比 / 清算历史 | 后端 capability 标记为仅 WS/不支持，无历史序列接口 |
| OI 分钟级历史 | Binance 原生 `openInterestHist` 仅 30 天，且后端只落了 5m |
| 财经事件/财报日历 | 无数据源接口 |
| 提醒的后端持久化 | 提醒目前只在前端运行期间生效 |

## 六、性能与验证

- 绘图覆盖层不引入新依赖（原生 SVG），不重建图表实例：`DrawOverlay` 只读
  `timeToCoordinate/coordinateToTime/priceToCoordinate/coordinateToPrice`，
  缩放时通过 `subscribeVisibleLogicalRangeChange` + `ResizeObserver` 触发重算。
- 投影函数**在调用时读 ref**（踩过的坑：写进 `useMemo` 会把图表创建前的 `null`
  缓存住，导致永远算不出坐标、画不出任何东西）。
- 回归：`node --test scripts/*.cjs` **249 pass**（新增 8 条绘图逻辑）；
  `tsc -b` + `vite build` 通过。
