# 交易模块安全（TRADING_SECURITY）

> 只写**已验证**的事实，附代码位置或实测证据。未做的标注 TODO，不假装完成。

## 1. 实盘硬锁（最重要的一道）

```python
# app/trading/adapters/ccxt_adapter.py::CcxtAdapter.__init__
if allow_live:
    raise AdapterError("production trading is disabled")
self.allow_live = False
```
`allow_live` 在设计上恒为 False，任何调用方传入 True 都会在构造时抛错。
**结论**：本轮不存在"代码路径把请求发到实盘"的可能。

另有账户级守卫：
```python
account_id == "binance-demo" and (exchange not in ("binance","binanceusdm") or mode != "demo")
→ AdapterError("account mode conflicts with reserved account identity")
```
防止"用 demo 的 id 配实盘 key"这种错配。

## 2. 凭据存储

| 项 | 现状 |
|---|---|
| 存储位置 | 系统密钥环（`secret-tool`，service=`finpulse-trading`） |
| 格式 | `{"api_key","secret","passphrase"}` JSON |
| 环境变量 | `BINANCE_DEMO_API_KEY` / `BINANCE_API_SECRET`（按账户前缀隔离） |
| 前端可见性 | 不可见。`/status` 只回 `credential_status`（OK/MISSING/KEYRING_LOCKED） |
| 日志 | `describe_error()` 脱敏；本轮实测日志中无 key/secret 片段 |

**已验证**：`grep -ri "api_key\|secret" web/src` 无凭据字段；`/api/trading/v1/status` 响应不含凭据。
**TODO**：Git 历史全量扫描（`gitleaks`）未执行。

## 3. 本地接口访问控制

- FastAPI 仅监听 `127.0.0.1`（`FINPULSE_HOST` 默认）。
- 下单接口有 `_trading_guard(request)`（Origin/Host 校验）。
- **已知限制**：本机任意进程可直接调 `127.0.0.1:8765`，没有 token 鉴权。
  对单用户桌面应用可接受，但**不是**强认证；多用户/暴露到局域网前必须加 token。

## 4. Electron 边界（审计结论）

- `contextIsolation: true`、`nodeIntegration: false`、preload 白名单 IPC。
- 渲染进程无凭据访问能力；交易全部走后端 HTTP。
- **TODO**：IPC 通道逐一白名单核对（未完成）。

## 5. 敏感数据泄露面（检查结果）

| 面 | 结果 |
|---|---|
| React state / Zustand | 无凭据字段 |
| localStorage | 只存 UI 偏好（主题/布局/交易面板偏好），无密钥 |
| 浏览器 devtools | 响应体不含 key/secret |
| 应用日志 | 脱敏后输出（`type + code + 摘要`） |
| 交易报告 / 测试脚本 | 只记录 orderId、状态、价格；不记录签名 |

## 6. 权限最小化建议（实盘前）

1. 实盘 key **关闭提现**、只开合约交易、绑定 IP 白名单。
2. 单独建 `binance-live` 账户，凭据前缀 `BINANCE_`，与 demo 物理隔离。
3. 首次实盘下单前要求二次确认（未实现，列为阻断项）。
