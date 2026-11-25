# FINDINGS — 探测与实测结论

> 记录所有"需核实"项的实际结果。**以实测为准，与计划冲突时以此为准。**

探测日期：2026-11-25（北京时间 CST）
环境：NixOS 26.11, python 3.12 (uv venv)

---

## 1. Binance（全部实测通过，无需 API Key）

### 1.1 WS 端点已拆分（2026-03 起）——重要！

Binance USDⓈ-M Futures 将 WS 拆成三个路由端点，**未带路由路径的旧连接只收 /public 数据**：

| 端点 | 内容 | 实测延迟 |
|---|---|---|
| `wss://fstream.binance.com/public/stream` | bookTicker, depth, trade | bookTicker 39ms |
| `wss://fstream.binance.com/market/stream` | markPrice, aggTrade, kline, ticker | markPrice@1s 101ms, aggTrade 42ms |
| `wss://fstream.binance.com/private/stream` | 用户数据 | 不使用 |

- 旧 `wss://fstream.binance.com/stream` 只推送 /public 流（实测 markPrice/aggTrade 在旧端点静默无数据）。
- **实现必须按流类型选择 /public 或 /market 端点。**

### 1.2 永续合约

- BTC/ETH 永续：`BTCUSDT` `ETHUSDT`（另有 USDC/USD1/U 计价变体）。价格精度 2。
- 交易中合约 956 个，其中永续 813 个（PERPETUAL + TRADIFI_PERPETUAL）。

### 1.3 REST 接口（全部实测可用，无需签名）

| 接口 | 数据 | 备注 |
|---|---|---|
| `/fapi/v1/premiumIndex` | 标记价、指数价、资金费率、下次结算时间 | 轮询间隔 ≥3s |
| `/fapi/v1/openInterest` | 现时持仓量 | |
| `/futures/data/openInterestHist` | 持仓量历史 | |
| `/futures/data/globalLongShortAccountRatio` | 全网多空人数比 | **无需 API Key** |
| `/futures/data/topLongShortPositionRatio` | 大户持仓量比 | **无需 API Key** |
| `/futures/data/takerlongshortRatio` | taker 买卖量比 | **无需 API Key** |
| `/api/v3/ticker/price` `24hr` | 现货价格/24h涨跌 | 算基差用 |

- 限频：总体 2400/分钟、1200/分钟、300/秒。
- `/futures/data/*` 当前实测免签名可用；若日后 4xx，需在请求带 `BINANCE_API_KEY`。

### 1.4 NixOS SSL 坑

系统 CA 库未配置时，`websockets` 连接 Binance 报 `SSLCertVerificationError: self-signed certificate in certificate chain`。
**解决：`ssl.create_default_context(cafile=certifi.where())` 传给 `websockets.connect(ssl=...)`。**

### 1.5 美股永续（TradFi EQUITY）

- `TRADIFI_PERPETUAL` 且 `underlyingType=EQUITY` 约 160 个，已精选 **96 个知名美股**写入 `config/us_perps.yaml`。
- 合约代码 `<TICKER>USDT`（如 `NVDAUSDT`），24/7 交易，公共行情无需 Key。
- 实时价格：`markPrice@1s` + `aggTrade`；24h 涨跌幅/成交额：批量 `/fapi/v1/ticker/24hr`（一次取全市场后过滤，避免逐标的请求）。
- 页面 `/futures` 仅展示：合约名 / 最新价 / 24h 涨跌幅，支持搜索与排序。

---

## 2. 富途 OpenAPI（已接入，Ed25519 AppKey 认证）

> 已按用户要求从长桥切换到富途。

### 2.1 接入方式

- 云端 REST：`https://webapi.futunn.com`
- 行情 WebSocket：`wss://webapi-quote.futunn.com/ws`（本项目改用 REST 批量快照轮询）
- 认证二选一：
  1. **OAuth 2.1 + PKCE**（推荐给第三方应用；浏览器授权一次，access 2h / refresh 14d）
  2. **传统 API Key（Ed25519 / RSA-SHA256）** —— 本项目采用，适合本机长期运行，无 token 过期
- 签名原文（5 段，`\n` 连接）：
  `{timestamp_ms}\n{HTTP_METHOD}\n{request_path}\n{query_string}\n{sha256(body).hexdigest()}`
  无 body 时第五段为空字符串；`Authorization = base64(Ed25519 签名)`，另带 `X-Api-Key` / `X-Timestamp` / `X-Nonce`。
- 凭据存放：`~/.config/tboard/futu_key.json`（600），**不入仓库 / 不放 env**（官方建议）。

### 2.2 行情接口

- 批量快照：`POST /api/v1.0/quote/snapshot`，body `{"code_list":["US.NVDA",...]}`，单次 ≤400 个。
- 历史 K 线：`GET /api/v1.0/quote/{symbol}/history-kline`（`ktype` 1=1m/6=5m/7=15m/9=60m/15=240m/2=日/3=周/4=月，`num`≤370/页）。分页优先用 `pagination.next_page_token`，否则用 `data.next_time`；NVDA 日线全历史实测 **7005 根（1999→2026）**。**必须用 `extended_time=0`**：`extended_time=1` 配合未来截止会返回大量 OHLC=None 的空分钟，前端会变成 0 值竖线；后端已过滤无效 K 线。
- 本项目 2.5s 轮询一次（≈24 次/分钟）；入口限频为 **100 次/分钟/类**，安全。
- 返回字段：`last_price`、`prev_close_price`、`pre_price`、`after_price`、`overnight_price`、
  `pre/after/overnight_change_rate`、`future_valid`、`future_position` 等。
