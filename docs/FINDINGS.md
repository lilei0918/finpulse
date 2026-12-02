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

---

## 7. 个股资讯整合（2026-11-26）

### 7.1 参考项目与共享归档

`trading-news-hub` 的 newsboard 数据层（`src/tnh/board/`）已在
`/run/media/lilei/DATATB/TradingNews/archive/` 写入 JSONL：

```
archive/YYYY-MM-DD.jsonl     每行 {v,kind,origin,seen_at,os,data}
kind = news | detail | board
```

- 只有 `kind=board` 是 RSS / 财联社资讯，字段：
  `data.{id,title,summary,url,source,source_id,category,lang,ts,tier,tickers,stocks,raw}`。
- 同一条 RSS 每次 5 分钟轮询都会重复追加，**必须按 `data.id` 去重**。
- 2026-11-16 ~ 11-25 的 10 个文件里，`board` 只出现在 11-24/25；
  去重后约 **593 条唯一资讯**，时间跨度约 11-19 ~ 11-25。
- 另外导入 newsboard 的两份历史缓存（只读、存在才导入）：
  - `~/.local/share/newsboard/news_cache.json`：**1105 条，2026-09-03 ~ 09-17**
  - `~/Documents/newsboard/data/news_cache.json`：**626 条，2026-10-20 ~ 11-01**
  - 合并去重后新增 **1731 条**，使本地库从约 740 条增至约 **2462 条**。
- 因此「近 200 天」是查询窗口；现有历史是**不连续**的 9 月 / 10 月 / 11 月几段，
  界面显示「有记录 N 天（跨度 M 天）」，不把空档算成覆盖。
- 归档原样保留 `raw`，单日文件可达 7 MB；Tboard 只提取索引字段，不复制 `raw` 进数据库。

### 7.2 实测可用的资讯源（2026-11-26）

| 源 | 类型 | 实测 |
|---|---|---|
| 财联社电报 | 签名接口 `www.cls.cn/v1/roll/get_roll_list` | HTTP 200，30 条/次 |
| Bloomberg Markets | RSS | HTTP 200，XML |
| CNBC Finance | RSS | HTTP 200，XML |
| Seeking Alpha | RSS | HTTP 200，XML |
| Benzinga | RSS | HTTP 200，XML |
| CoinDesk | RSS | HTTP 200，XML |
| CoinTelegraph | RSS | HTTP 200，XML |

- 与 newsboard 默认启用的 7 个源一致（Guardian/FXStreet/Investing/decrypt 等已禁用）。
- 轮询间隔默认 **120 秒**；仅 GET，无任何写交易接口。

### 7.3 本地库

- 路径：`/run/media/lilei/DATATB/TradingNews/tboard_news.db`（SQLite）。
- 数据盘为 `ntfs3`；实测可创建/写入 SQLite。为避免 NTFS 上 WAL 的兼容风险，
  使用 `journal_mode=DELETE` + `busy_timeout=10000`。
- 表：
  - `news(id PK, title, summary, url, source, source_id, category, lang, tier, published_at, fetched_at)`
  - `news_symbols(news_id, symbol, in_title, PK(news_id,symbol))`
  - `meta(k,v)` 保存归档文件 mtime/size 与匹配器版本，实现增量导入。
- 保留 400 天；查询默认近 200 天；单次最多 500 条。
- 查询同时返回 `active_days`（有记录的自然日数）与 `span_days`（首尾跨度），
  避免把中间空档误报为“已覆盖”。
- 启动时导入归档（`asyncio.to_thread`，不阻塞事件循环），随后启动后台轮询。

### 7.4 代码识别（precision first）

- ticker：区分大小写的完整大写单词（`NVDA` / `$NVDA`），避免 `V` / `ARM` / `COIN`
  这类短代码在普通英文里误报。
- 中文名：子串匹配（英伟达、台积电……来自 `config/us_perps.yaml`）。
- 英文公司名：单词边界、忽略大小写（`nvidia` 不命中 `nvidiax`）。
- 已移除 `visa` 这种普通词别名，只保留 `visa inc/stock/shares/earnings/payments`。
- 查询排序：`in_title DESC, published_at DESC` —— 标题直接命中该股的排在
  「正文顺带提到」的前面。

### 7.5 修复的 RSS 时间 bug

RSS 常见：`Wed, 25 Nov 2026 18:23:07 -0500`。
之前只用 `strptime("%Z")`，数字时区解析失败，导致所有实时条目回退为抓取时间
（列表里全部显示「刚刚」）。改用 `email.utils.parsedate_to_datetime` 后，
`+0000` / `-0500` / `GMT` 都能正确解析；重复抓取会更新已有行的 `published_at`。

### 7.6 验证

- 单元测试：符号匹配（含 Visa 误报）、ticker 归一化、去重、200/400 天窗口、
  归档增量导入、标题命中优先、RFC822 时间解析。
- 接口：`/api/news?symbol=US.NVDA&days=200` 返回 `total=131`（NVDA，含 9/10/11 月缓存），
  `active_days=10`、`span_days=73`；`NVDAUSDT.PERP` 可归一化；`BTCUSDT` 返回 400（非个股）。
- 页面：无头 Chromium 实测 K 线 + 右侧资讯分栏；BTC 卡片自动隐藏资讯栏并让图表全宽。

---

## 8. 搜索与自选（2026-11-26）

### 8.1 币安官方搜索

`GET https://fapi.binance.com/fapi/v1/exchangeInfo`（免签名）实测：

| 类型 | 数量 |
|---|---:|
| 全部合约 | 956 |
| `TRADIFI_PERPETUAL` + `TRADING` + `USDT` | **245**（美股 208 / 港股 15 / 商品 8 / 韩股 8 / 盘前 3 / A股 2 / FX 1） |
| `PERPETUAL` + `COIN` + `TRADING` + `USDT` | **519** |
| 搜索总池 | **764** |

- 搜索按 `baseAsset`（ticker）、中文名、合约代码匹配；`SEC` 类型在结果里标记
  「美股永续 / 港股永续 / 商品永续 / 加密永续 / 盘前永续」。
