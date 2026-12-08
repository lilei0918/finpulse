# FinPulse Trading V1 — 交付报告

日期：2026-12-08  
分支：`design/terminal-ui-v2`  
范围：多交易所交易模块，默认只读/模拟，实盘未启用。

## 1. 结论

NixOS 本机交易模块已可日常用于 **Paper + OKX 模拟盘**：

- OMS / 风控 / 对账 / SQLite 持久化
- 条件单 / 原生移动止损
- 部分平仓 / 改单 / 全部撤单
- 盘口 / 最新成交
- 图表交易线与拖动改单
- 专业 OMS 停靠/全屏工作区
- 凭证管理，OS 凭据存储
- Binance 只读账户

**不包含**：实盘下单授权、Binance 合约交易（用户决定不开通）。

## 2. 账户与运行状态

```text
paper             paper
okx-demo          demo
binance-readonly  readonly
```

```text
FINPULSE_TRADING_V1_ENABLED=1
credentials.backend=secret-service
credentials.env_fallback=false
emergency_stop=false
health=ok
```

## 3. 后端组件

```text
app/trading/models.py           Decimal 订单/仓位/成交模型与状态机
app/trading/oms.py              幂等 OMS、超时 UNKNOWN、改单/撤单
app/trading/risk.py             风控：名义/杠杆/保证金/日亏损/紧急停止
app/trading/repository.py       SQLite WAL schema v6
app/trading/reconciliation.py   启动/30s 对账 + 外部订单导入
app/trading/service.py          交易服务编排
app/trading/streams.py          CCXT Pro 私有 WS
app/trading/adapters/           CCXT / Paper
app/trading/credentials.py      Secret Service/keyring
app/trading/liquidation.py      逐仓/单仓全仓强平估算
app/trading/margin.py           组合维持保证金
app/trading/stats.py            已实现/回撤/平仓腿
```

## 4. API

```text
/api/trading/v1/status
/api/trading/v1/accounts
/api/trading/v1/portfolio
/api/trading/v1/account/{id}
/api/trading/v1/orders/{id}
/api/trading/v1/fills/{id}
/api/trading/v1/order
/api/trading/v1/orders/{account}/{local}/modify
/api/trading/v1/orders/{account}/{local}/cancel
/api/trading/v1/cancel-all/{account}
/api/trading/v1/close
/api/trading/v1/risk-preview
/api/trading/v1/risk/portfolio/{account}
/api/trading/v1/risk/emergency-stop
/api/trading/v1/conditional
/api/trading/v1/market/{account}/depth
/api/trading/v1/chart
/api/trading/v1/consistency/{account}
/api/trading/v1/live-readiness
/api/trading/v1/credentials/*
/api/trading/v1/credentials/status
/api/trading/v1/capabilities
/api/trading/v1/orders/{account}/{local}/reconcile
/api/trading/v1/conditional/cancel-all/{account}
/api/trading/v1/notes
/api/trading/v1/fill-notes
/api/trading/v1/export/{local_id}
/api/trading/v1/audit
/api/trading/v1/risk-events
/ws/trading
```

> 完整路由以 `app/main.py` 为准，当前共 **42 条**（上表为按功能归并的摘要，不是逐条清单）。

## 5. 安全

- 默认 Paper / demo；live adapter 不构造
- `live-readiness.ready=false`，明确阻塞项
- Binance 只读，无合约权限
- Secret Service 为默认后端；env fallback 已关闭
- 凭证 API 不返回 key/secret
- 风控不可绕过：原生条件单、改单、设置杠杆均经过检查
- 交易所杠杆在风控通过后才设置（`risk.check` 校验 `max_leverage` 后，服务才调用 `adapter.set_leverage`）
- 重复下单拦截由 **OMS 层**实现：提交前按 `(account_id, client_order_id)` 查库，命中即返回既有订单，不再发往交易所；超时进入 `UNKNOWN` 且**永不自动重发**
- 紧急停止持久化到 DB（重启后仍生效），且允许 Reduce Only 平仓
- 纵深防御：即使把 `TRADING_OKX_MODE` 误设为 `live`，因 `allow_live` 恒为 `False`，适配器 `read_only=True`，下单仍会被拒
- 访问控制：所有交易接口经 `_trading_guard`，默认仅允许回环地址（`127.0.0.1` / `::1` / `localhost`），
  可用 `TRADING_API_TOKEN` + `x-trading-token` 头做额外校验（默认未设置 token）
- **注意**：若将来把后端放到反向代理后面，`request.client.host` 会变成代理地址（通常是 127.0.0.1），
  该守卫会误判为本地请求而放行。届时必须设置 `TRADING_API_TOKEN`，或改为校验可信代理头。

## 6. 验证证据

```text
pytest                    619 passed, 1 skipped
frontend static           128 passed
indicator node tests      35/35
tsc --noEmit              pass
vite build                pass
trading_smoke.py          PASSED
health sources connected  binance_futures/spot/us_perps/cn/global
```

> `1 skipped` 为 `tests/market_data/test_freqtrade_adapter.py::test_import_feather_to_kline_store`，
> 该用例 `importorskip("pandas")` / `importorskip("pyarrow")`，而这两项属于可选 extra
> `history`，默认安装（含 CI 的 `uv sync --frozen --group dev`）不含该 extra，故必然跳过。
> 需要跑它请用 `uv sync --extra history`。

真实模拟盘验证：

- OKX 市价开/平仓
- OKX 原生 trigger 创建/撤销
- OKX 原生 move_order_stop 实际触发并平仓
- 移动止损触发后条件单同步 TRIGGERED
- OKX 10x 杠杆实际生效
- 外部 100 笔历史成交导入

## 7. 已知限制

1. 实盘授权流程未实现；live 永远只读。
2. Binance 合约未开通（用户决定），只读。
3. 多仓组合强平未精确建模；此时返回 unavailable，不伪造。
4. Windows 11 真机未验证；CI 打包 smoke 通过。
5. Paper 盘口不支持。
6. 无交易所原生 Binance 条件单。
7. `test_import_feather_to_kline_store`（Feather 成交报表导入）在默认安装下被跳过：
   它依赖可选 extra `history`（pandas + pyarrow）。也就是说**这条导入路径在 CI 中没有实际执行过**，
   要么把 extra 加入 CI，要么补一个不依赖 pandas 的轻量用例。
8. 紧急停止只拦开仓，不拦减仓（设计如此，避免急停时无法平掉风险敞口），需在运维文档中明确。

## 8. 最终验收

2026-12-08 最终回归：

```text
pytest 619 passed, 1 skipped（可选 extra history 未安装）
frontend static 128 passed
indicator node 35/35
tsc --noEmit / indicator tsc / vite build pass
trading_smoke.py PASSED
health ok
trading enabled; emergency_stop=false
live-readiness ready=false
```

验收结论：**Paper/OKX 模拟盘交易模块交付完成；实盘保持关闭，Binance 保持只读。**
未执行项：Windows 11 真机 UI 验证（用户自行测试）。

## 9. 后续优先级

1. Windows 11 真机验证（用户执行）。
2. 实盘就绪审计通过后，再设计显式人工授权流程。
3. 多仓组合保证金/强平模型。
