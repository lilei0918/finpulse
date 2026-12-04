# FinPulse · 跨市场交易终端

在 NixOS（Wayland，flakes）上运行的桌面行情终端。**交易边界：正式网只读查询；测试网 / 模拟交易可下单**。正式网仅提供账户 / 持仓 / 订单查询，`/api/real/order`、`/api/real/cancel`、`/api/real/close/{symbol}` 三条交易端点存在但会被正式网守卫拦截（403）；不提供划转 / 调杠杆 / 转账。

**唯一页面：React v2 自选行情（`/`）**
- 技术栈：React 19 + TypeScript + Vite + Zustand + TradingView Lightweight Charts；桌面壳 Electron 38。
- 主区域：2×2 四个独立 K 线图；默认载入 `BTCUSDT / ANTUSDT / NVDAUSDT / XAUUSDT`，周期 `15m`。
- 最右侧：自选（收藏 / 全部 / TradFi），下方是实时资讯；富途入口及个股已从界面移除。
- 支持 Binance 永续、TradFi、A股/美股/港股现货、自选、提醒、拖拽排序、九套主题与红/绿涨跌切换、官方搜索。
- 顶栏显示币安三路数据源状态（永续 / 现货 / 美股）；价格变动闪烁，按离线/延迟/休市细分状态。
- 「自选行情」工具栏正中显示 6 个现货基准胶囊：Bitcoin / Ethereum / BNB Chain / USDC / Solana / Hyperliquid，左侧为本地图标，右侧为实时价格，无文字标签。USDT 没有真实现货源（`config/sources.yaml` 只有 `USDCUSDT.SPOT`），已从胶囊中移除。
- 四图头部横向显示：价格、24h 涨跌幅、24h 成交量、未平仓量、资金费率、市值。
- 四张 K 线各自独立缩放/十字光标；切换任一张的周期会同步四张；右键 K 线任意价格可直接创建提醒。
- 每张图工具栏都有「币安」快捷入口，直达对应合约交易页。
- 「全部」按钮第一次显示全部已加载历史，第二次恢复按当前窗口宽度自适应。
- 已移除顶部涨跌分布 / 成交额 / 平均涨跌 / 领涨领跌统计栏。
- 自选卡片方形自适应，尺寸可选自动/小/中/大；数量多时自动缩小，无下拉条。
- 自选支持自定义分组、分组折叠、置顶、批量移动/删除；界面设置与四张 K 线合约重启恢复。

辅助面板入口：工具栏雷达图标打开**扫描器**（正股溢价 / 异动排行），顶栏健康图标打开**健康诊断**（数据源状态 / 延迟 / 消息量 / 缓存命中）；K 线图工具栏「判读」打开**多周期指标判读**；自选卡片 / 列表的「交易」图标打开**模拟交易面板**，可切换「真实（正式网只读 / 测试网可下单）」模式。
- 提醒由后端常驻监控，支持重复触发/冷却、触发历史、统一管理；窗口打开时声音 + 系统通知。
- 右侧自选下方显示**实时资讯**：优先接入 1ms.news 与 EquationNews WebSocket；两者不可用时自动回退到后端本地 RSS/SQLite 最新资讯，高度约为原资讯栏的一半。
- 1ms + EquationNews 的全部新消息可实时转发到 Telegram 私聊/群/频道。
- 桌面启动：独立 Electron 窗口（不是 Chrome 窗口），默认在外接显示器居中启动，记住尺寸/最大化。

数据源：**Binance**（加密 / 美股永续 / 现货）、**OKX v5**（备用加密行情与 K 线）、**腾讯财经**（A股/美股/港股现货报价与 A股 K 线）、**Yahoo Finance**（美股/港股 K 线、yfinance 正股与汇率）。

## 技术栈

- 前端：TypeScript + React 19 + Vite 7 + Zustand + lightweight-charts + lucide-react。
- 桌面壳：Electron 38，加载本地 FastAPI 托管的页面。
- 后端：Python 3.12 + FastAPI + Uvicorn + asyncio + httpx + websockets。
- 数据与存储：Binance/OKX/腾讯/Yahoo API，SQLite（资讯），JSON（自选/提醒），localStorage（界面/备注）。
- 打包：PyInstaller onedir + electron-builder NSIS + GitHub Actions（windows-latest）。
- 测试与基准：pytest / pytest-asyncio，`scripts/bench/` 回放脚本。

---

## 安全

- Binance 公共行情无需 Key；`.env` 中的 Binance Key 仅备用（只读 + IP 白名单）。
- 后端只监听 `127.0.0.1:8765`。
- 正式网只读：账户/持仓/订单可查；测试网/模拟可下单（虚拟资金）。三条交易端点仅供测试网，正式网调用会被守卫拒绝。
- 不存在划转、调整杠杆、转账或资金接口调用。

