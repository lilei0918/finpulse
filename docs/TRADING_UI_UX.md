# FinPulse 交易模块 UI/UX 优化报告

> 本次优化仅针对交易模块（OMS），未改动行情、K 线、资讯、技术指标、自选列表等独立模块，也未改变交易所接口、订单管理、风控与交易执行核心逻辑。

---

## 1. 现状审计结论

### 1.1 优化前的问题

- **空间利用率极低**：交易面板被塞进左侧栏一个约 `438×560` 的抽屉，持仓、委托、盘口、下单全部纵向堆叠，关键信息需要反复滚动。
- **操作流程繁琐**：
  - 开平仓大量使用 `window.prompt/confirm`。
  - 没有保证金输入，只能输入张数。
  - 没有止盈止损入口，需要借助外部条件单页面。
  - 账户/品种切换依赖弹窗，容易把上一品种的参数带入新订单。
- **信息密度不足**：持仓表仅显示品种、方向、数量、开仓价、未实现盈亏，缺少杠杆、保证金、名义价值、ROI、强平价、距强平百分比、止盈止损状态。
- **实时刷新干扰**：下单按钮文案随行情实时变化，按钮宽度抖动，存在误点风险。
- **状态反馈缺失**：提交后没有非阻塞 Toast，用户无法知道是否成功、是否部分成交、是否被拒绝。

### 1.2 优化前点击次数（手动复现）

| 操作 | 优化前 | 优化后 |
| --- | --- | --- |
| 开多（选择账户→选品种→输数量→确认） | 5-7 次 + 多次滚动 | 2-3 次 |
| 部分平仓 | 3-4 次 prompt | 2 次（展开→选比例→确认） |
| 设置止损 | 无入口，需跳出 | 2 次（持仓行→输入→确认） |
| 撤单 | 弹窗确认 | 1-2 次 |

---

## 2. 布局方案

### 2.1 整体分区（v3：左侧下单 + 右上持仓/委托 + 右下 4 图）

