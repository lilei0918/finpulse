# FINDINGS — 探测与实测结论

> 记录所有"需核实"项的实际结果。**以实测为准，与计划冲突时以此为准。**

探测日期：2026-11-25（北京时间 CST）
环境：NixOS 26.11, python 3.12 (uv venv), longbridge SDK 5.5.0

---

## 1. Binance（全部实测通过，无需 API Key）

### 1.1 WS 端点已拆分（2026-03 起）——重要！

Binance USDⓈ-M Futures 将 WS 拆成三个路由端点，**未带路由路径的旧连接只收 /public 数据**：

| 端点 | 内容 | 实测延迟 |
|---|---|---|
| `wss://fstream.binance.com/public/stream` | bookTicker, depth, trade | bookTicker 39ms |
| `wss://fstream.binance.com/market/stream` | markPrice, aggTrade, kline, ticker, forceOrder | markPrice@1s 101ms, aggTrade 42ms, forceOrder 31ms |
| `wss://fstream.binance.com/private/stream` | 用户数据 | 不使用 |

- 旧 `wss://fstream.binance.com/stream` 只推送 /public 流（实测 markPrice/aggTrade 在旧端点静默无数据）。
- **实现必须按流类型选择 /public 或 /market 端点。**

### 1.2 永续合约

- BTC/ETH 永续：`BTCUSDT` `ETHUSDT`（另有 USDC/USD1/U 计价变体）。价格精度 2。
- 交易中合约 956 个，其中永续 813 个（PERPETUAL 566 + TRADIFI_PERPETUAL 247）。

### 1.3 TradFi 永续（宏观代理，quality=proxy）

`TRADIFI_PERPETUAL` 共 247 个，underlyingType 分布：EQUITY 209、HK_EQUITY 15、KR_EQUITY 8、COMMODITY 8、PREMARKET 4、CN_EQUITY 2、FX 1。

指数/宏观相关候选（实测存在于合约列表）：

| 用途 | 合约 | 说明 |
|---|---|---|
| 标普500 代理 | `SPYUSDT` | 无直接 SPX 永续 |
| 纳指代理 | `QQQUSDT` `TQQQUSDT` `SQQQUSDT` | TQQQ/SQQQ 为 3x |
| 半导体 | `SMHUSDT` `SOXXUSDT` `SOXSUSDT` `NVDLUSDT` | |
| 黄金矿业 | `GDXUSDT` | 无直接黄金/GDX 以外的 GLD |
| 美债 3x | `TMFUSDT` `TBTUSDT` | |
| BTC ETF | `BITOUSDT` `IBITUSDT` | |
| 韩国指数 | `KODEX200USDT` | |
| 原油 | `CLUSDT` | |

**不可得**：VIX、美元指数 DXY、纳指/标普指数本尊（仅 ETF 代理）。SPX/NQ 关键词全表匹配仅有 SPYUSDT。

### 1.4 REST 接口（全部实测可用，无需签名）

| 接口 | 数据 | 备注 |
|---|---|---|
| `/fapi/v1/premiumIndex` | 标记价、指数价、资金费率、下次结算时间 | 轮询间隔 ≥3s |
| `/fapi/v1/fundingRate` | 资金费率历史 | |
| `/fapi/v1/openInterest` | 现时持仓量 | |
| `/futures/data/openInterestHist` | 持仓量历史 | period=5m |
| `/futures/data/globalLongShortAccountRatio` | 全网多空人数比 | **无需 API Key** |
| `/futures/data/topLongShortPositionRatio` | 大户持仓量比 | **无需 API Key** |
| `/futures/data/takerlongshortRatio` | taker 买卖量比 | **无需 API Key** |
| `/api/v3/ticker/price` `24hr` | 现货价格/24h涨跌 | 算基差用 |

- 限频：总体 2400/分钟、1200/分钟、300/秒（见 exchangeInfo）。
- `/futures/data/*` 历史上要求签名，**当前实测免签名可用**；若日后 4xx，需在请求带 `BINANCE_API_KEY`。

### 1.5 NixOS SSL 坑

系统 CA 库未配置时，`websockets` 连接 Binance 报 `SSLCertVerificationError: self-signed certificate in certificate chain`。
**解决：`ssl.create_default_context(cafile=certifi.where())` 传给 `websockets.connect(ssl=...)`。** httpx/REST 无此问题（自带 certifi）。

---

## 2. Longbridge（状态：待用户重新授权）

### 2.1 现状

