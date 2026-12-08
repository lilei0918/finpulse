# 会话状态 / 重启前快照

> 重启前检查点。恢复工作时先看本文件，再看 `git status` 和 `docs/INDICATOR_PROGRESS.md`。
> 本文件不包含任何 API Key、Secret 或 Passphrase。

## Git

```text
分支：design/terminal-ui-v2
最新提交：5a8102a feat(trading): OKX demo spot/swap limit-order module
远端：origin/design/terminal-ui-v2
```

工作区仅有用户此前修改、尚未提交的文档：

```text
M docs/INDICATOR_PROGRESS.md
M docs/PLAN.md
```

不要覆盖或强制提交这两个文件。

## 后端服务

```text
服务：finpulse-backend.service（systemd --user）
当前：active
开机自启：enabled
Linger：yes
端口：127.0.0.1:8765
```

配置目录：

```text
~/.config/systemd/user/finpulse-backend.service.d/zz-market-data-v2-live.conf
```

当前生产模式：

```text
FINPULSE_MARKET_DATA_ENGINE=v2
FINPULSE_MARKET_DATA_V2_QUOTES=v2
FINPULSE_MARKET_DATA_V2_REALTIME=primary
FINPULSE_MARKET_DATA_V2_SYMBOLS=BTCUSDT,ETHUSDT,SOLUSDT
```

回滚配置保留：

```text
~/.config/systemd/user/finpulse-backend.service.d/zz-market-data-v2-shadow.conf.bak
```

## 重启后检查

```bash
systemctl --user status finpulse-backend.service --no-pager
curl -s http://127.0.0.1:8765/api/health | jq '{status,market_data}'
curl -s http://127.0.0.1:8765/api/okx/status
```

期望：

- health `ok`
- market_data engine `v2`
- OKX status：`enabled=true, configured=true, demo=true`

如果服务未自动启动：

```bash
systemctl --user start finpulse-backend.service
```

## OKX 模拟盘交易状态

已完成并提交：

- `app/okx_trading.py`：OKX V5 签名、模拟盘 header、限价单、撤单、100 USDT 上限
- `/api/okx/status|instruments|account|orders|order|cancel`
- `web/src/components/OkxTradingDock.tsx`：OKX 面板
- 顶栏“交易”面板内可切换 `币安 / OKX`

当前：

```text
OKX_TRADING_ENABLED=1（模拟盘）
API Key/Secret/Passphrase 已在本机 .env
已成功读取模拟盘账户；账户已切换 acctLv=2
OKX_MAX_ORDER_USDT=0（100% 不设名义上限）
已实际提交并成交一笔 BTC-USDT-SWAP 模拟多单：
  311.29 张 / 30x cross / 名义约 147,524 USDT
  止损保护 live @ 47,233.3（ROE -10%）
  无止盈
无真实资金参与
```

模拟盘默认参数已写入 `.env.example`：

```dotenv
OKX_TRADING_ENABLED=0
OKX_TRADING_ENV=demo
OKX_API_KEY=
OKX_API_SECRET=
OKX_API_PASSPHRASE=
OKX_MAX_ORDER_USDT=100
OKX_DEFAULT_SPOT=BTC-USDT
OKX_DEFAULT_SWAP=BTC-USDT-SWAP
```

密钥只在本机 `.env`（已被 .gitignore 忽略）。下一步需要在 OKX 模拟盘切换到
合约/多币种保证金模式（acctLv>=2）后再测试下单。

## 测试状态

```text
后端：580 passed
前端静态：128 passed
生产构建：通过
```

## Windows 安装包

```text
win-build-50-1
Commit 2aaf4b3（不包含之后的 OKX 交易模块）
安装包：~/Downloads/FINPULSE-Setup-2.0.0-20261208-v2.exe
SHA256：23fd1bf0be44e3a3185602d44af4d978885a19afabaa7cf67a8c9e854f8d812f
```

注意：OKX 交易模块尚未重新打 Windows 包；需最终交付时重新构建。

## 重启后下一步

1. 确认服务 active、health 正常。
2. 在本机 `.env` 填入 OKX 模拟盘 Key/Secret/Passphrase，并设置：
   `OKX_TRADING_ENABLED=1`
3. 重启后端。
4. 验证 `/api/okx/account`、`/api/okx/orders`。
5. 用 `BTC-USDT-SWAP` 0.01 张限价单验证下单并立即撤单。
