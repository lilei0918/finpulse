# Trading V1 开发记录

> 本文件持续更新。恢复开发时先读本文件，再看 `git status`。

## 2026-12-08

### 完成

- 建立 `app/trading` 独立包。
- Decimal 订单/成交/仓位模型与显式订单状态机。
- asyncio 事件总线。
- SQLite WAL 仓储：accounts/orders/fills/positions/events/risk/audit/balances。
- 风险引擎基础规则。
- OMS：client_order_id 幂等、超时 UNKNOWN、不自动重发、撤单、REST 对账。
- CCXT async adapter：OKX demo、Binance testnet；live 只读保护。
- `/api/trading/v1/*` 本机 API，可选 token。
- 单元测试 5 个；全后端测试通过。
- OKX 模拟盘实测：
  - 读取账户成功；
  - 通过 OMS 挂单，ACK -> OPEN；
  - 撤单 CANCELED；
  - `order_events` 完整记录。
- 接入 CCXT Pro 私有 WS：
  - OKX `:443` 修复；
  - Binance read-only；
  - watch_orders / watch_positions；
  - 自动重连和状态。
- 新增 `/ws/trading` 事件 WebSocket（snapshot + heartbeat + order 事件）。
- 新增 OMS 面板：账户/持仓/本地订单/风险预览/下单/撤单/对账/平仓。
- K 线图接入 OMS 持仓/委托线（5s 刷新，独立于行情管道）。
- 成交记录同步：CCXT fetch_my_trades -> fills，OMS 面板显示；实测开/平仓成交与手续费。
- 订单/成交按 symbol/时间筛选与 CSV/JSON 导出；OMS 面板提供下载链接。
- K 线 OMS 线右键菜单：撤单/市价平仓（二次确认）。
- 改单能力矩阵、OMS 改单、批量撤单；OKX demo 实测改价成功。
- OMS 下单支持附加止盈/止损；RiskEngine 校验方向，OKX 实测 attachAlgoOrds 生效。
- 交易统计接口与 OMS 统计行；成交名义按 contractSize 换算，修复合约张数误算。
- Paper Trading 复用 OMS/风控/SQLite：市价、限价、持仓、平仓、成交、统计；paper account 已注册。
- 交易复盘备注/理由/策略标签持久化，OMS 订单行可直接编辑。
- 凭证管理接入 Linux Secret Service，OKX/Binance 密钥已迁移；提供状态/写入/删除 API 和迁移脚本。
- 旧 OKX/Binance 客户端改用 CredentialManager；`.env` 交易密钥已移除，env fallback 已关闭（`env_fallback=false`）。
- 策略标签绩效：按 tags 汇总订单/成交/名义/手续费/已实现盈亏/胜率；OMS 显示标签表。
- 逐笔成交标签（fill_notes），成交级标签优先于订单级标签，支持分腿归因。
- 图表拖动 OMS 委托线：本地预览 → 松手确认 → modify API。
- 本地条件委托（above/below、市价/限价、Reduce Only）与监控任务；paper 实测 ARMED→TRIGGERED。
- 部分平仓：按 qty/fraction 平仓，paper 实测开 0.002 平 0.001 剩 0.001。
- OKX 原生 trigger/move_order_stop 条件单接入；实测 native trigger 创建/撤销、move_order_stop 创建/撤销成功。
- Capability 矩阵增加 native_trigger/native_trailing，只读账户自动禁用。
- 原生移动止损实际触发成功：pending 消失后通过 algo history 同步为 TRIGGERED，持仓归零。
- 账户/风险预览补充维持保证金、保证金率、预估手续费、止损亏损；强平价不可得时不伪造。
- OKX 逐仓强平估算接入 position-tiers；全仓无其它持仓时单仓估算，否则明确不可用。
- 每日已实现亏损风控接入 service（UTC 当日平仓腿 PnL）；预览返回今日 PnL/限额。
- 多账户 portfolio 聚合 API/UI；paper+OKX+Binance 实测合计正常。
- 凭证连接测试/权限检查 API；OKX trade 权限、Binance futures 未开通/无提现权限均已识别。
- 组合维持保证金 API：按 position tiers 汇总当前持仓 mm/保证金率，缺失 tier 标记 partial。
- 紧急停止开仓持久化 API/UI；允许 Reduce Only，拒绝新开仓。
- OMS 盘口/最新成交 API/UI；OKX demo 5 档+成交实测正常。
- 图表显示条件单触发线（本地/原生/移动止损），撤销后清理。
- OMS 可展开为专业交易工作区（左侧下单，右侧订单/持仓/条件单/成交/标签/盘口）。
- OMS 快捷键 B/S/C/Esc，订单状态/外部筛选。
- 审计日志/风控事件查询 API。
- Windows 安装包 win-build-53（含交易 V1 模块）CI 构建+打包后端 smoke 通过；仍需 Windows 11 真机 UI 验证。
- OMS 下单/风险预览/条件单支持全仓/逐仓选择。
- OMS 凭证管理 UI：系统凭据保存+连接测试，不回显密钥。
- 修复合约持仓名义敞口计算：PositionState.contract_size 参与 RiskEngine。
- OMS 在风控通过后调用交易所 set_leverage；OKX 实测 10x 生效。
- Windows 包加入 keyring 凭据后端；Linux Secret Service 保持默认。
- Windows win-build-55 含整数杠杆校验/凭证 UI；真机验证清单已建立但仍未执行。
- 新增 `scripts/trading_smoke.py`，本地跑通账户/组合/预览/条件单/盘口/图表/审计，不提交交易所订单。
- 原生条件单创建前接入 RiskEngine；OKX trigger 创建/撤销实测通过。
- 修复本地条件单被风控拒绝时误标 TRIGGERED 的问题，改为 FAILED。
- 修复 OMS 面板 TDZ 崩溃：filteredOrders 在 orderFilter useState 之前初始化；已调整顺序并浏览器验证。
- 持仓增加 notional/margin/ROE，OM​S 持仓表显示名义与 ROE。
- 实盘就绪审计 API，明确 ready=false 并列出阻塞项。
- 执行一致性 API：本地/交易所未完成订单差集检查；OKX/Binance 实测一致。
- 组合风险新增单品种冲击强平估算（其它仓位固定），方法明确标注。
- OMS 盘口点击自动填限价。
- 批量撤销条件单 API/UI；paper 实测 canceled=1。
- OMS 快捷下单默认：全仓30x、对手价1、100%数量；止损改为本金的 -10%（非价格 -10%）。
- 快捷单预留 2% 手续费/维持保证金，避免 OKX `Insufficient USDT margin`；订单 reason 显示交易所拒单原因。
- 交易工作区改为左自选+OMS、右 K 线；OMS 默认；左栏宽度拖动方向修正；1920/2560/1440 截图验证。
- 修复 stats Decimal 序列化 502 与 OKX fills limit 参数错误。
- 修复风险预览异步状态导致提交使用旧决策的问题。
- 用户明确暂不开通 Binance 合约权限；Binance 账户保持只读，不执行合约下单。
- 外部成交自动导入：缺失本地订单时创建 external 占位并写入成交；OKX 历史 100 笔成交已验证。
- 后端重复下单指纹拦截（2s 默认窗口），防止前端重复点击造成重复开仓。
- 已实现盈亏/胜率/Profit Factor/最大回撤统计（平均成本、手续费扣除）。
- 新增 `/api/trading/v1/risk-preview` 与 `/close`。
- 增加启动/30s 自动对账：
  - 账户、持仓、当前委托同步；
  - 外部订单导入；
  - UNKNOWN 订单查询；
  - OKX demo 与 Binance read-only 对账均无错误。

### 未完成

- 成交级回放、条件委托历史、启动时等待对账完成。
- `/ws/trading` 尚未被前端交易面板消费。
- 私有 WS 尚未做完整断线期间的事件缺口检测。
- Binance demo 账户验证（需要 demo API Key，当前只读）。
- 新 OMS 的专业交易 UI；现有 OKX/Binance 面板仍用旧链路。
- OS 凭据存储。
- Paper Trading 复用 OMS。
- 完整保证金/强平/滑点/风险限额模型。
- 交易统计与复盘。
- 实盘授权流程与安全审计。

### 下一步

1. 将现有 OKX 面板逐步切到 OMS API（先只读/模拟）。
2. 增加账户/持仓/订单定时对账与 UNKNOWN 恢复。
3. 接入 CCXT Pro 私有 WS（需评估许可/依赖）。
4. 建立交易 UI 工作区与订单/成交/持仓表。
5. 做故障注入测试和交易统计。


## 交付报告

见 `docs/TRADING_FINAL_REPORT.md`（2026-12-08，NixOS Paper/OKX demo 可用，实盘未启用）。
