# Tboard · 只读行情看板

在 NixOS（Wayland，flakes）上运行的桌面行情看板。**只读**：不实现、不调用、不暴露任何下单 / 撤单 / 划转函数。

**唯一页面：React v2 自选行情（`/`）**
- 技术栈：React 19 + TypeScript + Vite + Zustand + TradingView Lightweight Charts；桌面壳 Electron 38。
- 主区域：2×2 四个独立 K 线图；默认载入 `BTCUSDT / ANTUSDT / NVDAUSDT / XAUUSDT`，周期 `15m`。
- 最右侧：自选（收藏 / 全部 / TradFi），下方是实时资讯；富途入口及个股已从界面移除。
- 支持 Binance 永续、TradFi、自选、提醒、拖拽排序、dark/light 主题、官方搜索。
- 顶栏显示币安三路数据源状态（永续 / 现货 / 美股）；价格变动闪烁，按离线/延迟/休市细分状态。
- 四张 K 线各自独立缩放/十字光标；切换任一张的周期会同步四张；右键 K 线任意价格可直接创建提醒。
- 每张图工具栏都有「币安」快捷入口，直达对应合约交易页。
- 「全部」按钮第一次显示全部已加载历史，第二次恢复按当前窗口宽度自适应。
- 已移除顶部涨跌分布 / 成交额 / 平均涨跌 / 领涨领跌统计栏。
- 自选卡片方形自适应，尺寸可选自动/小/中/大；数量多时自动缩小，无下拉条。
- 自选支持自定义分组、分组折叠、置顶、批量移动/删除；界面设置与四张 K 线合约重启恢复。
- 提醒由后端常驻监控，支持重复触发/冷却、触发历史、统一管理；窗口打开时声音 + 系统通知。
- 右侧自选下方显示**实时资讯**：同时接入 1ms.news 与 EquationNews WebSocket 推送，高度约为原资讯栏的一半。
- 1ms + EquationNews 的全部新消息可实时转发到 Telegram 私聊/群/频道。
- 桌面启动：独立 Electron 窗口（不是 Chrome 窗口），记住窗口位置/尺寸/最大化；旧版原生页面保留 `/classic`。

数据源：**Binance**（加密/美股永续）+ **富途 OpenAPI**（美股/指数/收益率）。

---

## 安全

- 富途使用 **Ed25519 AppKey**，私钥保存在 `~/.config/tboard/futu_key.json`（权限 600），**不入仓库、不放环境变量**（官方建议）。
- Binance 公共行情无需 Key；`.env` 中的 Binance Key 仅备用（只读 + IP 白名单）。
- 后端只监听 `127.0.0.1:8765`。
- 代码中不存在任何交易/资金接口调用。

---

## 页面

| 路径 | 内容 |
|---|---|
| `/` | **React v2 自选行情**：2×2 四 K 线，右侧收藏/全部/TradFi + 下方实时资讯；搜索添加、拖拽排序、提醒、dark/light；独立 Electron 窗口 |
| `/classic` | 旧版原生页面（兼容/回退） |
| `/futures` | 旧版兼容链接（原生页面） |

> React v2 由 `web/` 构建，FastAPI 托管 `web/dist`；如果 `web/dist` 不存在则 `/` 自动回退到旧页面。

自选默认按类型 + 成交额排序：币安用 24h `quoteVolume`，富途用快照 `turnover`。
拖动卡片会切换到**手动排序**并保存到后端，刷新/重启后保持。卡片底部显示成交额；中文简介 11.5px 粗体，地区/类型标签按颜色区分。
分类以顶部分类 chips 呈现，可点击筛选；左半屏上下两个 K 线，右半屏自选卡片网格。
右栏卡片按面板宽度排成**正方形**，不再纵向拉伸填满；数量过多时所有方块自动缩小以完整显示，不出现下拉条。设置里可选卡片上限「自动 / 小 / 中 / 大」。不同类别用不同左侧色条区分（加密主流/ Meme / 美股杠杆 ETF / 美股个股 / 港股 / A股 / 商品 / 其他）。
自选支持自定义分组（默认分组 + 自建分组）、分组视图、分组折叠、置顶、批量移动/删除；这些界面配置保存在 `localStorage: tboard_groups_v1`。
主「自选」全部视图会忽略卡片上限，按剩余宽高自动放大方块铺满空间；分类筛选、搜索、富途 tab、自定义分组视图继续使用「自动/小/中/大」上限，不强制占满。

