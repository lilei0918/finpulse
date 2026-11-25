# Tboard · 只读行情看板

在 NixOS（Wayland，flakes）上运行的桌面行情看板。**只读**：不实现、不调用、不暴露任何下单 / 撤单 / 划转函数。

- 加密（主战场）：BTC / ETH 永续价格、涨跌、资金费率 + 结算倒计时、持仓量、基差、多空比。
- 宏观定盘（顶部，最醒目）：VIX、美元指数（UUP 代理）、道指 / 标普真值、标普 / 纳指期货代理；
  另附 TradingView 股指期货 Ticker Tape（ES / NQ / YM / RTY，非本机行情）。
- 美股（Mag7 + AI 硬件）与 A 股自选：Longbridge（**需先续期凭证**，详见下文）。
- 主图：TradingView Advanced Chart，点击任意品种切换。

---

## 安全

- 密钥只放 `.env`（已加入 `.gitignore`），绝不进代码 / 日志 / 前端。
- 后端只监听 `127.0.0.1:8765`。
- Binance 公共行情无需 Key；`.env` 中的 Key 仅备用（读取权限 + IP 白名单）。
- Longbridge 只用行情接口，代码中不存在任何交易调用。

---

## 快速开始

```bash
cd ~/Documents/Tboard

# 1. 进入开发环境（提供 python312 / uv / chromium / curl / jq）
nix develop

# 2. 安装依赖
uv sync

# 3. 配置密钥
cp .env.example .env
#   填入 Longbridge 三项；Binance 可留空
chmod 600 .env

# 4. 启动（后端 + Chromium app 窗口）
bash scripts/run.sh
```

只启动后端（用于调试）：

```bash
nix develop -c uv run uvicorn app.main:app --host 127.0.0.1 --port 8765
```

浏览器直连：<http://127.0.0.1:8765> ；健康检查：<http://127.0.0.1:8765/healthz> 。

---

## 配置

| 文件 | 作用 |
|---|---|
| `.env` | 密钥（`LONGBRIDGE_*`、可选的 `BINANCE_*`） |
| `config/watchlist.yaml` | 展示分组、自选股、标签 |
| `config/sources.yaml` | 每个展示项 → 数据源 + 源内符号 + 质量/代理元数据 |

改完配置后重启后端即可生效。

### 质量标签

| 标签 | 含义 |
|---|---|
| `realtime` | 实时（交易时段内） |
| `proxy` | 代理品种（例如用 SPYUSDT 永续代理标普500），界面注明代理名称 |
| `delayed` | 延迟 |
| `stale` | 过期（超阈值未更新），格子变灰并显示延迟秒数 |
| `closed` | 休市（不计为过期） |

配色：加密 / 美股默认**绿涨红跌**，A 股默认**红涨绿跌**，每个板块标题旁有标注。

---

## 数据源与实现要点（详见 `docs/FINDINGS.md`）

- **Binance 2026-03 起 WS 拆分为 `/public` 与 `/market` 两个路由端点**，未带路由的旧连接只收 `/public` 流。本项目按流类型分别连接：
  - `/public`：`bookTicker`
  - `/market`：`markPrice@1s`、`aggTrade`、`!forceOrder@arr`
- REST 轮询（免签名）：`premiumIndex`、`openInterest`、`/futures/data/*`（多空比）、`ticker/24hr`。
- 基差 = 永续标记价 − 现货价，在 `store` 中派生。
- NixOS 上 `websockets` 必须用 `certifi` 的 CA bundle（见 FINDINGS §1.5）。

---

## Longbridge 凭证

当前 `.env` 已配置可用的 API Key（`LONGBRIDGE_APP_KEY / APP_SECRET / ACCESS_TOKEN`），`/healthz` 中 `longbridge` 应为 `connected`。

若日后过期（探测报 `401003 token expired`），二选一：

1. 打开 <https://open.longbridge.com> → OpenAPI → 密钥管理 → **重新生成 Access Token**，填入 `.env`；
2. 或终端运行 `longbridge auth login` 走 OAuth（本项目同时支持两种认证）。

续期后重启后端，并可运行：

```bash
uv run python scripts/probe_longbridge.py   # 重跑探测
```

> 账户区域 CN。若续期后报区域错误，可在 `app/sources/longbridge_quotes.py` 的 `Config.from_apikey(...)` 指定
> `http_url="https://openapi.longbridge.cn"` 等 CN 端点。

---

## 目录

```
app/
  main.py            FastAPI + WebSocket + /healthz
  config.py          .env + YAML 配置加载
  models.py          Tick / SourceStatus / Liquidation
  store.py           快照合并 + 新鲜度 + 基差派生
  sources/
    base.py          DataSource 抽象 + certifi SSL
    binance_ws.py    WS 连接（重连/重订阅/状态）
    binance_futures.py  加密永续（WS+REST）
    binance_spot.py     现货（算基差）
    proxy_sources.py    TradFi 永续代理
    longbridge_quotes.py 美股/A股（推送订阅）
  static/            index.html / app.js / style.css
config/              watchlist.yaml / sources.yaml
scripts/             probe_binance.py / probe_longbridge.py / run.sh
docs/FINDINGS.md     探测与实测结论
tests/               单元测试
```

---

## 常见故障

| 现象 | 处理 |
|---|---|
| 页面全灰、显示"数据延迟" | 检查网络 / Binance 可达性；查看 `logs/server.log` |
| 长桥红色、美股/A股空白 | 凭证过期，按上文续期 |
| 图表区空白 | 无外网或 TradingView 被墙；8 秒后显示失败提示，其他面板不受影响 |
| `nix develop` 首次很慢 | 首次需下载 nixpkgs 与 chromium，之后走缓存 |
| Wayland 下窗口异常 | `run.sh` 已加 `--ozone-platform=wayland`；置顶/固定工作区由合成器规则实现 |

---

## 验收状态

- 阶段 0：Binance 与 Longbridge 均已实测通过（结论见 FINDINGS）。
- 阶段 1：BTC/ETH 永续 + 资金费率/倒计时/持仓量/基差/多空比 + 源状态条；单元测试通过。
- 阶段 2：三栏布局 + TradingView 主图 + 加载失败提示。
- 阶段 3：长桥美股（Mag7 + AI 硬件，含盘前/盘后标记）与 A 股自选已接入。
- 阶段 4：道指/标普/VIX 真值（长桥）+ 美元指数 UUP 代理 + 纳指 QQQ/TQQQ 代理 + 24h TradFi 永续。
- 阶段 5：`run.sh` 一键启动（后端就绪检测 + 窗口拉起 + 退出清理）；`desktop/` 提供 .desktop 与 systemd 模板。