- 中文名来自 `config/us_perps.yaml` + 用户自选文件 + 常见加密名表；其余显示 ticker。
- `exchangeInfo` 在进程内缓存 1 小时。

### 8.2 富途官方搜索

OpenD 文档里的 `get_search_quote` 对应网页 REST：

```text
GET /api/v1.0/quote/search-quote?keyword=AAPL&num=30&max_count=30
```

- 用现有 Ed25519 AppKey 的 `headers("GET", path, query=...)` 签名即可。
- 实测返回 `data.items[]`：`code/market/name/sc_name/sec_type/stock_id/...`。
- 过滤 `market=US` + `sec_type in (STOCK, ETF)`；中文名用 `sc_name`。
- 官方限制 **10 次 / 30 秒**；后端缓存 60 秒，并限制最小间隔 3 秒。
- 路径不是 `/api/v1.0/quote/search`（404），也不是 `/quote/get-search-quote`（404）。

### 8.3 自选持久化与动态订阅

- 文件：`~/.config/tboard/watchlist.json`（600），结构见 `app/watchlist.py`：
  - `binance` / `futu`：新建 `*.WATCH` 展示项；
  - `refs`：引用内置看板 key（如 `NVDAUSDT.PERP`、`BTCUSDT.PERP`、`SPY.US`），不重复订阅；
  - `order`：自选区显示顺序（跨来源）。
- 添加/移除立即生效，**不重启**：
  - 币安 TradFi：`BinanceFapiSource.add_item()` 更新 `by_symbol` + `trade_symbols`，
    调用 `BinanceWSConnection.update_streams()` 重连并重订阅，再补拉一次 24h。
  - 币安加密：加入 `binance_futures` 源；`trade_symbols` 已包含全部自选加密，
    用 `aggTrade` 实时更新，资金费率仍由 `premiumIndex` 轮询。
  - 富途：`FutuSource.add_item()` 把代码加进 `by_symbol`，下一轮 `/quote/snapshot` 自动带上。
- 内置标的加入自选只写 `refs` + `order`，不创建重复展示项；删除引用只移出自选分组。
- meta 变更后 WebSocket 主动广播 `meta` + `snapshot`，前端无需刷新。
- 添加美股/港股/A股时 `news.symbols.register_alias()` 注册中英文名，并
  `NewsStore.reindex_symbols()` 重建本地资讯索引；加密不参与个股资讯。

### 8.4 币安现货域名切换

当前代理节点对 `api.binance.com` 会 TLS EOF，但公共行情域名正常：

```text
SPOT_REST = https://data-api.binance.vision
WS_SPOT   = wss://data-stream.binance.vision/stream
```

- 现货源只用于 BTC/ETH 基差（隐藏项），切换后状态条不再显示半红。
- `fapi.binance.com`、`data-api.binance.vision` 在当前节点均实测 200。

### 8.5 代理节点注意

- 美国节点访问 Binance 会返回 **HTTP 451 restricted location**；
  搜索无币安结果时优先换日本/新加坡/香港节点。
- 富途/Cloudflare 对部分出口偶发 **522**，重试或换节点即可；后端会继续轮询恢复。

### 8.6 页面收敛与自选排序（2026-11-26）

- 移除页面上的「币安美股永续」96 卡片区；只保留「自选」+「富途美股」。
  96 个内置标的仍在 `AppConfig.items` 中，供搜索结果引用，不会重复订阅。
- 自选排序：
  - 币安（TradFi / 加密）：`extra.turnover`（24h `quoteVolume`）；
  - 富途：快照 `turnover`；
  - 前端每 **10 秒**按 `turnover DESC` 重排一次，避免 2.5 秒刷新时卡片持续跳动；
  - 卡片底部统一显示 `成交额 $x`，富途追加盘前/盘后，加密追加资金费率。
- 顶部涨跌家数改为统计自选列表。
- 搜索框保留；移除旧的「成交额/涨跌幅/价格/名称」排序 tab。
- 自选改为**按类型分组**，组内按成交额倒序，共 8 组：
  `加密货币·主流 / 加密货币·Meme / 美股·杠杆ETF / 美股·个股/ETF / 港股 / A股 / 商品 / 其他市场（盘前/韩国）`。
- 为了一页显示，分类改为顶部紧凑标签 + 单一卡片网格（点击标签可筛选）；卡片约 88px 高、156px 宽。
- 实测 1680×1000 内 56 张卡片 `scrollHeight == clientHeight`，无右侧滚动条。
- 富途现货区隐藏，页面只显示永续自选。
- 中文名称 `11.5px/600` 突出显示；地区标签着色：美股青、港股紫、A股橙、韩国蓝、商品金、盘前橙红、加密黄。
- 新增 Meme 组（官方合约代码）：
  `1000PEPE / 1000BONK / DOGE / WIF / FARTCOIN / PENGU / 1000FLOKI / SPX(SPX6900) / PUMP / BRETT / MEW`。
  其中 1000 前缀是 Binance 的实际 1000 倍面值合约。
- 自选卡片显示完整合约代码（`BTCUSDT` / `ETHUSDT` / `NVDAUSDT`）；
  K 线工具栏新增「币安交易 ↗」直达 `https://www.binance.com/zh-CN/futures/<SYMBOL>`，
  富途标的隐藏该链接。
- 自选卡片增加地区/类型标签（`美股/韩国/美国/港股/A股/商品/盘前/加密`）；
  例如 `SKHYNIXUSDT`=SK海力士（韩国），`SKHYUSDT`=SK海力士（美国）。

### 8.8 顶栏交易时区时钟（2026-11-26）

- 顶栏增加 `本地 / 美东 / 伦敦 / 东京 / 香港` 五个时钟。
- 统一用 `Intl.DateTimeFormat` + IANA 时区（`America/New_York`、`Europe/London`、
  `Asia/Tokyo`、`Asia/Hong_Kong`）换算，自动处理夏令时。