---

## 页面

| 路径 | 内容 |
|---|---|
| `/` | **React v2 自选行情**：2×2 四 K 线，右侧收藏/全部/TradFi + 下方实时资讯；搜索添加、拖拽排序、提醒、dark/light；独立 Electron 窗口 |

> React v2 由 `web/` 构建，FastAPI 托管 `web/dist`。

自选默认按类型 + 成交额排序，币安用 24h `quoteVolume`。
拖动卡片会切换到**手动排序**并保存到后端，刷新/重启后保持。卡片底部显示成交额；中文简介 11.5px 粗体，地区/类型标签按颜色区分。
分类以顶部分类 chips 呈现，可点击筛选；主区域 2×2 四 K 线，右侧自选列表。
右栏卡片按面板宽度排成**正方形**，不再纵向拉伸填满；数量过多时所有方块自动缩小以完整显示，不出现下拉条。设置里可选卡片上限「自动 / 小 / 中 / 大」。不同类别用不同左侧色条区分（加密主流/ Meme / 美股杠杆 ETF / 美股个股 / 港股 / A股 / 商品 / 其他）。
自选支持自定义分组（默认「收藏」组 + 自建分组）、列表/卡片视图、分组折叠、置顶、批量移动/删除；自定义分组显示在「全部」页，界面配置保存在 `localStorage: tboard_groups_v1`（legacy key，为兼容现有浏览器数据不改名）。
主「自选」全部视图会忽略卡片上限，按剩余宽高自动放大方块铺满空间；分类筛选、搜索、自定义分组视图继续使用「自动/小/中/大」上限，不强制占满。

### 右侧自选 tab

tab 已从顶部工具栏移到右侧「列表 / 管理分组 / 批量」上方，按逻辑分为：

- 自选列表显示合约最新价、5m 涨跌幅和 24h 涨跌幅；24h 涨跌幅来自合约 ticker WS，5m 由后端保留 6 分钟价格历史计算，刷新窗口后不需要重新等 5 分钟。
- **收藏**：只显示手动收藏、且未归入自定义分组的标的。星标取消收藏后标的仍留在自选，并归入其天然分组，在「全部」页可见。
- **全部**：系统当前全部可展示标的（去重后的 Binance 加密 + TradFi 永续，当前约 255 个，随自选/合约变动）。页内提供四种视图：**产业 / 概念 / 市场 / 我的分组**。
- **TradFi**：币安 TradFi 永续目录，按原始 18 个行业细分板块展示；每行右侧百分比改为**相对正股溢价/折价**，正股行情由 yfinance 批量预热并缓存，缺失时为 `—`。

「全部 → 产业」使用 11 个一级分类：`AI芯片与半导体 / AI硬件与数据中心 / AI算力云、模型与软件 / 加密货币与Web3 / 电力、能源与关键矿产 / 互联网与消费 / 金融与加密金融 / 航天、国防与前沿科技 / 医疗健康 / 指数、ETF与杠杆产品 / 大宗商品与外汇`，一级下面是默认折叠的二级赛道。

「全部 → 概念」按跨板块标签动态生成：存储涨价与HBM、GPU租赁与算力价格、CPO与光通信、AI电力瓶颈、液冷与数据中心、AI大模型竞争、特朗普与美国政策、比特币生态联动、韩国半导体联动、机器人与具身智能、宏观风险偏好。

「全部 → 市场」按底层资产市场分组：加密货币 / 美国 / 中国内地 / 中国香港 / 中国台湾 / 韩国 / 日本 / 欧洲及其他，并单独列出 IPO 前合约。

分类元数据由 `config` 之外的生成脚本统一维护：`scripts/build_classification.py` 生成 `web/src/classification.generated.json`，UI 只读取 JSON，不硬编码分类规则。每条记录包含一级/二级分类、资产类型、工具类型、底层市场、上市状态、概念标签、杠杆/反向、关联标的和核实状态。

分组管理只在「全部」页出现：新建/重命名/删除分组后，点「批量」勾选标的，选择目标分组并点「移动到分组」。移动到「收藏（不分组）」即从自定义分组回到收藏；删除分组时组内标的回到「收藏」。

顶部工具栏只保留搜索、过滤和设置。

当前 Meme 组使用 Binance 官方合约代码，包含：
`1000PEPE`、`1000BONK`、`DOGE`、`WIF`、`FARTCOIN`、`PENGU`、`1000FLOKI`、`SPX`（SPX6900）、`PUMP`、`BRETT`、`MEW`。
其中 `1000PEPE/1000BONK/1000FLOKI` 是 Binance 的 1000 倍面值合约，显示的就是实际交易代码。

顶栏显示主要交易时区时间（每秒刷新，按系统时间自动换算）：
`本地 / 美东 / UTC`；独立胶囊背景、等宽粗体，本地时间用黄色强调。