- SDK：`pip install longbridge`（PyPI 包名，旧名 `longport` 已弃用），实测 5.5.0，纯 Python，**在 NixOS 上无需 nix-ld / LD_LIBRARY_PATH 即可 import**。
- 认证：API Key 模式 `Config.from_apikey(app_key, app_secret, access_token)`，或 OAuth（`OAuthBuilder(client_id).build(...)`，token 存 `~/.longbridge/openapi/tokens/<client_id>`）。
- 账户区域：**CN**（`openapi.longbridge.cn` 延迟 ~21ms；global ~199ms）。SDK 默认走 global，CN 账户需显式指定 `http_url/quote_ws_url/trade_ws_url` 或用 `LONGBRIDGE_REGION=cn`（Go 版有该环境变量，Python 版用三个 URL 环境变量）。
- 夜盘：`Config.from_apikey(..., enable_overnight=True)` —— 对应计划中的"夜盘参数"，已确认。

### 2.2 当前阻塞

- daA `config.json` 中的 access_token **已过期**（401003 token expired，global 与 CN 端点均如此）。
- CLI 的 OAuth token 被 revoke；尝试用 refresh_token 走 CN 端点刷新成功过一次，但 **refresh token 一次性**，未保存新 refresh_token，现已失效。
- **需要用户操作之一**：
  1. open.longbridge.com → 密钥管理 重新生成 Access Token（写入 `.env`）；或
  2. 终端 `longbridge auth login` 重新走 OAuth。

### 2.3 符号格式（来自 longbridge CLI 帮助，权威）

```
TSLA.US      美股
700.HK       港股
600519.SH    沪 A 股
000568.SZ    深 A 股
.VIX.US      美股指数（VIX）
BTCUSD.HAS   加密（Longbridge 自用后缀，多数账户不可用）
```

指数候选（待授权后实测）：`.IXIC.US` `.DJI.US` `.SPX.US` `.VIX.US`。
CLI 提供 `quote --format json` 可作机器可读探测工具。

---

## 3. 结论速查（目标品种 × 可得性）

| 品种 | 状态 | 来源 |
|---|---|---|
| BTC/ETH 永续、标记价、资金费率 | ✅ realtime | Binance WS/REST |
| 持仓量、多空比、爆仓流 | ✅ realtime | Binance REST + WS |
| 基差（永续标记−现货） | ✅ 派生 | Binance futures + spot |
| 标普500 | 🟡 proxy (SPYUSDT) | Binance TradFi |
| 纳指 | 🟡 proxy (QQQUSDT) | Binance TradFi |
| 半导体 | 🟡 proxy (SMHUSDT) | Binance TradFi |
| 黄金/美债/原油 | 🟡 proxy (GDX/TMF/CL) | Binance TradFi |
| VIX | ⏳ 待长桥 | 长桥 `.VIX.US`；否则 TradingView 小部件对照 |
| 美元指数 | ⏳ 待长桥 | 长桥或 UUP ETF；否则 TradingView |
| 美股个股 | ⏳ 待长桥授权 | 长桥 |
| A股 | ⏳ 待长桥授权 | 长桥 |

## 4. 后续阶段要验证的项

- 长桥指数完整符号与盘前/盘后/夜盘字段（`enable_overnight=True` 下 `overnight_quote`）。
- 长桥 A 股实时权限（账户是否开通）。
- TradingView 小部件在 Wayland chromium 下的行为。

---

## 5. 环境验证（2026-11-25）

- `nix develop` 可用：Python 3.12.16 · uv 0.13.9 · jq 1.8.2 · Chromium 158.0.8127.36。
- `pip install longbridge` (5.5.0) 为纯 Python，**NixOS 上无需 nix-ld / LD_LIBRARY_PATH 即可 import 并构造 Config**（只有在 401003 时才暴露 token 问题，非原生库问题）。
- WS 重连 / 重订阅：本地模拟服务端断开的集成测试通过（`tests/test_ws_reconnect.py`）。
- store 合并 / 新鲜度 / 基差 / 代理质量：单元测试通过（`tests/test_store.py`）。
- 安全扫描：`app/`、`scripts/` 无任何下单/撤单/划转调用；`.env` 未入库；后端仅绑 127.0.0.1。

## 6. 已知限制

- Longbridge 未授权期间，美股/A股面板显示"长桥未授权"，不参与新鲜度告警。
- 交易时段表未处理节假日（节假日会显示"延迟"而非"休市"，属诚实的降级）。
- `binance_spot` 现货 bookTicker 无 `E` 字段（现货流格式），故用 `aggTrade`/REST 取现货价。