- 每秒刷新；本地时钟用浏览器系统时区。
- 视觉：独立胶囊背景 + `14.5px/600` 等宽数字，本地时间黄色强调。
- 删除自选后右上角 toast「已移除自选：…」，避免误以为没生效。
- 响应式：<1280px 缩小字号，<980px 隐藏东京/香港，避免挤压源状态。
- 实测 12:35 CST 对应：美东 23:35（前一日）、伦敦 04:35、东京 13:35、香港 12:35。

### 8.7 个股提醒与富途时段（2026-11-26）

- **提醒类型**（K 线工具栏「🔔 提醒」）：
  - 价格 ≥ / ≤ 阈值；
  - N 分钟（2/5/15/30/60）涨跌幅 ≥ / ≤ 阈值。
- 前端实现，保存在 `localStorage: tboard_alerts_v1`；页面需运行。
- 触发：右上角 toast +（授权后）浏览器 Notification；一次性，可重新启用。
- **K 线叠加**：`series.createPriceLine()` 为当前标的的价格提醒画水平线：
  - 启用中：黄色虚线，价格轴标签「提醒 ≥/≤」；
  - 已触发：灰色点线，标签「已触发 ≥/≤」；
  - 创建/删除/重新启用/触发后即时刷新；涨跌幅提醒不画价格线。
- 区间涨跌幅：
  - 页面每次 snapshot 记录价格，保留 65 分钟；
  - 创建提醒时额外拉 `/api/klines` 或 `/api/futu-klines` 的 1m K 线 75 根补基准；
  - 用「窗口起点到当前」的百分比计算，页面刚打开也能立即判断 2m/5m。
- 无头 Chrome（CDP）实测：创建 `BTCUSDT ≥ 60,936.90` 后下一轮 snapshot 触发，
  toast 与 localStorage 正常；2m/5m 计算返回百分比。
- **富途时段**：`session_for` 改为完全按系统时间换算美东：
  04:00–09:30 盘前、09:30–16:00 盘中、16:00–20:00 盘后、20:00–04:00 夜盘、周末休市。
  不再因为缺少 `pre_price/after_price/overnight_price` 而回退为 `closed`。
  实测 2026-11-26 12:20 CST（23:20 ET）显示「夜盘」。

### 8.9 右侧资讯栏、主题与 K 线默认值（2026-11-26）

- 主页面改为左右布局：左侧卡片网格，右侧固定资讯栏（约 `400px`，接近 3 个卡片列）。
- K 线弹窗只覆盖左侧区域（`right: calc(var(--news-w) + 12px)`），右侧资讯栏保持可见；
  点击卡片时同时加载该股资讯，关闭 K 线后资讯保留。
- 默认资讯：优先自动选 `NVDAUSDT`，否则选第一只有个股资讯的标的；未选中显示提示。
- 默认 K 线：周期 **3m**，所有 MA 关闭；Futu 无 3m 合约时自动请求 5m。
- 主题：`<html data-theme="light">` + CSS 变量；右上角 ☀️/🌙 切换，
  保存到 `localStorage: tboard_theme`；图表颜色随主题重设。
- 布局实测：1680×1000 下 56 张卡片 + 400px 资讯栏，`scrollHeight == clientHeight`，无页面滚动条。
  卡片约 149×75px，12.5px 中文名 / 16px 价格。
- 浅色主题滚动条单独调成 `#c3ccd8`，避免右侧出现黑条。

---

## 9. React v2 前端（2026-11-26）

### 9.1 架构

Windows 参考项目 `/run/media/lilei/DATATB/Tboard` 是 **Electron 38 + React 19 + TS + Vite + Zustand + Lightweight Charts**。
本机没有 Rust/cargo，且已有 FastAPI 数据层，因此 v2 采用：

```text
web/        React 19 + TypeScript + Vite + Zustand + Lightweight Charts
FastAPI     /ws + /api/* + 托管 web/dist
systemd     finpulse-backend + finpulse-window（Electron 独立窗口）
```

- `/`：新版 React 页面；`/classic`：旧原生页面回退。
- `web/dist` 被 gitignore；重新 clone 后需 `pnpm build`。
- 数据层**不直连 Binance**：统一消费后端 `/ws` meta + snapshot，K 线/资讯/搜索/自选走 `/api/*`。
- 这样保留 Futu、资讯 SQLite、自选动态订阅，不重复实现行情协议。

### 9.2 已迁移功能

- 顶部：连接状态、本地/美东/UTC 时钟、dark/light。
- Radar 条：涨跌分布、24h 成交额、平均涨跌、领涨/领跌、行情覆盖。
- 自选/富途美股 tab；分类 chips；官方搜索添加/移除；拖拽排序（PUT `/api/watchlist/order`）。
- 左侧 1/2 宽度：上下两个 K 线（各自 3m、无 MA）；右侧 1/2 宽度：自选卡片网格。资讯栏已从 v2 移除。
- 顶部时钟只保留本地 / 美东 / UTC。
- 提醒：价格/区间涨跌幅、K 线价格线、弹窗/浏览器通知、localStorage。
- 旧版的实时行情、提醒、主题、设置入口均保留；新增 React 组件化便于后续维护。

### 9.3 构建与启动（当前方案）

```bash
cd ~/Documents/finpulse/web
pnpm install
pnpm build

systemctl --user restart finpulse-backend.service
systemctl --user start finpulse-window.service
```

- FastAPI 自动托管 `web/dist`；`finpulse-window` 启动 Electron 独立窗口加载 `http://127.0.0.1:8765/`。
- 手动打开：`cd web && pnpm desktop`（`electron --no-sandbox electron/main.cjs`）。
- 开机自启仍由 systemd linger + 两个用户服务负责。
- 开发：`pnpm dev`（5173，代理 `/api`、`/ws` 到 8765）。
- 若后续要 AppImage/deb：Tauri 2 需安装 Rust 并把 Python 后端作为 sidecar；Electron 可直接复用参考项目 electron-builder 配置。当前选择 systemd + Electron，不生成安装包。

### 9.4 默认浅色、右栏填满与分类色（2026-11-26）