### 界面字体与字号

默认采用接近 TradingView 的专业字体组合：**Inter + Noto Sans CJK**，并使用 400 / 500 / 600 / 700 字重层级。

设置 →「界面字体」可选：

- **专业**（Inter + Noto Sans CJK，默认）
- 霞鹜文楷（LXGW WenKai Screen）
- 系统字体
- 黑体（Noto Sans CJK）

设置 →「字号」可选：

- 小：90%
- 标准：100%
- 大：112%
- 特大：125%

字体和字号保存在 `localStorage: tboard_ui_v1`（legacy key），重启恢复；K 线坐标轴文字也会同步字体和字号。

霞鹜文楷来自 <https://github.com/lxgw/LxgwWenKai>。本机已安装 `LXGW WenKai Screen`；未安装时自动回退到系统字体。NixOS 可安装：

```bash
nix profile install nixpkgs#lxgw-wenkai-screen
```

### K 线与主题

- 默认 K 线周期 **15 分钟**，默认**不开启任何 MA**；在任一张图切换周期，四张图自动同步为同一周期。
- 默认 **TradingView**；设置面板可选择 TradingView / Hyperliquid / Light / Bloomberg / Gruvbox / Tokyo Night / Catppuccin / Nord / Linear 九套主题，选择保存在 `finpulse_theme_v1`。
- 2×2 四个独立 K 线图；右侧卡片点击后加载到当前选中的图 1–4。
- 四张 K 线的十字光标、缩放和拖动各自独立；在任一张图切换周期时，四张同步为同一周期。
- 每张图头部横向显示：价格、24h 涨跌幅、24h 成交量、未平仓量、资金费率、市值。
- 光标移到某根 K 线时，左上角用横向 `O H L C Vol` 显示开/高/低/收/成交量；移出后显示最新 K 线。
- 可独立开关 MA5 / MA10 / MA20 / MA60 均线，默认关闭。
- 支持对数坐标切换、适配可视范围、右键快速提醒。
- K 线优先使用 Binance 合约接口；遇到 418/429/451 限频时，加密永续先用 **OKX v5 公共 K 线**（`BTC-USDT-SWAP`，最多 5000 根）备用；OKX 失败后 TradFi 和加密才回退到 `data.binance.vision` 合约归档 + `fstream` 实时流。工具栏会标出「OKX 备用」或「合约归档 + 实时流」。
- 工作区支持监控 / 分析模式；分析模式为单张大图，侧栏宽度和资讯高度可拖动并保存到 `finpulse_workspace_v1`。`/` 聚焦过滤、`1–4` 切换当前图、`F` 专注、`Esc` 清空过滤。
- K 线图顶栏显示当前 K 线数据源（Binance / OKX / 腾讯 / Yahoo）和标的所在市场的常规交易状态；市场状态按交易所时区计算，不包含节假日日历。
- K 线图内的时间后面提供醒目的合约备注区，使用 LXGW WenKai（霞鹜文楷），字号比合约名小一号（12px）：宽度随文字伸缩，文字过长时继续自动缩小。点击即可输入提醒，例如「12月15日有大额解禁」；备注保存在 `localStorage: tboard_notes_v1`（legacy key），与自选列表备注共用。
- 顶栏提供**加密行情源**按钮，默认「自动 · 币安」：币安 WS 断开或静默（`/market` 流 10 秒无推送）超过 3 秒后自动切到 OKX REST 批量 tickers（2 秒刷新），K 线同时优先走 OKX；**币安连接始终保留**，恢复并稳定 5 秒后自动切回币安。切换期间两个源短暂并存，快照层按优先级仲裁，币安一有数据立即接管，不会逐笔互相覆盖。
- 按钮点击可循环「自动 → 手动 OKX → 手动币安 → 自动」；手动固定时不看健康状态。`binance_us_perps` 的 TradFi 行情始终走币安，不参与切换。
- 启动后 20 秒为观察期，不触发切换（给币安完成 700+ 条流订阅的时间）。
- TradFi 图表顶栏在最新价后显示 **正股溢价**：后端 `/api/premium` 用 yfinance 获取正股和汇率，与 Binance 合约最新价、指数价、标记价和资金费率一起计算。yfinance 正股行情有延迟（韩股/台股约 20 分钟），只作为参考指标；当前 USDT/USD 按 1:1 简化。HK0700/HK0992/HK1810 这类 `HKxxxx` 合约按港币本币价格比较，TENCENT/MEITUAN 等按 USDT 换算价比较。
- 每张图工具栏都有「币安」快捷入口，直达对应合约交易页。
- 「全部」按钮第一次显示全部已加载历史，第二次恢复按当前窗口宽度自适应。
- 在 K 线区域右键，可直接以点击位置的价格创建提醒。
- 重启后恢复四图合约、同步后的 K 线周期、当前选中图表、tab 和卡片尺寸；保存在 `localStorage: tboard_ui_v1`（legacy key）。
- Electron 独立窗口默认选择面积最大的外接显示器，居中启动；记住尺寸和最大化状态。强制主屏可用 `FINPULSE_DISPLAY=primary`（旧 `TBOARD_DISPLAY` 仍兼容）。

