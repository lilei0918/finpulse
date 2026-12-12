# 币安模拟交易（Demo Mode）接入

OMS 默认账户是 `binance-demo`。没配密钥也能看行情（公开接口），下单需要密钥。

## 1. 建 Demo 密钥

1. 登录币安后进入 **Demo Trading**（`demo.binance.com`）
2. 打开 API Key 管理：`https://demo.binance.com/en/my/settings/api-management`
3. 新建 key，记下 **API Key** 与 **Secret**

Demo 环境的密钥只在 demo 环境有效，与实盘 key 不通用。

## 2. 配置到 FP

### 方式 A：写进系统密钥环（与 OKX 模拟盘同一套，推荐）

OKX 模拟盘的凭据就是这么存的（`secret-tool`，service=`finpulse-trading`，
account=`okx-demo`）。币安照做，account 换成 `binance-demo`：

```bash
cd ~/Documents/finpulse
./scripts/set-trading-credentials.sh binance-demo
# 按提示输入 API Key / Secret（隐藏输入，不进 shell 历史）
systemctl --user restart finpulse-backend.service

# 核对是否已写入（不显示密钥内容）
./scripts/set-trading-credentials.sh --check binance-demo
```

币安不需要 passphrase，脚本只对 `okx*` 账户才询问。

### 方式 B：环境变量

临时（当前 shell 启动）：

```bash
export BINANCE_DEMO_API_KEY=...
export BINANCE_DEMO_API_SECRET=...
```

常驻（systemd 用户服务）：

```bash
mkdir -p ~/.config/systemd/user/finpulse-backend.service.d
cat > ~/.config/systemd/user/finpulse-backend.service.d/binance-demo.conf <<'EOF'
[Service]
Environment=BINANCE_DEMO_API_KEY=你的key
Environment=BINANCE_DEMO_API_SECRET=你的secret
EOF
systemctl --user daemon-reload
systemctl --user restart finpulse-backend.service
```

也可以写进系统密钥环（`secret-tool`），账户 id 用 `binance-demo`。

## 3. 验证

```bash
# 账户状态应为 READY，credential_status = OK
curl -s localhost:8765/api/trading/v1/status | jq '.accounts[] | {account_id, status, credential_status}'

# 公开行情（无需密钥）
curl -s 'localhost:8765/api/trading/v1/market/binance-demo/depth?symbol=BTCUSDT&limit=5'
```

## 4. 端点说明（与老 testnet 不同）

| 能力 | Demo Mode（本项目使用） | 老 Testnet |
|---|---|---|
| 现货 REST | `https://demo-api.binance.com/api` | `https://testnet.binance.vision/api` |
| U 本位合约 REST | `https://demo-fapi.binance.com/fapi` | `https://testnet.binancefuture.com/fapi` |
| 行情 | 与实盘同源 | 独立行情 |
| 余额 | 可随时在 UI 重置 | 每月重置 |

`ccxt` 的 `enable_demo_trading(True)` 指向的是 **testnet**，所以适配器按文档显式覆盖了 demo 域名
（见 `app/trading/adapters/ccxt_adapter.py::_apply_binance_demo`）。用 testnet 会得到和主界面
不一致的报价。

## 5. 切换实盘

配好实盘 key 后，把 `FINPULSE_TRADING_BINANCE_MODE` 从 `demo` 改为 `live` 即可新增实盘账户。

> 注意：项目读的是 **`FINPULSE_` 前缀**（见 `app/paths.py::env`），不是裸 `TRADING_*`。
> 同样 `FINPULSE_TRADING_OKX_MODE`、`FINPULSE_TRADING_PAPER` 也是这个规则。
实盘账户与 `binance-demo` **不共用凭据**（前缀分别是 `BINANCE_` 与 `BINANCE_DEMO_`）。