### 右侧自选 tab

tab 已从顶部工具栏移到右侧「列表 / 管理分组 / 批量」上方，按逻辑分为：

- **收藏**：只显示收藏标的，不再做任何子分组/细分
- **全部**：系统当前全部可展示标的（Binance 加密、TradFi 永续、指数/外汇；富途已移除），按市场逻辑分区
- **TradFi**：币安 TradFi 永续目录

「全部」的分区为：`加密货币 / 美股 / 港股 / A股 / 韩国 / 盘前 / 商品 / 指数/外汇`，不使用「其他」分组。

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

字体和字号保存在 `localStorage: tboard_ui_v1`，重启恢复；K 线坐标轴文字也会同步字体和字号。

霞鹜文楷来自 <https://github.com/lxgw/LxgwWenKai>。本机已安装 `LXGW WenKai Screen`；未安装时自动回退到系统字体。NixOS 可安装：

```bash
nix profile install nixpkgs#lxgw-wenkai-screen
```

### K 线与主题

- 默认 K 线周期 **15 分钟**，默认**不开启任何 MA**；在任一张图切换周期，四张图自动同步为同一周期。
- 默认 **light（浅色）**；右上角 ☀️/🌙 按钮切换 **dark / light**，选择保存在本机浏览器（`tboard_theme_v2`）。
- 左侧上下两个 K 线图，右侧卡片点击后加载到当前选中的上方/下方图表。
- 两张 K 线的十字光标、缩放和拖动各自独立，不再联动。
- 在任一张图切换周期时，另一张同步为同一周期。
- 光标移到某根 K 线时，左上角显示：时间、开/高/低/收、较前收涨跌幅、实体涨跌幅、振幅、成交量；移出后显示最新 K 线。
- 可独立开关 MA5 / MA10 / MA20 / MA60 均线，默认关闭。
- 支持对数坐标切换、适配可视范围、右键快速提醒。
- K 线优先使用 Binance 合约接口；遇到 418/429/451 限频时自动切换备用源：加密用现货 K 线，股票永续用富途对应正股/ETF，并在工具栏标出「现货备用 / 富途 US.SQQQ」。
- 在 K 线区域右键，可直接以点击位置的价格创建提醒。
- 重启后恢复上方/下方合约、同步后的 K 线周期、当前选中图表、tab、分类筛选和卡片尺寸；保存在 `localStorage: tboard_ui_v1`。
- Electron 独立窗口默认选择面积最大的外接显示器，居中启动；记住尺寸和最大化状态。强制主屏可用 `TBOARD_DISPLAY=primary`。

### 搜索与自选

顶部搜索框同时做两件事：

1. **本地过滤**：已加载的卡片按代码/名称即时过滤。
2. **官方库搜索**（约 300ms 防抖）：
   - **币安官方** `GET /fapi/v1/exchangeInfo`：美股/港股/A股/韩股/商品/盘前 TradFi 永续 + 加密永续，当前共约 **764** 个可交易合约。
   - **富途官方** `GET /api/v1.0/quote/search-quote?keyword=...`：返回美股股票/ETF，显示中文名与代码。

搜索结果分「币安官方 / 富途官方」两组：