点击「交易」默认进入 OMS。OMS 铺满 FP 主区，自选面板收起：

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ OMS 顶栏：交易所/账户/品种/模式/可用保证金/连接状态/紧急停止/关闭              │
├────────────────┬─────────────────────────────────────────────────────────────┤
│  左侧下单区     │  右上方：当前持仓（高 = 委托面板高度 / 2）                   │
│  （默认 336px） ├─────────────────────────────────────────────────────────────┤
│  1. 开多/开空   │  右上方：当前委托 / 条件委托 / 历史 / 成交（同高）            │
│  2. 连接与同步  ├─────────────────────────────────────────────────────────────┤
│  3. 强平风险    │                                                             │
│  4. 账户资金    │  右下方：4 个 K 线窗口（2×2，占满剩余高度）                  │
│  5. 风控限额    │                                                             │
│  6. 盘口        │                                                             │
└────────────────┴─────────────────────────────────────────────────────────────┘
```

- **左侧下单区**：固定宽度（默认 336px，范围 300–460px，可拖动）。下单面板固定在顶部，其下的信息卡片与盘口整体滚动。
- **右上持仓/委托**：两段表格上下排列，各占表格区高度的一半（默认 300 / 2 = 150px），宽度铺满右栏；持仓表在前，委托面板在后。
- **右下 4 图**：放置原有的 4 图图表区（`chart-grid`，2×2），占满右栏剩余高度；热力图模式下则显示热力图工作区。
- **手动调高**：表格区与 4 图之间有横向分隔条（`.tw-splitter-h`），可上下拖动；向上拖表格变高、4 图变矮，向下反之。表格区总高范围 240–620px，且始终给 4 图保留至少 220px。
- **盘口**：位于风控限额下方，点击卖档填买入价、点击买档填卖出价；**已移除“最新成交”看板**。
- 图表区由 App 作为 `children` 传入 `TradingWorkspace`，渲染在右栏下方的 `.tw-charts` 槽位。

### 2.2 FP 联动行为

- 默认进入 FP 时 `tradingDockOpen = false`，显示「自选 + K 线」。
- 点击顶栏「交易」默认打开 OMS（`openTradingDock()` 会把 `tradingVenue` 设为 `oms`）；已在 OMS 时再点一次收起。
- `omsActive = tradingDockOpen && tradingVenue === "oms"` 时，`terminal-layout` 进入 `oms-mode`：
  - 自选面板 `.watch-side` 与 `.side-resizer` 不再渲染。
  - OMS 铺满主区，4 图移到右下方。
- 在 OMS 顶栏切回「币安 / OKX」时，`omsActive` 为假，自选面板恢复。
- 关闭 OMS（右上角 ✕ / Esc）后回到自选 + K 线布局。

### 2.3 响应式策略

- `1920×1080`：左下单 + 右上双表 + 右下 4 图；左栏信息卡片与盘口可滚动。
- `2560×1600`：右下方 4 图获得更大高度，双表仍保持 150px × 2。
- `≤1399px`：自动收起委托面板，只保留持仓表，给 4 图让出高度。
- `≤1100px`：顶栏次要元素收起，左栏盘口隐藏。

### 2.4 布局持久化

新增 `finpulse_trading_ui_v1` 本地存储项，保存：

- 左侧下单区宽度、表格区总高度（持仓/委托各取一半，横向分隔条拖动写入 `bottomHeight`）。
- 持仓表可见列、排序规则、过滤文本。
- 下次打开交易工作区时自动恢复。

---

## 3. 下单面板（最高优先级）

文件：`web/src/components/trading/OrderTicket.tsx`

### 3.1 信息架构

按操作频率分层：

1. **高频**：多空方向、订单类型（市价/限价）、价格、数量/保证金、下单按钮。
2. **中频**：杠杆、全仓/逐仓、数量单位切换、快捷保证金、仓位比例。
3. **低频**：止盈止损高级区域（默认折叠）。

### 3.2 核心交互

- **方向切换**：顶部大按钮“开多/开空”，选中后按钮颜色对应涨跌色，避免方向错误。
- **价格模式**：限价单支持“手动、对手价、标记价”。点击盘口档位自动填入对应价格，不重置数量。
- **输入单位**：数量输入可在“保证金(USDT)、名义价值(USDT)、币数量、张数”之间切换，后台自动按合约大小与杠杆换算。
- **快捷保证金**：50 / 100 / 200 / 300 / 500 / 1000 USDT 一键填入。
- **快捷仓位比例**：10% / 25% / 50% / 75% / 100% 按可用保证金计算。
- **杠杆**：滑块 + 1x/5x/10x/20x/30x 快捷按钮，受品种最大杠杆限制。

### 3.3 实时预估

修改价格、数量、杠杆、保证金任意一项时，实时计算并展示：

- 委托张数、名义价值、所需保证金。
- 预计手续费（如后端返回）。
- 预估强平价格（后端 `risk-preview`）。
- 止盈/止损触发价、预计盈亏、盈亏比。
- 无法可靠计算的数据显示为“—”，不虚构。

### 3.4 风控与反馈

- 下单前调用 `/api/trading/v1/risk-preview`，展示“风控通过/警告/拒绝”结论。
- 提交后状态流转：正在提交 → 等待交易所确认 → 已确认/部分成交/已拒绝。
- 使用非阻塞 Toast 展示结果，不阻塞后续操作。
- 高频行情刷新不会导致输入框失焦、参数重置或按钮位置变化：
  - 按钮尺寸固定，文案中的价格只作为参考，不实时跳动。
  - 输入框值由 React 受控状态管理，行情更新不覆盖用户输入。

---

## 4. 持仓管理

文件：`web/src/components/trading/PositionsTable.tsx`

### 4.1 高密度持仓表

展示字段：交易所/账户、品种、方向、杠杆、持仓数量、开仓均价、标记价格、保证金、名义仓位价值、未实现盈亏、ROI、强平价格、距强平百分比、止盈止损状态。

### 4.2 行内快捷操作

点击持仓行操作列：

- **平仓**：展开市价/限价/比例平仓面板，无需跳转。
- **止盈止损**：在同一行展开 TP/SL 设置，支持按价格、涨跌幅、ROI、盈亏金额输入，实时显示触发价与预计盈亏。
- **调整保证金**：按钮禁用，明确提示“当前 OMS 仅提供保证金查询，调整需在交易所 App 操作”。

### 4.3 防误操作

- 市价平仓需二次确认（4 秒内再次点击才提交）。
- 平仓单强制 `reduce_only`，避免“平仓变反向开仓”。
- 止盈/止损方向错误时，触发价显示“—”并给出 Toast 提示。

---

## 5. 订单管理

文件：`web/src/components/trading/OrdersPanel.tsx`

### 5.1 标签页

- 当前委托、条件委托、历史订单、成交记录。
- 每个标签显示数量徽标。

### 5.2 当前委托

- 支持行内改单（价格/数量）。
- 单个撤单带二次确认。
- 复选框批量撤单。
- 状态 `UNKNOWN` 时提供“对账”按钮。

### 5.3 条件委托

- 区分交易所托管与本地触发。
- 显示触发方向、触发价、数量、执行方式、状态、错误提示。
- 支持撤销。

### 5.4 筛选与排序

- 顶部筛选框按品种过滤。
- 持仓表点击表头排序。
- 列显示隐藏通过右上角齿轮选择。

---

## 6. 账户与交易所切换

文件：`web/src/components/trading/TradingWorkspace.tsx`

- 顶栏始终显示当前交易所、账户、品种、模式（实盘/模拟/只读）、可用保证金、连接状态。
- 切换账户时自动按新交易所归一化品种符号，避免把上一品种的参数错误带入。
- 切换品种时清空已有输入（价格、数量），保留订单类型与杠杆偏好。
- 只读账户自动禁用下单，按钮显示“只读账户，禁止下单”。

---

## 7. 性能优化

- **细粒度订阅**：交易工作区顶层只订阅低频 `tradingVenue` 等必要状态，行情、深度、账户数据走自定义 Hook `useTradingData`，内部轮询而非常驻高频订阅。
- **表格稳定**：持仓/委托行使用 `local_id` / `symbol` 作为 key，行情刷新不引起行重排；操作列 `position: sticky` 保证按钮位置固定。
- **输入防抖**：价格/数量输入使用 200ms 防抖调用 `risk-preview`，避免高频请求。
- **盘口节流**：深度数据按 `depthUpdate` 时间戳展示，不触发父组件重渲染。
- **面板打开期间冻结行情快照**：与全局命令面板机制一致，关闭后补最新一帧。

---

## 8. 交易安全

- 未破坏任何已有安全机制：
  - 重复提交保护：提交期间禁用按钮并显示“提交中…”。
  - 方向确认：开多/开空按钮颜色与文案双确认。
  - 平仓 `reduce_only`。
  - 只读/模拟盘明确标识，实盘按钮使用警示色。
  - 状态未知时禁止再次提交。
- 未绕过后端风控，所有下单仍经过 `/api/trading/v1/risk-preview` 与 `/api/trading/v1/order`。
- 未修改 API 密钥安全机制。

---

## 9. 验证结果

### 9.1 门禁测试

| 测试 | 结果 |
| --- | --- |
| `tsc --noEmit` | ✅ 通过 |
| `vite build` | ✅ 通过 |
| `npm run test:static` | ✅ 通过（136 项，含 8 项交易 UI 结构门禁） |
| `npm run test:trading` | ✅ 通过（22 项：14 项计算/偏好 + 8 项 UI 结构） |
| `.venv/bin/python -m pytest -q` | ✅ 通过（619 passed / 1 skipped） |

### 9.2 界面验证

- v2（两栏）阶段的截图仍保留在 `docs/trading-screenshots/`（`oms-1920.png`、`oms-2560.png`、`oms-1440.png`、`oms-paper-positions.png`、`oms-open-from-fp.png`），用于对照历史布局。
- v3（左下单 + 右上双表 + 右下 4 图）的界面验证：本次会话本机无头 Chrome 因缺少可用共享库无法启动，未能重新截图；已完成 `tsc`、`vite build`、静态门禁与交易 UI 结构门禁。部署后建议在 1920×1080 与 2560×1600 各截一张图替换上述历史截图。

### 9.3 已知限制

- **账户凭据/自动恢复**：见 `docs/TRADING_ACCOUNT_RECOVERY.md`。密钥环未解锁时账户显示 `KEYRING_LOCKED` 并后台自动重试，解锁后会完成适配器、私有 WS、持仓/委托/条件单同步，无需重启后端；币安 USDT-M 仍不支持交易所托管条件单。
- **paper 账户**：后端 `PaperAdapter` 不支持 `fetch_order_book`（盘口为空）与订单改单；撤单返回状态“未知”。UI 已对此给出明确提示，不影响真实账户。
- **调整保证金**：后端未开放保证金调整接口，UI 明确禁用并提示用户去交易所 App 操作。
- **紧急停止**：前端按钮会调用后端 `/api/trading/v1/emergency-stop`，但真实效果取决于后端 OMS 实现。

---

## 10. 关键文件变更

新增：

- `web/src/components/trading/TradingWorkspace.tsx` — 交易工作区总控
- `web/src/components/trading/OrderTicket.tsx` — 下单面板
- `web/src/components/trading/OrderBook.tsx` — 盘口（v2 起不再显示最新成交）
- `web/src/components/trading/PositionsTable.tsx` — 持仓表
- `web/src/components/trading/OrdersPanel.tsx` — 委托/条件/历史/成交
- `web/src/components/trading/RiskCards.tsx` — 账户资金/风控限额/连接同步/强平风险卡片（可组合到左栏）
- `web/src/components/trading/RiskPanel.tsx` — 旧右栏组合（保留兼容）
- `web/src/components/trading/useTradingData.ts` — 数据轮询 Hook
- `web/src/components/trading/api.ts` — 交易 API 封装
- `web/src/components/trading/types.ts` — 交易类型定义
- `web/src/components/trading/calc.ts` — 交易计算（保证金/张数/盈亏/TP/SL）
- `web/src/components/trading/format.ts` — 格式化工具
- `web/src/components/trading/prefs.ts` — 布局偏好持久化
- `web/scripts/test-trading-logic.cjs` — 计算层单元测试
- `web/scripts/test-trading-ui.cjs` — 交易 UI 结构门禁（左栏顺序、双表高度、4 图槽位、无最新成交、默认 OMS）
- `web/tsconfig.trading-tests.json` — 交易测试 tsconfig

修改：

- `web/src/components/OmsTradingDock.tsx` — 透传图表 `children` 给 `TradingWorkspace`
- `web/src/components/TradingDock.tsx` — 保留币安/OKX/OMS 入口；OMS 由 App 主区直接渲染
- `web/src/components/Header.tsx` — 「交易」按钮默认调用 `openTradingDock()` 进入 OMS
- `web/src/App.tsx` — `omsActive`、`TradingAreaWrap`、图表区作为 children 放入 OMS 右下
- `web/src/store.ts` — 默认 `tradingDockOpen: false`
- `web/src/styles.css` — OMS 铺满主区、右上双表、右下图表槽位
- `web/src/storage.ts` — 新增 `finpulse_trading_ui_v1` 存储键
- `web/package.json` — `test:static` 加入 `scripts/test-trading-ui.cjs`

未修改：

- 行情、K 线、资讯、技术指标、自选列表等模块。
- 交易所接口、订单管理、风控、API 密钥安全逻辑。
- 后端核心代码。

---

## 11. 后续建议

1. 后端为 `PaperAdapter` 补齐 `fetch_order_book` 与 `modify_order`，即可在模拟盘完整验证盘口与改单。
2. 后端开放“调整保证金”接口后，前端只需移除禁用状态并接入 `tradingApi.adjustMargin`。
3. 增加键盘快捷键（如 `Ctrl+B` 买、`Ctrl+S` 卖、`Esc` 关闭工作区）可进一步提升操作效率。
4. 对 OKX/Binance 真实账户进行小单验证，确认交易所托管条件单与本地条件单行为一致。

## Latest defaults (2026-12-09)

- Default limit price: 买一价 (best bid), with 对手价/标记价/手动 still available.
- TP/SL panel expanded by default.
- Stop loss: ROI -10% of account principal/equity; take profit empty by default.
- Quantity: 100% available margin (98% safety buffer).
- Daily risk: 20% equity loss blocks new risk-increasing orders.
- ROI trigger conversion uses principal, not position margin.

## 2026-12-09 layout revision

```text
交易工作区：
[开多/开空下单面板] [自选看板，高度与 K 线一致] [单张 K 线，默认 BTCUSDT]
底部：连接与同步 / 强平风险 / 账户资金 / 风控限额 / 盘口 | 当前持仓 / 当前委托
```

- 自选看板点击行切换交易面板品种（图表联动仍需下一轮把 chart key 一并切换）。
- 底部面板高度默认 200px，保证下单面板完整显示；表格式信息不再占用下单面板高度。
- OMS 模式只显示当前一张 K 线，避免 4 图后台加载。
- 截图：`docs/trading-screenshots/oms-watchboard-1920.png`。