### 搜索与自选

顶部是**本地过滤框 + 官方搜索框两个独立输入**：

1. **本地过滤框**：已加载的卡片按代码/名称即时过滤。
2. **官方搜索框**（约 300ms 防抖）：
   - **币安官方** `GET /fapi/v1/exchangeInfo`：美股/港股/A股/韩股/商品/盘前 TradFi 永续 + 加密永续，当前共约 **764** 个可交易合约。

搜索结果来自币安官方库：

- 点击行：如果该标的已在看板，直接打开 K 线。
- 未自选的显示「＋ 自选」，点击后立即加入自选区，**无需重启**。
- 已在自选的显示「− 移除」；自选卡片右上角也有「×」。
- 删除后右上角会提示「已移除自选：…」；`*.WATCH` 会停止订阅，内置 ref 只从自选区移除。
- 自选持久化在 `~/.config/finpulse/watchlist.json`（600），重启后自动恢复；旧 `~/.config/tboard` 目录存在时继续兼容读取（legacy 路径）。
- 自选卡片显示**完整合约代码**（`BTCUSDT` / `ETHUSDT` / `NVDAUSDT`），不是 `BTC` / `ETH` 简写。
- 卡片名称后带地区/类型标签：`美股` / `韩国` / `美国` / `港股` / `A股` / `商品` / `盘前` / `加密`。
  例如 `SKHYNIXUSDT` = SK海力士（韩国），`SKHYUSDT` = SK海力士（美国）。
- 点击自选卡片：加载到当前选中的图 1–4；不再有底部 dock。
- K 线工具栏的「币安交易 ↗」直达对应合约页
  `https://www.binance.com/zh-CN/futures/<SYMBOL>`。
- 内置的 96 个币安美股永续不再单独展示；搜索到后加入自选即用 **ref 引用**，不会重复订阅行情。
- 自选按类型分组、组内成交额倒序；拖拽后进入手动排序。支持加密永续、Meme、商品、港股/A股/韩股、盘前标的。
- 自选另有一套用户自定义分组：分组视图下按组显示、可折叠；批量模式可勾选多张卡片后移动到分组、置顶/取消置顶或批量删除。
- 添加时自动注册新闻代码别名，并重建一次本地资讯索引，所以新股票也能查历史资讯。

接口：

```bash
curl "http://127.0.0.1:8765/api/search?q=AAPL&limit=12"
curl "http://127.0.0.1:8765/api/watchlist"
curl -X POST http://127.0.0.1:8765/api/watchlist \
  -H 'Content-Type: application/json' \
  -d '{"source":"binance","ticker":"ACN","label":"埃森哲"}'
curl -X DELETE "http://127.0.0.1:8765/api/watchlist?key=ACNUSDT.WATCH"
```

> 自选分为「新建项」`*.WATCH` 和「内置引用」`*.PERP` / `*.US`；删除引用只从自选区移除，不会删除主看板或停止内置行情。

### 价格 / 涨跌幅提醒（后端常驻）

三种创建方式：

1. 点击自选卡片打开 K 线 → 工具栏「🔔 提醒」。
2. 在 K 线上**右键**，自动把点击位置的价格填入提醒表单。
3. 顶栏铃铛 →「提醒管理」查看/暂停/启用/删除已有提醒。

支持：

- **价格提醒**：价格 ≥ / ≤ 指定值。
- **区间涨跌幅**：2 / 5 / 15 / 30 / 60 分钟涨幅 ≥ 或跌幅 ≤ 指定百分比。
- **重复触发**：可选冷却 1 分钟 / 5 分钟 / 15 分钟 / 30 分钟 / 1 小时；不选则触发一次后暂停。
- 触发后：后端写入触发历史；FinPulse 窗口打开时页面弹窗 + 声音 + 浏览器桌面通知。
- **K 线图上会画出价格提醒水平线**：启用中为黄色虚线，已触发为灰色点线。
- 顶栏铃铛徽标显示提醒总数；管理页可查看最近触发历史。

持久化：

- `~/.config/finpulse/alerts.json`（权限 600；旧 `~/.config/tboard/alerts.json` 继续兼容）
- 后端每秒检查快照，即使窗口关闭也会继续监控并记录触发。
- 旧版浏览器 `localStorage: tboard_alerts_v1`（legacy key）会在首次启动时自动迁移到后端。

API：