- 点击行：如果该标的已在看板，直接打开 K 线。
- 未自选的显示「＋ 自选」，点击后立即加入自选区，**无需重启**。
- 已在自选的显示「− 移除」；自选卡片右上角也有「×」。
- 删除后右上角会提示「已移除自选：…」；`*.WATCH` 会停止订阅，内置 ref 只从自选区移除。
- 自选持久化在 `~/.config/tboard/watchlist.json`（600），重启后自动恢复。
- 自选卡片显示**完整合约代码**（`BTCUSDT` / `ETHUSDT` / `NVDAUSDT`），不是 `BTC` / `ETH` 简写。
- 卡片名称后带地区/类型标签：`美股` / `韩国` / `美国` / `港股` / `A股` / `商品` / `盘前` / `加密`。
  例如 `SKHYNIXUSDT` = SK海力士（韩国），`SKHYUSDT` = SK海力士（美国）。
- 点击自选卡片：加载到当前选中的上方/下方 K 线图；不再有底部 dock 或资讯栏。
- K 线工具栏的「币安交易 ↗」直达对应合约页
  `https://www.binance.com/zh-CN/futures/<SYMBOL>`（富途标的自动隐藏该链接）。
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

> 富途搜索接口有频率限制（10 次/30 秒），后端做了 60 秒查询缓存 + 3 秒最小间隔。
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
- 触发后：后端写入触发历史；Tboard 窗口打开时页面弹窗 + 声音 + 浏览器桌面通知。
- **K 线图上会画出价格提醒水平线**：启用中为黄色虚线，已触发为灰色点线。
- 顶栏铃铛徽标显示提醒总数；管理页可查看最近触发历史。

持久化：

- `~/.config/tboard/alerts.json`（权限 600）
- 后端每秒检查快照，即使窗口关闭也会继续监控并记录触发。
- 旧版浏览器 `localStorage: tboard_alerts_v1` 会在首次启动时自动迁移到后端。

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

右侧自选区域预留约三个卡片宽度的实时资讯栏，两个来源合并按时间倒序：

| 来源 | 接入方式 | 鉴权 | 标记 |
|---|---|---|---|
| 1ms.news | `wss://api.1ms.news/v1/ws` | 自己的 Key | `1MS` |
| EquationNews | `wss://api.eqn.news/public/ws` | 免 Key | `EQN` |

