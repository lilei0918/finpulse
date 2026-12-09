# 交易账户凭据加载与自动恢复

> 目标：后端早于系统密钥环解锁启动时，`paper`、`okx-demo`、`binance-readonly` 仍能正确展示各自状态；密钥环解锁后自动完成凭据加载、适配器初始化、私有 WS 连接与交易同步，**无需重启后端**。

## 1. 根因

- 凭据存放在系统 Secret Service（`service=finpulse-trading`）。
- systemd user service 随登录启动，早于 login keyring 解锁。
- 旧实现只在 `TradingService.from_env()` 启动阶段同步读取一次凭据；读不到就只注册 `paper`，之后不再重试。
- `secret-tool` 可能不在 systemd 服务的 PATH 中，旧实现直接 `shutil.which` 失败后没有 NixOS 回退路径。
- 凭据读取失败与“凭据不存在”没有区分，容易被误判为丢失。

## 2. 凭据状态机

`app/trading/credentials.py` 新增 `CredentialState` / `CredentialResult`：

| 状态 | 含义 | 恢复策略 |
| --- | --- | --- |
| `OK` | 读取成功 | 进入初始化 |
| `MISSING` | Secret Service 正常响应但没有该条目 | 60s 低频重试 |
| `MALFORMED` | JSON 不合法或缺 key/secret | 60s 低频重试 |
| `KEYRING_LOCKED` | secret-tool 返回 locked / 未知非零退出 | 2/5/10/30/60s 退避，无上限 |
| `SERVICE_UNAVAILABLE` | D-Bus / Secret Service 暂不可用 | 同上，并在下次读取时重新发现后端 |
| `TOOL_MISSING` | secret-tool 不存在 | 60s 低频重试 |
| `TIMEOUT` | secret-tool 超时 | 同上（退避） |
| `ERROR` | 其他读取异常 | 退避 |

- `secret-tool` 路径解析顺序：`FINPULSE_TRADING_SECRET_TOOL` → `shutil.which` → `/run/current-system/sw/bin/secret-tool` → `/usr/bin/secret-tool`。
- `CredentialManager` 不再在构造时永久失败：D-Bus 后出现时会自动重新发现后端（`_discover_store`）。
- 所有外部进程调用通过 `asyncio.to_thread` + 超时执行，不阻塞事件循环。
- 任何失败都不会删除、覆盖或重置已有凭据；日志和 API 只输出状态码与自定义说明，不输出密钥。

## 3. 账户生命周期

`app/trading/account_state.py` 新增 `AccountStatus`，与 `paper/demo/readonly/live` 模式相互独立：

`WAITING_CREDENTIALS`、`KEYRING_LOCKED`、`CREDENTIALS_MISSING`、`CREDENTIAL_ERROR`、`INITIALIZING`、`CONNECTING`、`SYNCING`、`READY`、`DEGRADED`、`AUTH_FAILED`、`DISCONNECTED`、`DISABLED`。

- 只有 `READY` / `DEGRADED` 允许读取账户数据；`trading_enabled` 还要满足非只读、无 `NO_FUTURES_PERMISSION` 等条件。
- `binance-readonly` 始终 `trading_enabled=false`。
- 账户配置（`accounts` 表）与凭据分离：即使密钥环未解锁，已配置账户仍在 OMS 列表里显示状态。

## 4. 异步恢复

`app/trading/recovery.py` 的 `AccountRecoveryManager`：

- `TradingService.start()` 只启动 paper 匹配、对账与恢复任务，**不等待密钥环**。
- 每个账户独立任务 + 独立 `asyncio.Lock`；同一账户不会并发初始化。
- 退避：2s、5s、10s、30s、60s，带 ±20% 抖动；可恢复错误无永久上限，`MISSING/MALFORMED/AUTH_FAILED` 固定 60s 低频检查。
- 成功进入 `READY/DEGRADED` 后任务退出。
- `stop()` 取消所有任务；`set_credentials` / `delete_credentials` / 手动重连会先取消任务并等待账户锁，避免竞态。
- `status()` 只读内存状态，不读取凭据、不连接交易所。

## 5. 完整初始化流程

`TradingService._initialize_account()`：

1. 创建交易所适配器。
2. `load_markets()`（30s 超时）。
3. `fetch_permissions()`（15s，可选；认证错误直接失败）。
4. `fetch_account()` → 余额 + 持仓，写入 `balances/positions`。
5. 暂时加入 `adapters`，调用 `ReconciliationEngine.reconcile_account()`：
   - 同步持仓、未完成委托、外部订单、UNKNOWN 状态修复。