```bash
curl http://127.0.0.1:8765/api/alerts
curl -X POST http://127.0.0.1:8765/api/alerts \
  -H 'Content-Type: application/json' \
  -d '{"key":"BTCUSDT.PERP","symbol":"BTCUSDT","label":"比特币","kind":"price","dir":"above","threshold":65000}'
curl -X PATCH http://127.0.0.1:8765/api/alerts/<id> \
  -H 'Content-Type: application/json' -d '{"enabled":false}'
curl -X DELETE http://127.0.0.1:8765/api/alerts/<id>
```

### 实时资讯（1ms.news + EquationNews）

右侧自选下方是实时资讯，两个来源合并按时间倒序：

| 来源 | 接入方式 | 鉴权 | 标记 |
|---|---|---|---|
| 1ms.news | `wss://api.1ms.news/v1/ws` | 自己的 Key | `1MS` |
| EquationNews | `wss://api.eqn.news/public/ws` | 免 Key | `EQN` |

- 1ms Key 只保存在后端 `~/.config/finpulse/1ms_key`（600；旧 tboard 路径继续兼容），**不会下发到前端**，也不会进入仓库。
- 1ms 启动时 REST 预加载 80 条，之后 WebSocket 推送；断线重连带 `since_id` 补漏。
- EquationNews 启动时 REST 预加载 50 条，主频道走 WebSocket；**价格异动/币安公告/韩所等非主频道每 2 秒 REST 轮询补齐**，避免漏掉 `pricechange` 消息。
- EquationNews WebSocket 每 30 秒发送 `ping`，断线指数退避。
- 两个来源各自维护连接状态；顶部 `1ms` / `EQN` 小标签绿色表示已连接。
- 资讯按时间合并排序，显示来源、时间、利好/利空（1ms 提供）、重要度、币种和标题；点击打开原文。
- 调试接口：`curl http://127.0.0.1:8765/api/live-news`。

### Telegram 推送

当前配置为**两个来源的全部新消息**都推送：

- 1ms.news + EquationNews 的每一条新推送
- EquationNews 主频道由 WebSocket 推送，价格异动/公告等由 REST 每 2 秒补齐，也会转发
- 预加载历史不会重复发 Telegram
- 同一消息 ID 去重
- 每条间隔 1.1 秒，避免超过 Telegram 单会话频率限制
- 完整转发，不主动缩短标题、摘要或原文
- 包含来源、时间、利好/利空、重要度、标题、摘要、完整原文、币种、原文链接和 1ms 聚合页链接
- 1ms WebSocket 精简消息会自动调用单条详情补全 `original` 原文后再发送
- Telegram 单条上限 4096 字符；超过 3800 字符会按换行/空格拆成多条连续消息，内容不丢失
- 后端发送，Token / Chat ID 不会进入前端

配置：

```text
~/.config/finpulse/telegram_bot_token   600
~/.config/finpulse/telegram_chat_id     600
# 旧 ~/.config/tboard 下同名文件继续兼容读取
```

测试：

```bash
curl -X POST http://127.0.0.1:8765/api/telegram/test
```

如果收到「FinPulse Telegram 推送测试」，说明链路正常。

### 个股资讯（当前 v2 已隐藏）

资讯 API 与本地 SQLite 库仍保留（`/api/news`、`/api/news/status`）；React v2 页面在右侧自选下方显示实时资讯。

- **来源**：财联社电报 + Bloomberg / CNBC / Seeking Alpha / Benzinga / CoinDesk / CoinTelegraph RSS（每 2 分钟轮询）。
- **历史存量**：启动时自动导入共享归档 `/run/media/lilei/DATATB/TradingNews/archive/*.jsonl`，
  以及参考项目 newsboard 的历史缓存（`~/.local/share/newsboard/news_cache.json` 等，存在才导入）。
- **本地库**：`/run/media/lilei/DATATB/TradingNews/tboard_news.db`（SQLite，保留 400 天；查询窗口默认 200 天；文件名是 legacy 兼容项，不随产品改名）。
  可在数据盘直接备份/查询，也可用项目内 CLI：
  ```bash
  uv run python scripts/news_query.py NVDA --days 30 --limit 20
  uv run python scripts/news_query.py NVDA --keyword 英伟达
  uv run python scripts/news_query.py --stats
  ```
- **接口**：`GET /api/news?symbol=NVDA&days=200&limit=100&offset=0&q=财报`
  支持 `NVDA` / `US.NVDA` / `NVDA.US` / `NVDAUSDT.PERP`；`GET /api/news/status` 查看采集健康与库覆盖。
- **覆盖说明**：归档 + 历史缓存目前覆盖若干不连续时间段（2026-09、10、11），
  弹窗显示「有记录 N 天（跨度 M 天）」，不会把没有记录的日期当成有数据；资讯库会持续累积到完整 200 天。