- 默认主题为 **light**：`web/index.html` 初始 `data-theme="light"`，存储键 `tboard_theme_v2` 仅在值为 `dark` 时切深色。
- 图表配色不再读运行时 CSS 变量，改为 `Chart.tsx` 内 `palette(theme)` 固定浅/深色值，避免图表创建早于主题变量应用时仍显示深色背景。
- 右栏 `.watch-scroll` 使用 `overflow: hidden`；当时 `.grid` 高度 100%、`grid-auto-rows: minmax(0, 1fr)`，卡片随可用高度拉伸（该纵向拉伸布局已在 9.6 改为方形自适应）。
- 分类色通过卡片 `data-group` 的左侧 3px 色条区分：
  `加密货币·主流` 金黄、`加密货币·Meme` 橙、`美股·杠杆ETF` 绿、`美股·个股/ETF` 蓝、`港股` 紫、`A股` 橙黄、`商品` 黄、`其他市场` 灰。
- 实测（1680×1050，55 个自选）：`watchClientHeight == watchScrollHeight == 717`，`scrollable=false`；卡片约 129.7×65.1px，6 列 × 10 行铺满。

### 9.5 界面恢复、币安状态、价格闪烁与离线灰化（2026-11-26）

- 界面设置保存在 `localStorage: tboard_ui_v1`：`chartTop`、`chartBottom`、`intervalTop`、`intervalBottom`、`activeSlot`、`tab`、`category`。
  刷新或重启 Electron 后恢复上次两张 K 线的合约、同步后的周期、当前选中图表、tab 与分类筛选。
- `ChartPanel` 的周期改为受控状态，由 App 持久化；首次默认 3m，切换合约不再强制重置 3m。
- 顶栏新增币安三路数据源状态：`binance_futures`（永续）、`binance_spot`（现货）、`binance_us_perps`（美股），显示 `N/3`。
- 自选卡片监听价格变化：上涨红闪、下跌绿闪（700ms）；使用递增 key 重启 CSS 动画。
- 离线判定：WebSocket 断开、tick 缺失、`tick.stale`、对应 `tick.source` 数据源断开或价格为 null。离线卡片整体 `opacity .52 + grayscale .72`，价格转灰并显示「离线」。
- 实测：停止后端后 55 张卡片全部灰化、币安状态显示「离线」；后端恢复后自动重连并恢复正常。价格闪烁通过 CDP 轮询捕获到 `flash-up` 与 `flash-down`。

### 9.6 方形自选卡片与提醒管理（2026-11-26）

- 自选卡片改为**正方形**，不再用 `grid-auto-rows: 1fr` 纵向拉伸填满高度。
- `squareGrid(width, height, count)` 枚举列数，取 `min(列宽, 行高, 150)` 最大的方案；卡片最小 38px，间距 6px。
  数量少时正常方形（最多 150px），数量过多时自动缩小，始终保持方阵且 `overflow: hidden` 无下拉条。
- 实测（1680×1050，55 个自选）：95×95px，8 列 × 7 行，`scrollHeight == clientHeight`；
  1200×800 时 69×69px，7 列；筛选后只剩 4 个时 150×150px，单行不拉伸。
- 小方块启用紧凑模式：隐藏中文名、成交额、分类标签和拖动把手，只保留代码、价格、涨跌幅；更小时进一步缩小字号。
- 顶栏新增铃铛按钮（带总数徽标）管理全部提醒：统一查看、单条暂停/启用/删除、全部暂停/全部启用。
- 提醒仍为前端监控，只有 Tboard 窗口打开时才检测触发。
- `finpulse-window.service` 增加 `TimeoutStopSec=5`，并给 Electron 增加 SIGTERM/SIGINT 退出处理，避免重启窗口时卡在 `stop-sigterm`。

### 9.7 后端提醒、联动、分组、性能与窗口记忆（2026-11-26）

- 后端新增 `app/alerts.py`：`~/.config/tboard/alerts.json`（600）保存 alerts + events，每秒检查快照。
  - 价格提醒按穿越触发；区间涨跌幅使用后端滚动价格历史。
  - 支持 `repeat` + `cooldownSec`，默认触发一次后暂停；触发写入最近 200 条事件。
  - `/api/alerts` 提供 GET/POST/PATCH/DELETE + `/api/alerts/bulk`；触发通过 WebSocket `type=alert` 广播。
- 前端提醒改为后端存储：`/api/alerts` 加载，旧 `localStorage: tboard_alerts_v1` 首次自动迁移。
  顶栏铃铛管理全部提醒；窗口打开时播 WebAudio 提示音、弹 toast 和系统通知。
- 快照新增 `data_status`：`live` / `delayed` / `source_offline` / `no_data` / `closed`。
  卡片仅在数据源断开/无数据/WS 断开时灰化；延迟为黄色状态点；休市轻微变淡。
- 双 K 线联动曾用 `chartSync.ts` 同步十字光标和可见范围，后续按用户要求移除；现在只同步周期，十字光标/缩放独立。
- K 线右键快速提醒：`ChartPanel` 监听 host `contextmenu`，用 `series.coordinateToPrice()` 取价格，打开 AlertModal 并预填方向和价格。
- 自选分组：`localStorage: tboard_groups_v1` 保存 groups/assignments/collapsed/pinned/groupView。
  分组视图按组渲染 header + 方阵；支持折叠、置顶、批量选择、移动、取消置顶、批量删除。
  分组 manager 支持新建/重命名/删除（删除后回默认组）。
- 卡片尺寸偏好：自动/小/中/大，对应最大 150/100/130/170；仍按可用宽高自适应，不出现下拉条。
- 性能：快照 UI 更新节流 500ms；价格闪烁改为 DOM class + `offsetWidth` 重启动画，不再产生 React state 更新；Card 使用 memo，按价格/状态/尺寸等字段比较；每卡不再单独订阅 sources。
- Electron 窗口状态：`userData/tboard-window.json` 保存 x/y/width/height/maximized；启动时校验窗口仍在可见显示器范围。
- `backgroundThrottling` 恢复默认，窗口隐藏时降低渲染开销。