- 1ms Key 只保存在后端 `~/.config/tboard/1ms_key`（600），**不会下发到前端**，也不会进入仓库。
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
~/.config/tboard/telegram_bot_token   600
~/.config/tboard/telegram_chat_id     600
```

测试：

```bash
curl -X POST http://127.0.0.1:8765/api/telegram/test
```

如果收到「Tboard Telegram 推送测试」，说明链路正常。

### 富途美股时段（按系统时间）

后端用系统当前时间换算美东时间，显示：

| 美东时间 | 显示 |
|---|---|
| 04:00–09:30 | 盘前 |
| 09:30–16:00 | 盘中 |
| 16:00–20:00 | 盘后 |
| 20:00–04:00 | 夜盘 |
| 周末 | 休市 |

即使某个时段暂时没有盘前/盘后成交，也会按时间显示「盘前/盘后/夜盘」，不会误显示为休市。
Futu 有对应扩展成交价时优先用扩展价格，否则用最近成交价。

### 个股资讯（当前 v2 已隐藏）

资讯 API 与本地 SQLite 库仍保留（`/api/news`、`/api/news/status`），但 React v2 页面按需求**不显示资讯栏**；旧版 `/classic` 仍可查看。

- **来源**：财联社电报 + Bloomberg / CNBC / Seeking Alpha / Benzinga / CoinDesk / CoinTelegraph RSS（每 2 分钟轮询）。
- **历史存量**：启动时自动导入共享归档 `/run/media/lilei/DATATB/TradingNews/archive/*.jsonl`，
  以及参考项目 newsboard 的历史缓存（`~/.local/share/newsboard/news_cache.json` 等，存在才导入）。
- **本地库**：`/run/media/lilei/DATATB/TradingNews/tboard_news.db`（SQLite，保留 400 天；查询窗口默认 200 天）。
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
- 自定义目录/轮询：`TBOARD_NEWS_DIR=/path/to/TradingNews`、`TBOARD_NEWS_POLL_SEC=120`。

---

## 快速开始

```bash
cd ~/Documents/Tboard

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
cd ~/Documents/Tboard/web
pnpm install
pnpm build                 # 生成 web/dist
# 或：bash scripts/build-web.sh
cd ..
systemctl --user restart tboard-backend.service
# 打开窗口 / 刷新页面即可
```

开发模式（Vite 热更新 + 现有后端）：

```bash
# 终端 1：后端
cd ~/Documents/Tboard
nix develop -c uv run uvicorn app.main:app --host 127.0.0.1 --port 8765

# 终端 2：前端
cd ~/Documents/Tboard/web
pnpm dev                    # http://127.0.0.1:5173，/api 与 /ws 代理到 8765
```

> `web/dist` 被 `.gitignore` 忽略；重新 clone 或清理后需要执行一次 `pnpm build`。
> 如果 `web/dist` 不存在，`/` 会自动回退到旧版 `/classic`。

### 如何打包启动

当前采用 **React 静态前端 + FastAPI + Electron 独立窗口 + systemd**，不需要 Tauri 安装包：

1. `cd web && pnpm install && pnpm build`
2. `systemctl --user restart tboard-backend.service`
3. 后端托管 `web/dist`；`tboard-window.service` 登录后启动 **Electron 独立窗口**并加载 `http://127.0.0.1:8765/`
4. 开机自启由 systemd linger 保证
5. 手动打开窗口：`systemctl --user start tboard-window.service` 或 `cd web && pnpm desktop`

如果以后需要单文件桌面安装包，再考虑：
- **Tauri 2**：需安装 Rust，`pnpm tauri build` → AppImage/deb，Python 后端需 sidecar。
- **Electron**：可参考 `/run/media/lilei/DATATB/Tboard` 的 electron-builder 配置 → AppImage/deb。

---

## 开机自启（systemd 用户服务）

已配置并启用：
- `tboard-backend.service`：后端（`127.0.0.1:8765`），`enabled` + linger → **开机即启动**（无需登录）。
- `tboard-window.service`：登录图形会话（niri）后自动打开**独立 Electron 窗口**（加载 `http://127.0.0.1:8765/`）。

重新安装 / 查看：

```bash
cp desktop/tboard-backend.service desktop/tboard-window.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now tboard-backend.service
systemctl --user enable tboard-window.service
loginctl enable-linger "$USER"      # 后端开机启动（窗口仍需登录图形会话）
```

```bash
systemctl --user status tboard-backend.service
systemctl --user status tboard-window.service
journalctl --user -u tboard-backend.service -f
```

关闭自启：

```bash
systemctl --user disable --now tboard-backend.service
systemctl --user disable tboard-window.service
```

---

## 富途 AppKey 配置

1. 打开 <https://open.futunn.com/dashboard> → **AppKey 管理** → 创建 AppKey：
   - 签名算法选 **Ed25519**（或 RSA-SHA256）
   - 上传公钥，授权 **行情读取**（`quote:read`）；如需 A股/期货，在权限里一并勾选
2. 把 AppKey ID 与**私钥 PEM** 写入 `~/.config/tboard/futu_key.json`：

```json
{
  "app_key": "你的 AppKey ID",
  "private_key_pem": "-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----"
}
```

```bash
chmod 600 ~/.config/tboard/futu_key.json
```

> 也可用 OAuth 方式：`uv run python scripts/futu_auth.py`（浏览器授权一次，token 存 `~/.config/tboard/futu.json`）。
> 程序优先使用 AppKey，找不到时才回退 OAuth。
> 自定义路径：设置 `FUTU_KEY_PATH` / `FUTU_TOKEN_PATH`。

### 当前账户权限（2026-11-25 实测）

| 市场/品种 | 状态 |
|---|---|
| 美股个股 / ETF | ✅ 可用 |
| 港股 | ✅ 可用 |
| 美股指数 | ✅ `US..DJI` / `US..SPX` / `US..IXIC` / `US..VIX` |
| 美元指数 | ✅ `FX.USDindex` |
| 美债收益率 | ✅ `US..TYX` / `US..TNX`（×10，显示为 %） |
| A股 | ❌ 无权限（面板会提示；开通后自动出数） |
| 美股期货（ES/NQ/YM/VX/GC） | ⚠️ 合约有效，但无 CME 行情权限（当前隐藏） |

- **VIX / 美元 / 股指** 当前用 ETF 代理：`VIXY` / `UUP` / `SPY` / `QQQ` / `DIA` / `IWM`。
- **真·股指期货**用顶部 TradingView Ticker Tape 对照。
- 开通期货权限后，把 `config/sources.yaml` 里对应 symbol 改为 `US.ESmain` / `US.NQmain` / `US.YMmain` / `US.RTYmain` 即可切真值。
- 开通 A股 权限后，`SH.600519` / `SZ.000001` 自动出数。

运行探测：`uv run python scripts/probe_futu.py`（输出各市场可用性与期货权限）。

---

## 配置

| 文件 | 作用 |
|---|---|
| `~/.config/tboard/futu_key.json` | 富途 AppKey + 私钥（600，勿提交） |
| `~/.config/tboard/watchlist.json` | 用户自选（600，自动写入；格式见 `app/watchlist.py`） |
| `config/watchlist.yaml` | 展示分组、自选股、`prominent`（顶部定盘重点项） |
| `config/sources.yaml` | 展示项 → 数据源 + 富途代码 + 质量/代理元数据 |
| `config/us_perps.yaml` | 币安美股永续清单（ticker + 中文名），用于 `/futures` 页面 |

改完配置重启后端生效。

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

- **富途**：`POST /api/v1.0/quote/snapshot` 批量取数，2.5s 轮询（≈24 次/分钟，低于入口 100/分钟）；Ed25519 签名。
- **币安美股永续**：`markPrice@1s` + `aggTrade` 实时，24h 涨跌用一次批量 `/fapi/v1/ticker/24hr`；96 个知名美股。
- **Binance WS 已拆分**（2026-03）：`/public`（bookTicker）与 `/market`（markPrice、aggTrade），旧端点只收 public。
- 基差 = 永续标记价 − 现货价，在 `store` 中派生。
- NixOS 上 `websockets` 必须用 certifi CA bundle。

---

## 目录

```
web/                 React 19 + TS + Vite 前端（root 托管 web/dist；/classic 为旧版）
  src/App.tsx        主布局：左侧上下双 K 线 + 右侧自选卡片
  src/Chart.tsx      Lightweight Charts 3m/无 MA
  src/AlertModal.tsx 价格/涨跌幅提醒
  src/store.ts       Zustand + WebSocket/自选/主题
app/
  main.py            FastAPI + WebSocket + /healthz + web/dist 托管
  config.py          .env + YAML 配置加载
  models.py          Tick / SourceStatus
  store.py           快照合并 + 新鲜度 + 基差派生
  futu_auth.py       富途 AppKey 签名 / OAuth token
  search.py          币安 exchangeInfo + 富途 search-quote 官方搜索
  watchlist.py       用户自选持久化（~/.config/tboard/watchlist.json）
  news/              个股资讯：symbols.py（代码识别）/ feeds.py（RSS+财联社）/ store.py（SQLite）/ collector.py（轮询）
  sources/
    base.py          DataSource 抽象 + certifi SSL
    binance_ws.py    WS 连接（重连/重订阅/状态）
    binance_futures.py  加密永续
    binance_spot.py     现货（算基差）
    futu_quotes.py      美股/ETF/港股（快照轮询）
  static/            futures.html / futures.js / futures.css / style.css / vendor/lightweight-charts.js
config/              watchlist.yaml / sources.yaml / us_perps.yaml
scripts/             probe_binance.py / probe_futu.py / futu_auth.py / news_query.py / build-web.sh / run.sh / open-window.sh
desktop/             tboard-backend.service / tboard-window.service / tboard.desktop
docs/FINDINGS.md     探测与实测结论
tests/               单元测试
```

---

## 常见故障

| 现象 | 处理 |
|---|---|
| 页面全灰、显示"界面离线/数据源断线" | 检查后端 `healthz`、WebSocket 和代理；查看 `logs/server.log` |
| 富途红色、美股空白 | 检查 `~/.config/tboard/futu_key.json` 与 AppKey 权限；先跑 `probe_futu.py` |
| 旧版 `/classic` 资讯为空 | 查看 `curl 127.0.0.1:8765/api/news/status`；确认数据盘已挂载、资讯源无报错 |
| 搜索无币安结果 | 当前代理节点被 Binance 限制（HTTP 451）或节点超时；换非美国节点（日本/新加坡/香港） |
| 搜索无富途结果 | 富途搜索限频 10 次/30 秒；稍等重试，或检查 Futu AppKey |
| A股显示"无权限" | 在富途 AppKey/账户开通 A股 行情 |
| 图表/期货 Ticker Tape 空白 | 无外网或 TradingView 不可达；8 秒后显示提示，其余面板不受影响 |
| Wayland 窗口异常 / 只有外框空白 | 默认已使用核显，避免 Niri + NVIDIA render-node 合成空白；如仍异常重启 `tboard-window.service` |
| 想尝试独显低 CPU 模式 | `TBOARD_GPU=nvidia scripts/open-window.sh`；部分 Niri/Wayland 组合会出现空白，此时改回默认核显 |

---

## 验收状态

- 加密：BTC/ETH 永续 + 资金费率/倒计时/持仓量/基差/多空比；单元测试通过。
- 美股：Mag7 + AI 硬件（盘前/盘后标记）；富途 Ed25519 实测通过。
- 搜索：币安官方 `exchangeInfo` + 富途官方 `search-quote`，结果可直接加/减自选，重启保留。
- 提醒：后端常驻监控价格与 2/5/15/30/60 分钟涨跌幅，支持重复触发/冷却、触发历史；窗口打开时弹窗 + 声音 + 浏览器通知。
- 时段：富途美股按系统时间显示盘前/盘中/盘后/夜盘，周末休市。
- 时钟：顶栏本地/美东/UTC，按系统时间每秒换算（含夏令时）。
- 资讯：API/SQLite 保留；React v2 页面已隐藏资讯栏（旧版 `/classic` 可查看）。
- 主题：默认浅色，右上角 ☀️/🌙 切换 dark/light，持久化到本机浏览器。
- K 线：默认 **3 分钟**、默认**不开启任何 MA**；只联动周期，十字光标/缩放各自独立，周期随界面设置恢复。
- 顶栏：币安永续/现货/美股三路连接状态，断线时显示红色。
- 自选卡片：价格变化时红/绿闪烁；数据源断开/无数据/界面离线时整卡灰化，延迟显示黄色状态，休市轻微变淡。
- K 线周期联动（十字光标/缩放独立）、右键快速提醒、自定义分组/折叠/置顶/批量操作、卡片尺寸偏好、Electron 窗口位置尺寸记忆。
- 布局：自选（成交额倒序）+ 富途美股；已移除币安 96 卡片区和旧爆仓信息。
- 桌面：`run.sh` 一键启动；`desktop/` 提供 .desktop 与 systemd 模板。