- 自定义目录/轮询：`FINPULSE_NEWS_DIR=/path/to/TradingNews`、`FINPULSE_NEWS_POLL_SEC=120`（旧 `TBOARD_*` 仍兼容）。

---

## 快速开始

```bash
cd ~/Documents/finpulse

nix develop            # python312 / uv / chromium / curl / jq
uv sync                # 安装依赖
bash scripts/run.sh    # 后端 + 独立 Electron 窗口
```

只启动后端：

```bash
nix develop -c uv run uvicorn app.main:app --host 127.0.0.1 --port 8765
```

- 页面：<http://127.0.0.1:8765>（Electron 窗口也会加载这个地址）
- 健康检查：<http://127.0.0.1:8765/healthz>（`status: ok` 表示各源在线）
- 单独打开 Electron 窗口：`cd web && pnpm desktop`（后端需已运行）

### React v2 构建 / 开发

生产构建（FastAPI 直接托管 `web/dist`）：

```bash
cd ~/Documents/finpulse/web
pnpm install
pnpm build                 # 生成 web/dist
# 或：bash scripts/build-web.sh
cd ..
systemctl --user restart finpulse-backend.service
# 打开窗口 / 刷新页面即可
```

分类元数据与导出：

```bash
cd ~/Documents/finpulse
.venv/bin/python -m scripts.build_classification   # 生成 web/src/classification.generated.json
.venv/bin/python -m scripts.export_all_symbols     # 导出 exports/finpulse-all-symbols.{csv,md}
cd web && pnpm build
```

开发模式（Vite 热更新 + 现有后端）：

```bash
# 终端 1：后端
cd ~/Documents/finpulse
nix develop -c uv run uvicorn app.main:app --host 127.0.0.1 --port 8765

# 终端 2：前端
cd ~/Documents/finpulse/web
pnpm dev                    # http://127.0.0.1:5173，/api 与 /ws 代理到 8765
```

> `web/dist` 被 `.gitignore` 忽略；重新 clone 或清理后需要执行一次 `pnpm build`。
> 如果 `web/dist` 不存在，`/` 会返回提示，请先运行 `cd web && pnpm build`。

### 如何打包启动

当前采用 **React 静态前端 + FastAPI + Electron 独立窗口 + systemd**，不需要 Tauri 安装包：

1. `cd web && pnpm install && pnpm build`
2. `systemctl --user restart finpulse-backend.service`
3. 后端托管 `web/dist`；`finpulse-window.service` 登录后启动 **Electron 独立窗口**并加载 `http://127.0.0.1:8765/`
4. 开机自启由 systemd linger 保证
5. 手动打开窗口：`systemctl --user start finpulse-window.service` 或 `cd web && pnpm desktop`

### Windows 11 安装包

仓库已包含 Windows 11 打包配置：

- 前端：`electron-builder` + NSIS 安装包
- 后端：`PyInstaller` onedir 生成 `finpulse-backend.exe`（旧 `tboard-backend.exe` 作为兼容回退仍可启动）
- Electron 主进程在打包版启动时自动拉起后端，退出时关闭后端
- 后端资源（`web/dist`、`config`）随 PyInstaller 一起打包
- 用户配置 / 密钥 / 自选 / 提醒：`%APPDATA%\FinPulse`（旧 `%APPDATA%\Tboard` 存在且尚无新格式用户文件时继续读取）
- 资讯库 / 缓存：`%LOCALAPPDATA%\FinPulse`（旧 `%LOCALAPPDATA%\Tboard` 兼容）
- 后端日志：`%APPDATA%\FinPulse\logs\backend.log`
- `.env`、`1ms_key`、`telegram_bot_token` 等可放在 `%APPDATA%\FinPulse`

在 Windows 11 上构建：

```powershell
# 需要 Python 3.12、uv、Node.js 22+、pnpm
powershell -ExecutionPolicy Bypass -File scripts\build-windows.ps1
```

或双击 `scripts\build-windows.bat`。

产物：

```text
release\FinPulse-Setup-2.0.0.exe
```

也可以通过 GitHub Actions 构建：`.github/workflows/build-windows.yml` 会在 `windows-latest` 上生成安装包并上传 artifact。

> PyInstaller 不能从 Linux 交叉编译 Windows exe，Windows 安装包必须在 Windows 11 或 GitHub Actions 的 Windows runner 上构建。
> 未配置代码签名，首次安装时 Windows SmartScreen 可能提示“未知发布者”。

---

## 开机自启（systemd 用户服务）

已配置并启用：
- `finpulse-backend.service`：后端（`127.0.0.1:8765`），`enabled` + linger → **开机即启动**（无需登录）。
- `finpulse-window.service`：登录图形会话（niri）后自动打开**独立 Electron 窗口**（加载 `http://127.0.0.1:8765/`）。