### 9.8 双图周期联动与紧凑卡片中文名（2026-11-26）

- `App` 的 `changeInterval()` 同时写入 `intervalTop` / `intervalBottom`，两张 K 线任一张切换周期，另一张同步到同一周期。
- 启动时下方图也使用保存的上方图周期，避免旧配置出现上下不一致。
- 紧凑卡片不再隐藏中文简介：`.card.compact .name` 显示 10.5px 单行省略；tiny 模式 9.5px。
- 实测 91×91 卡片仍能容纳「代码 / 中文名 / 价格 / 涨跌幅」，无溢出。

### 9.9 K 线限频备用源与取消双图联动（2026-11-26）

- 确认 `upstream: HTTPStatusError` 根因是 Binance `fapi` 返回 418：`Way too many requests; IP banned until ...`。
- `/api/klines` 现在：
  - 解析 418 的 `banned until`，限频期内跳过 `fapi`；
  - 30 秒缓存，限频期最多使用 15 分钟旧缓存；
  - 加密永续回退 `data-api.binance.vision` 现货 K 线；
  - 美股/港股/A股/韩国等 TradFi 永续回退富途对应正股/ETF（`US.SQQQ`、`HK.00700`、`KR.000660` 等）；
  - 响应头 `X-Tboard-Kline-Source` 标记 `binance` / `binance-spot` / `futu:...`，前端工具栏显示「现货备用」/「富途 US.SQQQ」。
- 错误信息改为中文并带预计恢复时间，不再直接暴露 `HTTPStatusError`。
- 移除双 K 线十字光标/时间范围联动与 `chartSync.ts`；保留周期联动。
- 实测 Binance 被限频时 BTC 3m 使用现货备用，SQQQ 3m 使用富途 `US.SQQQ`，图表正常显示。
- Binance 合约源与 `exchangeInfo` 搜索增加 418 退避：解析 `banned until`，在封禁期内每 30 秒检查一次而不是继续高频请求，避免封禁时间被不断延长。

### 9.10 右侧实时资讯：1ms.news + EquationNews（2026-11-27）

- 新增 `app/live_news.py`，后端统一接入两个 WebSocket 来源，浏览器只连本机 `/ws`。
- 1ms.news：
  - Key 从 `~/.config/finpulse/1ms_key`（600；旧 tboard 路径兼容）读取，也支持 `FINPULSE_1MS_KEY`（旧 `TBOARD_1MS_KEY`）/ `ONE_MS_API_KEY`；不会下发前端。
  - REST 预加载 80 条；WS `wss://api.1ms.news/v1/ws`，服务器推 `type=news`。
  - 断线重连带 `since_id` 补漏；`~/.config/tboard/1ms_last_id` 保存最后 id。
  - SSL 使用 certifi CA，解决 NixOS 下 `CERTIFICATE_VERIFY_FAILED`。
- EquationNews：
  - `https://api.eqn.news/public/v1/news?limit=50` 预加载，`wss://api.eqn.news/public/ws` 推送主频道。
  - 无 Key；每 30 秒发纯文本 `ping`，断线 1/2/4…30 秒指数退避。
  - WS 帧字段 `source_name/news_title/coins_included/url/timestamp` 转为统一结构。
- 1ms REST/WS 的 `ts` 字段可能缺省，实际 REST 只有 ISO `time`；`_compact` 增加 ISO 时间解析，否则所有 1ms 消息会因 `ts=0` 被排到列表底部（表现为“只看到 EQN”）。
- 前端 store 新增 `news1ms`、`newsEqn` 和各自连接状态；`LiveNews.tsx` 合并按 `ts` 倒序。
- 右侧布局：`.watch-body` 内自选网格 + `.live-news`（`clamp(225px, 17.8vw, 280px)`，约三个卡片宽）。
- 来源标签 `1MS` / `EQN`，连接状态 `1ms` / `EQN` 独立显示；支持全部/利多/利空筛选。
- 调试接口 `/api/live-news` 返回两个来源状态与合并列表。

### 9.11 右侧资讯栏不可见：Electron 旧 index 缓存（2026-11-27）

- 实际 Electron 页面仍是旧布局且没有 `.live-news`，原因不是接口，而是 `index.html` 被 Chromium 缓存，未请求新 JS。
- `/` 改为返回 `Cache-Control: no-store, no-cache, must-revalidate` + `Pragma: no-cache`。
- Electron 每次启动用 `?v=<timestamp>` 加载页面，强制重新取 index；哈希资源仍可正常缓存。
- 实测实际 Electron（1421×1036）：实时资讯栏宽 177.6px，130 条消息，`1ms`/`EQN` 均在线，自选 7 列 75×75 方形无滚动条。

### 9.12 Telegram 全量资讯推送（2026-11-27）

- Bot Token 与 Chat ID 保存在 `~/.config/tboard/telegram_bot_token`、`~/.config/tboard/telegram_chat_id`（600）。
- `app/telegram.py` 监听 `news_1ms` / `news_eqn` 广播，两个来源全部新消息入队发送。
- 预加载历史使用 `broadcast=False`，不会重复推送。
- 发送队列串行，间隔 1.1s/条；按 `provider:id` 去重；纯文本发送，不主动缩短字段。
- 429 时按 Telegram `retry_after` 等待后重试。
- 消息内容补齐：1ms 增加完整 `original`；若 WS 精简消息没有 `original`，发送前调用 `/v1/news/{id}` 补全。
- EQN AI 摘要合并全部 summary points + 全部 overview 段落。
- 1ms 消息附事件渠道/报道数、`https://1ms.news/events/{event.id}` 聚合页链接和原消息链接。
- Telegram 单条上限 4096；`split_text()` 在 3800 字符处按换行/空格切分，连续发送，内容不截断。
- 测试接口：`POST /api/telegram/test`。

### 9.13 补齐 EquationNews 非主频道消息（2026-11-27）