- 返回 `ret_code=0` 但只返回部分 code 时，被丢弃的 code 即"代码非法或无行情权限"。

### 2.3 实测权限（2026-11-25，见 `scripts/probe_futu.py`）

| 市场 / 品种 | 结果 |
|---|---|
| 美股个股（NVDA/AAPL/…） | ✅ |
| 美股 ETF | ✅ SPY / QQQ / DIA / IWM / VIXY / UUP / SMH / GDX / TLT / IBIT / USO 全部可用 |
| 港股 | ✅ HK.00700、恒指 HK.800000 |
| A股（SH/SZ） | ❌ 0/4，无行情权限 |
| 美股指数 | ✅ `US..DJI` / `US..SPX` / `US..IXIC` / `US..VIX`（注意双点前缀） |
| 美元指数 | ✅ `FX.USDindex` |
| 美债收益率 | ✅ `US..TYX`（30Y）/ `US..TNX`（10Y），值为收益率×10；`BD.US30Y`/`BD.US10Y` 无权限 |
| Anthropic | ✅ `US.ANT` |
| 美股期货（US.ESmain 等） | ⚠️ `future-info` 有效，但快照 0/7 → **无期货行情权限** |

### 2.4 因此的映射（当前账户）

| 需求 | 当前实现 |
|---|---|
| VIX 恐慌指数 | ✅ `US..VIX`（真实指数） |
| 美元指数 | ✅ `FX.USDindex`（真实） |
| 标普500 / 纳指综合 / 道指 | ✅ `US..SPX` / `US..IXIC` / `US..DJI`（真实指数） |
| 30Y / 10Y 美债收益率 | ✅ `US..TYX` / `US..TNX`（×10，界面显示为 %） |
| Anthropic | ✅ `US.ANT` |
| 真·股指期货 | ⚠️ `US.ESmain/NQmain/YMmain/VXmain/GCmain` 代码有效，但无 CME 行情权限；页面用 ETF 代理 + TradingView 对照 |
| A股 | 面板保留，明确提示"无权限" |

> 开通权限后即可切真值：
> - 期货：期货账户 + CME Group LV2 + AppKey 期货授权 → 把 `config/sources.yaml` 的 symbol 改为 `US.ESmain` / `US.NQmain` / `US.YMmain` / `US.RTYmain`。
> - A股：AppKey/账户开通 A股 行情 → `SH.600519` / `SZ.000001` 直接出数。
> 改完重启即可，无需改代码。

### 2.5 符号格式

```
US.NVDA        美股
US.SPY         美股 ETF
US.ESmain      美股期货主连
HK.00700       港股
SH.600519      沪 A
SZ.000001      深 A
US.DJI         美股指数（本账户不支持）
```

---

## 3. 结论速查（目标品种 × 可得性）

| 品种 | 状态 | 来源 |
|---|---|---|
| BTC/ETH 永续、标记价、资金费率 | ✅ realtime | Binance WS/REST |
| 持仓量、多空比 | ✅ realtime | Binance REST |
| 基差（永续标记−现货） | ✅ 派生 | Binance futures + spot |
| 美股个股（Mag7 + AI 硬件） | ✅ realtime（含盘前/盘后/夜盘字段） | 富途 |
| VIX | 🟡 proxy (VIXY) | 富途 ETF |
| 美元指数 | 🟡 proxy (UUP) | 富途 ETF |
| 标普/纳指/道指/罗素 | 🟡 proxy (SPY/QQQ/DIA/IWM) | 富途 ETF |
| 股指期货 | 🟡 TradingView 对照 / 待权限 | TradingView；开通后 `US.ESmain` |
| A股 | ❌ 待权限 | 富途（需 AppKey/账户授权 A股） |

---

## 4. 后续阶段要验证的项

- 富途开通 A股 / CME 期货权限后，验证 `SH.600519`、`US.ESmain` 等实时报价与订阅额度。
- 富途 OAuth 方式（若改用）与 AppKey 方式的权限差异。
- TradingView 小部件在本机代理（Clash/Mihomo）下的稳定性。

## 5. 环境验证（2026-11-25）

- `nix develop` 可用：Python 3.12.16 · uv 0.13.9 · jq 1.8.2 · Chromium 158.0.8127.36。
- 富途签名库 `cryptography` 50.0.2；Ed25519 签名实测 `server-time` 200。
- WS 重连 / 重订阅：本地模拟服务端断开的集成测试通过（`tests/test_ws_reconnect.py`）。
- store 合并 / 新鲜度 / 基差 / 代理质量：单元测试通过（`tests/test_store.py`）。
- 安全扫描：`app/`、`scripts/` 无任何下单/撤单/划转调用；后端仅绑 127.0.0.1；富途私钥在 `~/.config/tboard`（600）。

## 6. 已知限制

- 富途 A股与美股期货当前无行情权限（代码已就绪，开通后改配置即可）。
- 美股指数官方不支持（VIX/标普/道指用 ETF 代理）。
- 交易时段表未处理节假日（节假日显示"延迟"而非"休市"）。
- `binance_spot` 现货 bookTicker 无 `E` 字段，故用 `aggTrade`/REST 取现货价。