重新安装 / 查看：

```bash
cp desktop/finpulse-backend.service desktop/finpulse-window.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now finpulse-backend.service
systemctl --user enable finpulse-window.service
loginctl enable-linger "$USER"      # 后端开机启动（窗口仍需登录图形会话）
```

```bash
systemctl --user status finpulse-backend.service
systemctl --user status finpulse-window.service
journalctl --user -u finpulse-backend.service -f
```

关闭自启：

```bash
systemctl --user disable --now finpulse-backend.service
systemctl --user disable finpulse-window.service
```

### 备份与运维（W3）

```bash
# 在线备份 K 线库 + alerts/watchlist/paper 配置；默认 7 天，失败非 0 退出
bash scripts/backup_kline.sh
bash scripts/verify_backup.sh          # integrity_check + bars 根数

# 定时备份示例（仓库不自动安装）
cp desktop/finpulse-backup.service desktop/finpulse-backup.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now finpulse-backup.timer
```

- 默认备份目录 `~/.local/share/finpulse/backups`，可用 `FINPULSE_BACKUP_DIR` / `--backup-dir` 覆盖。
- 30 天前的 `kline.db.bak-*` 默认只 dry-run 提示，确认后加 `--purge-stale-bak` 才删除。
- 恢复演练、健康检查、journald 轮转（建议 `SystemMaxUse=1G`）、systemd 加固、升级/回滚 5 步与版本可见性限制见 [`docs/OPS.md`](docs/OPS.md)。
- 结构化日志：`FINPULSE_LOG_JSON=1`（`run_backend.py`，输出 `ts/level/logger/msg`）。

---

## 配置

| 文件 | 作用 |
|---|---|
| `~/.config/finpulse/watchlist.json` | 用户自选（600，自动写入；格式见 `app/watchlist.py`；旧 tboard 路径兼容） |
| `config/watchlist.yaml` | 展示分组、自选股、`prominent`（顶部定盘重点项） |
| `config/sources.yaml` | 展示项 → 数据源 + Binance 交易对 + 质量/代理元数据 |
| `config/us_perps.yaml` | 币安美股永续清单（ticker + 中文名 + 分组） |

改完配置重启后端生效。

### Legacy 兼容项（不要改名）

项目已从 tboard 改名为 FinPulse，但下列既有数据名保持不变，避免用户配置丢失：

- `localStorage` key：`tboard_ui_v1`、`tboard_groups_v1`、`tboard_notes_v1`、`tboard_*` 系列。
- 配置文件名：`watchlist.json`、`alerts.json`、`1ms_key`、`telegram_bot_token`、`telegram_chat_id`、`tboard_news.db`。
- 用户目录：旧 `~/.config/tboard` / `~/.local/share/tboard`（Windows `%APPDATA%\Tboard` / `%LOCALAPPDATA%\Tboard`）存在且新目录没有用户文件时继续读取。
- 环境变量：`FINPULSE_*` 优先，旧 `TBOARD_*` 作为 fallback；窗口状态文件仍是 `tboard-window.json`。

### 质量标签

| 标签 | 含义 |
|---|---|
| `realtime` | 实时（交易时段内） |
| `proxy` | 代理品种（如 VIXY 代理 VIX），界面注明代理名称 |
| `delayed` | 延迟 |
| `stale` | 过期（超阈值未更新），`data_status=delayed`，显示延迟秒数 |
| `closed` | 休市（不计为过期） |

快照新增 `data_status`：

| data_status | 卡片表现 |
|---|---|
| `live` | 正常 |
| `delayed` | 黄色状态点 + 「延迟 Ns」，不灰化 |
| `source_offline` | 整卡灰化 + 「数据源断线」 |
| `no_data` | 整卡灰化 + 「无数据」 |
| `closed` | 轻微变淡 + 「休市」 |

配色：统一 **红涨绿跌**（可在 `app/config.py` 的 `MARKET_UP_COLOR` 调整），板块标题旁有标注。
视觉：借鉴 Binance DESIGN.md —— 画布 `#0b0e11`、卡片 `#1e2329`、描边 `#2b3139`、
强调黄 `#FCD535`、平面色块（无渐变/重阴影）、等宽数字。

---

## 实现要点（详见 `docs/FINDINGS.md`）

- **币安美股永续**：`markPrice@1s` + `aggTrade` 实时，24h 涨跌用一次批量 `/fapi/v1/ticker/24hr`；96 个知名美股。
- **Binance WS 已拆分**（2026-03）：`/public`（bookTicker）与 `/market`（markPrice、aggTrade），旧端点只收 public。
- 基差 = 永续标记价 − 现货价，在 `store` 中派生。
- NixOS 上 `websockets` 必须用 certifi CA bundle。