6. `_sync_fills_adapter()` 导入成交。
7. `sync_native_conditionals()` 同步交易所托管止盈止损。
8. 建立 `PrivateOrderStream`（失败则 `DEGRADED`，REST 仍可用）。
9. 更新能力表、`trading_enabled`、`last_success_at`，发布 `account.status` 事件。
10. 任一步失败：关闭适配器/WS，移出 `adapters`，标记 `AUTH_FAILED` 或 `DISCONNECTED`，等待重试。

幂等：账户锁 + `adapters`/`streams` 存在性检查；不会重复创建客户端、WS 或后台任务。
安全：初始化只读账户/订单/成交，不会提交、重放或重试任何历史交易。

## 6. API

`GET /api/trading/v1/status` 保持原有字段，`accounts[]` 新增（非敏感）：

`status`、`credential_status`、`connection_status`、`sync_status`、`trading_enabled`、`capabilities`、`last_error_code`、`last_error`、`last_success_at`、`next_retry_at`、`attempts`。

新增/完善：

- `GET /api/trading/v1/accounts` — 所有已配置账户（含未就绪）。
- `POST /api/trading/v1/accounts/{id}/reconnect` — 手动重连，复用同一恢复路径；HTTP 立即返回（约 <1s），完整初始化在后台继续，状态通过 `account.status` 事件与轮询回传。
- `POST /api/trading/v1/accounts/{id}/disable` / `enable` — 禁用/启用，禁用状态不会被恢复任务重新注册。
- `DELETE /api/trading/v1/accounts/{id}` — 删除并写入 `deleted` 标记，重启后不会重新种入。
- `POST /api/trading/v1/credentials/{id}` / `DELETE` — 改为异步，凭据更新后自动重建适配器并触发恢复。

## 7. 前端

- 账户下拉展示所有已配置账户及状态标签（等待密钥环、凭据缺失、连接中、同步中、认证失败、只读、正常等）。
- 选中未就绪账户时显示状态横幅、说明和「重新连接」按钮；`OrderTicket` 的 `enabled` 绑定 `trading_enabled`，未就绪不可下单。
- 不自动切换用户选中的账户，不修改正在输入的下单参数。
- 20s 轮询保留；`account.status` 事件通过 `/ws/trading` 推送，前端收到后立即刷新状态，不增加高频请求。

## 8. systemd 与多 worker

- 不依赖固定 `sleep` 或 `graphical-session.target`；恢复完全由应用层完成。
- 应用当前按单 uvicorn worker 部署。`start()` 检测 `WEB_CONCURRENCY > 1` 时拒绝启动交易服务，避免同一账户被多个进程重复初始化。多 worker 部署需要额外的跨进程 leader 选举，暂不支持。

## 9. 测试

`tests/trading/test_account_recovery.py`（17 项）覆盖：

- 启动时密钥环未解锁，随后解锁 → 自动 READY。
- 连续多次 locked 后成功。
- `MISSING` / `MALFORMED` / `TOOL_MISSING` / `TIMEOUT` 状态区分。
- 认证失败回滚适配器。
- 部分初始化失败回滚。
- 并发恢复只初始化一次。
- 手动重连、禁用、删除、只读账户、WS 失败降级。
- 多账户独立恢复。
- `status()` 不读取凭据。
- `stop()` 取消恢复任务。

`tests/trading/test_credentials.py` 新增：后端暂不可用后重新发现、`FINPULSE_TRADING_SECRET_TOOL` 路径覆盖、真实 `secret-tool` 子进程的 locked/missing/malformed/OK 分类。

## 10. 验证结果

- 后端全量：`640 passed`（含新增 17 + 3 项）。
- 真实重启验证：`paper:READY`、`okx-demo:READY/trading`、`binance-readonly:READY/read-only` 在启动后自动出现，无需手动重启。
- 手动重连、禁用/启用均返回 `READY` 并恢复 `trading_enabled`。
- 前端 `tsc --noEmit`、`vite build`、`test:static`（137 项）通过。

## 11. 仍存在的问题

- 当前没有凭据录入 UI；更新凭据仍需调用 `POST /api/trading/v1/credentials/{id}`。
- 币安 USDT-M 适配器 `native_trigger=false`，即使凭据恢复也不支持交易所托管止盈止损。
- 多 worker 部署被显式拒绝，跨进程 leader 选举未实现。
- Secret Service 若被系统策略永久拒绝且无 keyring 后端，会一直处于 `CREDENTIAL_ERROR` 低频重试。