- 用户反馈 `pricechange` 的 AKEUSDT / BULLAUSDT 消息没有出现在 Tboard/Telegram。
- 根因：EquationNews WebSocket 只推主频道，官方文档明确不含交易所公告和行情监控。
- `EqnNews` 增加 REST 轮询任务：`GET /public/v1/news?channel=all&limit=50`，每 2 秒一次；新消息按 `no`/标题时间桶去重后广播 `news_eqn`。
- 预加载使用 `broadcast=False`，轮询首次不会重复发送历史；之后的新价格异动会同时进入 Tboard 和 Telegram。
- 已手动补发用户指出的 `eqn:17623`、`eqn:17624` 两条测试消息。

### 9.14 界面字体与字号设置（2026-11-27）

- `tboard_ui_v1` 新增 `fontFamily` / `fontScale`：
  - `fontFamily`: `wenkai` / `system` / `sans`
  - `fontScale`: `0.9` / `1` / `1.12` / `1.25`
- 默认 `wenkai`，CSS 字体族优先 `LXGW WenKai Screen`、`LXGW WenKai`（GitHub: lxgw/LxgwWenKai），未安装时回退 Noto/系统。
- 全部 97 处 `font-size: Xpx` 改为 `calc(Xpx * var(--font-scale))`，字号设置同时作用于顶栏、卡片、资讯、弹窗等界面文字。
- K 线 `layout.fontFamily` / `layout.fontSize` 同步 CSS 变量；App 修改字体时派发 `tboard-font` 事件，图表即时 applyOptions。
- `index.html` 在首屏前读取 localStorage，减少字体/字号闪烁。

### 9.15 K 线十字光标信息与均线/对数坐标（2026-11-27）

- `ChartPanel` 订阅 `subscribeCrosshairMove`：
  - 光标移动只在 K 线 time 变化时更新 React state，避免高频重绘。
  - 左上方 `.chart-ohlc` 显示：时间、开/高/低/收、较前收涨跌幅、实体涨跌幅、振幅、成交量。
  - 光标移出图表后回退显示最新 K 线；实时 tick 会同步更新最新 K 线信息。
- 新增 MA5/MA10/MA20/MA60 线，默认关闭，工具栏第二行可独立开关；颜色分别为金/蓝/紫/绿。
- MA 在历史数据加载后计算，tick 更新时重算当前序列。
- 新增「对数」坐标按钮，通过 `priceScale("right").mode = PriceScaleMode.Logarithmic` 切换。
- `.chart-ohlc` 使用半透明背景、等宽字体、`pointer-events:none`，不阻挡图表鼠标操作。
- 实测 1421 窗口光标信息显示正常，MA5/对数开关可同时启用。

### 9.16 TradingView 风格字体与主自选占满（2026-11-27）

- 默认字体从霞鹜文楷改为专业组合：`Inter` + `Noto Sans CJK SC`，接近 TradingView；霞鹜文楷保留为可选。
- 字重层级统一：正文 400、控件 500、标题/代码 600、品牌/强强调 700；移除 650/800 等非标准层级。
- 数字区域使用 `font-variant-numeric: tabular-nums`，价格、涨跌幅、OHLC、时钟对齐更稳定。
- `fillWatch = tab=watch && category=全部 && query为空 && groupView=false` 时 `maxSize=Infinity`，主自选网格按剩余宽高尽量放大方块并铺满。
- 分类筛选、搜索、富途 tab、自定义分组视图仍用 `CARD_MAX[cardSize]`，保持不强制占满。

### 9.17 NVIDIA render-node 导致 Tboard 只剩外框（2026-11-28）

- 现象：systemd 启动的 Electron 窗口只显示外框，内部页面空白；同一构建手动启动并用 CDP 截图时有内容。
- 实测 `--render-node-override=/dev/dri/renderD128`（NVIDIA）在 Niri/Wayland 下出现合成层空白；移除该参数回退核显后窗口正常显示。
- `scripts/open-window.sh` 默认改为 `FINPULSE_GPU=igpu`；独显低 CPU 模式保留为显式 `FINPULSE_GPU=nvidia` 选项（旧 `TBOARD_GPU` 仍兼容）。
- 当前实际服务进程命令行不再带 `--render-node-override`，截图确认 K 线、列表和资讯均正常渲染。

### 9.18 右侧 tab 重组（2026-11-28）

- 顶部工具栏的 `自选永续 / 其他自选 / TradFi / 富途美股` + 行业 chips 全部移到右侧 `watch-head` / `watch-cats`，位于 `列表 / 管理分组 / 批量` 上方。
- `watch` tab 改名为「收藏」，仅默认分组；原 `other` 改成「全部」，数据改为整个 `watchKeys`，并按全部自定义/分类分组展示。
- `Tab` 类型改为 `watch | all | tradfi | futu`；旧 localStorage 的 `other` 自动迁移到 `all`。
- 保留细分 chips：全部细分 / 加密货币·主流 / Meme / 美股杠杆 ETF / 美股个股 / 港股 / A股 / 商品 / 其他市场。
- 顶部工具栏只保留「自选行情」标题、过滤、搜索、设置。

### 9.19 全部标的视图与收藏去细分（2026-11-28）

- 「收藏」tab 移除分类 chips 和分组标题，只保留一个扁平收藏列表；`GroupedList` 增加 `hideSectionHeaders` 与 `watchSet`，非自选标的不显示星标/移除。
- 「全部」tab 改为 `Object.keys(meta.items)` 去掉 hidden 项，当前实测 314 个标的，覆盖加密、TradFi、富途、指数/外汇。
- 「全部」按 `allCategoryFor()` 分为：加密货币 / 美股 / 港股 / A股 / 韩国 / 盘前 / 商品 / 指数/外汇，无「其他」分组。
- TradFi 目录重命名为「TradFi」，富途美股重命名为「富途」。
- 实测：收藏 6 条扁平列表；全部 314 条，Futu `US.*` 与 TradFi `*USDT.PERP` 均存在；所有分区标题无「其他」。

### 9.20 四 K 线 + 右侧资讯布局（2026-11-28）