---

## 目录

```
web/                 React 19 + TS + Vite 前端（root 托管 web/dist）
  src/App.tsx        主布局：2×2 四 K 线 + 右侧自选卡片
  src/Chart.tsx      Lightweight Charts 四图 / 默认 15m / 无 MA
  src/AlertModal.tsx 价格/涨跌幅提醒
  src/store.ts       Zustand + WebSocket/自选/主题
app/
  main.py            FastAPI + WebSocket + /healthz + web/dist 托管
  config.py          .env + YAML 配置加载
  models.py          Tick / SourceStatus
  store.py           快照合并 + 新鲜度 + 基差派生
  search.py          币安 exchangeInfo 官方搜索
  watchlist.py       用户自选持久化（~/.config/finpulse/watchlist.json，旧 tboard 路径兼容）
  news/              个股资讯：symbols.py（代码识别）/ feeds.py（RSS+财联社）/ store.py（SQLite）/ collector.py（轮询）
  sources/
    base.py          DataSource 抽象 + certifi SSL
    binance_ws.py    WS 连接（重连/重订阅/状态）
    binance_futures.py  加密永续
    binance_spot.py     现货（算基差）
config/              watchlist.yaml / sources.yaml / us_perps.yaml
scripts/             probe_binance.py / news_query.py / build-web.sh / run.sh / open-window.sh
desktop/             finpulse-backend.service / finpulse-window.service / finpulse.desktop
docs/FINDINGS.md     探测与实测结论
tests/               单元测试
```

---

## 常见故障

| 现象 | 处理 |
|---|---|
| 页面全灰、显示"界面离线/数据源断线" | 检查后端 `healthz`、WebSocket 和代理；查看 `logs/server.log` |
| 搜索无币安结果 | 当前代理节点被 Binance 限制（HTTP 451）或节点超时；换非美国节点（日本/新加坡/香港） |
| 图表/期货 Ticker Tape 空白 | 无外网或 TradingView 不可达；8 秒后显示提示，其余面板不受影响 |
| Wayland 窗口异常 / 只有外框空白 | 默认已使用核显，避免 Niri + NVIDIA render-node 合成空白；如仍异常重启 `finpulse-window.service` |
| 想尝试独显低 CPU 模式 | `FINPULSE_GPU=nvidia scripts/open-window.sh`（旧 `TBOARD_GPU` 仍兼容）；部分 Niri/Wayland 组合会出现空白，此时改回默认核显 |

---

## 验收状态

- 加密：BTC/ETH 永续 + 资金费率/倒计时/持仓量/基差/多空比；单元测试通过。
- 美股：TradFi 永续实时行情，四图可加载 ANT/NVDA/XAU 等标的。
- 搜索：币安官方 `exchangeInfo`，结果可直接加/减自选，重启保留。
- 提醒：后端常驻监控价格与 2/5/15/30/60 分钟涨跌幅，支持重复触发/冷却、触发历史；窗口打开时弹窗 + 声音 + 浏览器通知。
- 时钟：顶栏本地/美东/UTC，按系统时间每秒换算（含夏令时）。
- 资讯：API/SQLite 保留；React v2 页面在自选下方显示实时资讯。
- 主题：默认 TradingView，设置面板可切换九套主题；涨跌方向支持红涨绿跌/绿涨红跌，均持久化到本机浏览器。
- K 线：默认 **15 分钟**、默认**不开启任何 MA**；四图只联动周期，十字光标/缩放各自独立。
- 顶栏：币安永续/现货/美股三路连接状态，断线时显示红色。
- 加密行情源：默认自动——币安断开自动切 OKX、恢复自动切回，切换期间价格不断档、K 线同步换源；手动模式可固定任一源。
- 自选卡片：价格变化时红/绿闪烁；数据源断开/无数据/界面离线时整卡灰化，延迟显示黄色状态，休市轻微变淡。
- K 线周期联动（十字光标/缩放独立）、右键快速提醒、自定义分组/折叠/置顶/批量操作、卡片尺寸偏好、Electron 窗口位置尺寸记忆。
- 布局：2×2 四 K 线 + 右侧收藏/全部/TradFi + 下方实时资讯；已移除富途与顶部统计栏。
- 桌面：`run.sh` 一键启动；`desktop/` 提供 .desktop 与 systemd 模板。
- 性能：**T7 60 分钟长稳验收未执行**；现有长稳数字仅来自 5 分钟稳定态替代运行，不能当作 T7 通过结论。权威状态见 `docs/CURRENT_STATE.md`。


## 资讯语音播报

默认使用 Edge TTS（云扬新闻音色），Edge 失败时可用 Kokoro 82M + Sherpa-ONNX
本地兜底；详见 [docs/TTS.md](docs/TTS.md)。在「设置 → 资讯语音播报」开启。