- 主区域改为 2×2 四 K 线网格，右侧固定宽度 `clamp(380px,29vw,440px)`。
- 默认四图：`BTCUSDT.PERP`、`ANTUSDT.WATCH`、`NVDAUSDT.PERP`、`XAUUSDT.PERP`，默认周期 `1m`；写入 `chartKeys/chartInterval/activeChart`。
- 四图共享周期状态；点任一张切换周期，四张同步。
- 右侧自选在资讯上方；资讯高度 `flex:0 0 48%`，约为此前全高资讯的一半。
- 移除富途 tab、富途个股和搜索中的富途结果；`allSystemKeys` 过滤 `source=futu`。移除后「全部」实测 279 条，含 TradFi，不含 `US.*`。
- tab 名称：收藏 / 全部 / TradFi。
- 四图 ChartPanel 使用 `compact` 工具栏：周期改为下拉选择，隐藏交易所外链以适配半宽。

### 9.21 四图默认 15m、外接屏与全历史切换（2026-11-28）

- 默认四图合约仍为 BTC/ANT/NVDA/XAU；默认周期迁移为 `15m`（`tboard_default_15m_v1` 一次性迁移）。
- 去掉四图顶部「图 1–4」slot-head；图表直接从工具栏开始。
- compact 工具栏增加币安快捷入口（外链图标 + 币安），直达 `binance.com/zh-CN/futures/<SYMBOL>`。
- 「全部」按钮改为切换：第一次 `fitContent()` 显示全部历史；第二次恢复 `barSpacing=6, rightOffset=5` 并 `scrollToRealTime()`，按窗口宽度自适应。
- 移除顶部 Radar 统计栏（涨跌分布/成交额/平均涨跌/领涨领跌）。
- Electron 启动选择面积最大的非主屏显示器：若保存位置在外接屏则沿用，否则居中；支持 `FINPULSE_DISPLAY=primary`（旧 `TBOARD_DISPLAY` 兼容）强制主屏。
- 资讯栏再加宽一个卡片：`clamp(225px, 17.8vw, 280px)`；1421 窗口下约 253px，自选 6 列 60×60 方形，无滚动条。

### 9.22 现货基价、四图统计行与 Futu 彻底移除（2026-11-28）

- 「自选行情」工具栏正中新增两个现货 pill：USDT/USDC 圆形图标 + `BTC/USDT`、`BTC/USDC` 实时价格，无字母标签；数据来自隐藏项 `BTCUSDT.SPOT` / `BTCUSDC.SPOT`。
- `config/sources.yaml` 新增隐藏 `BTCUSDC.SPOT`，`BinanceSpotSource` 同时订阅 `BTCUSDT` 与 `BTCUSDC`。
- 四图头部改为横向统计行：价格、24h 涨跌幅、24h 成交量、OI（按价格折算 USD 名义价值）、资金费率、市值。
- 市值来自 `/api/coin-info`；币安 bapi 会拦截 python-httpx 默认 UA，后端请求显式使用浏览器 UA 后恢复。
- `fmtCompact` 增加 T（万亿）单位，BTC 市值显示为 `$1.19T`。
- 光标 K 线信息改为横向 `O H L C Vol`，移除开/高/低/收/实体/振幅中文行。
- 移除 Futu 运行时路径：`FutuSource`、Futu 搜索、`/api/futu-klines`、Futu 自选增删、`futu_auth.py`、`futu_quotes.py`、Futu 脚本与测试。
- 删除旧版原生页面（`app/static/*`、`/classic`、`/futures`）；`/` 只托管 `web/dist`。
- 后端数据源恢复为 3 路：`binance_futures` / `binance_spot` / `binance_us_perps`；`/healthz` 无 Futu。
- 实测：四图默认 15m，统计行无溢出；「全部」279 条、无 `US.*`、无「其他」；搜索、收藏、TradFi 均无 Futu。


### 9.23 顶部现货基准胶囊（2026-11-28；历史记录）

> 当时为 7 个含 USDT；2026-12-02 起 USDT 因无真实现货源已移除，当前为 6 个，见 `docs/CURRENT_STATE.md`。

- 由 BTC/USDT、BTC/USDC 两个 pill 扩展为 7 个：BTC、ETH、USDT、BNB、USDC、SOL、HYPE。
- 隐藏现货项扩展为：`BTCUSDT.SPOT`、`ETHUSDT.SPOT`、`BNBUSDT.SPOT`、`SOLUSDT.SPOT`、`HYPEUSDT.SPOT`、`USDCUSDT.SPOT`；仍不进入自选/全部。
- USDT 价格由 `USDCUSDT` 取倒数得到，USDC 直接取 `USDCUSDT`；两者都显示 4 位小数，其余资产 2 位。
- 图标改为 `web/src/assets/tokens/*.png` 本地资源，经 Vite 内联/打包，不再依赖 CoinGecko 或币安 CDN。
- 工具栏由 flex 改为 `grid-template-columns: 1fr auto 1fr`，7 个 pill 在页面正中；1200–1517 宽度均实测不压住标题和搜索框。
- 窄窗口（<1400px）过滤框缩到 90px、搜索框缩到 170px，保证中间 538px 胶囊组不重叠。

### 9.24 CPU / 内存排查（2026-11-28）

- 排查发现此前自动化测试遗留了 5 个 `/tmp/tboard-*` headless Chrome 实例，单实例渲染进程 20%–34% CPU、500–700MB RSS；已全部终止并清理临时 profile。
- Tboard 后端快照广播从 `0.3s` 降为 `1.0s`：四图自身已是 1s tick 节流，列表无需 3Hz 重渲染。
- 稳定后实测（8 核机器）：`finpulse-window` 约 15%–20% 单核，`finpulse-backend` 约 8%–10% 单核；窗口 RSS 约 500–520MB，后端约 200–230MB。
- 连续采样 2 分钟，窗口内存稳定在 ~515MB，无持续增长；此前峰值来自启动阶段与测试实例叠加。

### 9.25 Windows 11 打包（2026-11-28）

- 新增 `app/paths.py`：统一 `resource_dir()` / `data_dir()` / `cache_dir()` / `news_dir()`。
  Windows 使用 `%APPDATA%/Tboard` 与 `%LOCALAPPDATA%/Tboard`，Linux 保持原路径。
- 新增 `run_backend.py` + `tboard-backend.spec`：PyInstaller onedir 打包 FastAPI，包含 `web/dist` 与 `config`。
- Electron 主进程（`web/electron/main.cjs`）在打包版：
  - 请求单实例锁；
  - 先探测 `127.0.0.1:8765/healthz`，未启动则拉起 `resources/backend/tboard-backend.exe`；
  - 后端 stdout/stderr 写入 `%APPDATA%/Tboard/logs/backend.log`；
  - 退出时 Windows 用 `taskkill /T /F` 清理整个后端进程树。
- 前端改用 `electron-builder` NSIS，产物 `release/Tboard-Setup-<version>.exe`。
- 图标：`web/build/icon.ico` / `icon.png`（深色圆角底 + 青色 T）。
- 构建脚本：`scripts/build-windows.ps1` / `.bat`；CI：`.github/workflows/build-windows.yml`（windows-latest）。
- 已在本机用 Linux PyInstaller + electron-builder `--dir` 验证：
  - 打包后的 Electron 能拉起独立后端；
  - `/healthz` 正常；
  - 关闭 Electron 后后端进程被清理；
  - `web/dist`、`config` 从 PyInstaller 资源目录正确加载。
- Windows exe/NSIS 最终构建仍需在 Windows 11 或 GitHub Actions Windows runner 上执行。

### 9.26 修复 Windows 全新安装的三处问题（2026-11-28）

- 收藏为空：全新 Windows 用户没有 `watchlist.json`，且「全部」行内只在已收藏时显示星标。
  - `watchlist.seed_defaults()` 在首次启动写入 `BTCUSDT.PERP / ETHUSDT.PERP / NVDAUSDT.PERP / XAUUSDT.PERP` 四个默认收藏，并用 `.seeded` marker 防止清空后反复回填。
  - `WatchRow` / `TradFiRow` 对每一行都显示可点击星标；未收藏时调用新增的 `POST /api/watchlist/ref` 加入 ref，再乐观更新 `watchKeys`。
- 「全部」细分不足：`us_perps.yaml` 的 TradFi 项全部 tag=美股，且用户自定义标签在全新机器上不存在。
  - `allCategoryFor()` 增加代码/名称推断：`HK####`/H 股 → 港股，韩国 ticker/名称 → 韩国，XAU/XAG/CL/BZ/NATGAS 等 → 商品，保留用户已有 tag 优先。
  - 实测全新库：加密货币 / 美股 / 港股 / A股 / 韩国 / 商品 六个分区。
- 实时资讯为空：Windows 上 1ms 没有 Key，EQN 可能被网络阻断，前端只订阅两个 live WS 就为空。
  - 新增 `GET /api/news/latest`，返回本地 RSS/财联社 SQLite 最新 50 条，并映射成 LiveNewsItem。
  - `LiveNews` 每 15 秒拉取一次并与 1ms/EQN 合并去重；RSS 条目标记 `RSS`。
- 顺带修复 `/api/watchlist` 的 GET 缓存导致星标点击后 UI 不更新的问题：前端 `cache: no-store`，后端加 `Cache-Control: no-store`。

### 9.27 自选列表 5m/24h 与合约 K 线修复（2026-11-29）

- 自选列表 24h 涨跌幅为空：加密永续 `BinanceFuturesSource` 原来只靠 REST `/fapi/v1/ticker/24hr`，该接口在受限网络返回 451；改为所有 USDⓈ-M 合约都订阅 `<symbol>@ticker` WS，24h 涨跌幅/成交额由 WS 持续更新。
- 自选列表 5m 涨跌幅长时间为 `—`：原来只在浏览器内采样，页面刷新/重开要重新等 5 分钟。改到后端 `SnapshotStore` 维护最近 6 分钟价格历史，算出 `extra.change_5m`；前端优先使用后端值，刷新窗口后立即可见。
- 5m/24h 列显示不完整：`quote-list` 网格把这两列从 `minmax(44px,.64fr)` 加宽到 `minmax(68px,.8fr)`，价格/涨跌幅字号 10.5px 并禁止换行；1200 和 1517 宽度实测无溢出。
- K 线合约价：原先加密永续在 fapi 451 时回退现货 K 线，导致 BTC/ETH 显示「现货备用」。现在 `contract_eligible` 同时覆盖 `binance_futures` 与 `binance_tradifi`，统一使用 `data.binance.vision` 合约归档 + `fstream` kline 流。
- 合约归档从原来 3 个日文件扩展到月度归档：15m 取 6 个月 + 当前月日文件，30m/1h/2h/4h/8h/12h 取 24 个月，1d 取 36 个月；实测 BTC/ETH/NVDA/XAU 15m 均返回 17692 根合约 K 线，来源 `binance-contract-stream`。
- 修复 15m/1h 混入 1d：`archive_parts` 的当前月日文件原来硬编码为 `1d`，导致 15m/1h 图表当前月每天只有一根日线，older 月份才是正确周期。现在日内周期统一使用 `source_interval`（15m 用 15m 日文件，1h 用 1h 日文件），并新增回归测试。
- 实测修复后 BTCUSDT：15m 20000 根，19998 个间隔为 900000ms；1h 18169 根，18167 个间隔为 3600000ms；仅剩今日归档未生成造成的单次尾部缺口。
### 9.28 顶栏币安连接状态改用醒目颜色（2026-11-29）

- 删除把已连接状态强制改成灰色的覆盖规则。
- 币安容器与三个子源：全连接绿色（含绿色底/描边/光点），部分连接琥珀色，全部断开红色，状态未知琥珀色。
- `LIVE` 徽标同步为绿色；离线为红色。
- 计数 `3/3` 使用同色胶囊背景，避免与灰色正文混在一起。
