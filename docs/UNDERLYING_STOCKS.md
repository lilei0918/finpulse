# 合约正股联动（美股 / 港股 / A股）

日期：2026-12-04

## 做了什么

把自选里美股/港股/A股 TradFi 合约对应的**正股**加入自选，并让正股跟随合约所在的自定义分组：

- 新增正股展示项：`config/sources.yaml` 的 `underlying_stocks` 段（美股/港股用 `global_stock`，A股用 `cn_stock`）。
- 注册到展示/分组：`config/watchlist.yaml` 的「美股/港股现货」与 A股列表。
- 加入自选：`~/.config/finpulse/watchlist.json`（旧目录为 `~/.config/tboard`）的 `refs` 与 `order`。
- 分组跟随：前端 `web/src/groups.ts` 在读取分组时，按 `web/src/underlying-map.generated.json` 把正股补进合约所在分组；只补空缺，不覆盖用户手动调整。
- 生成脚本：`scripts/link_underlying_stocks.py`（默认预演，`--apply` 写入；自动备份 `.bak-<时间>`）。

## 覆盖范围

- 美股：`AAPL.US`、`MSFT.US`、`NVDA.US`、`TSLA.US`、`AMD.US`、`AVGO.US`、`GOOGL.US`、`AMZN.US`、`META.US`、`MSTR.US`、`MU.US`、`SMCI?` 等（以脚本输出为准）。
- 港股：`0700.HK`（腾讯）。
- A股：`300308.SZ`（中际旭创）。
- 排除：OpenAI/MiniMax/智谱/宇树/SpaceX 等无公开正股或私有公司，避免生成假代码。
- `ANTUSDT`（Anthropic）已确认有美股正股 `ANT.US`，已加入（新股/次新股历史只有 10+ 天，K 线用腾讯）。
- 同一正股对应多个合约（WATCH/PERP）时只加一次。

## 使用

新增/删除自选合约后如需重新同步：

```bash
.venv/bin/python scripts/link_underlying_stocks.py            # 预演
.venv/bin/python scripts/link_underlying_stocks.py --apply    # 写入并备份
systemctl --user restart finpulse-backend.service             # 让新展示项/订阅生效
```

刷新浏览器后，原有分组里会自动出现对应正股；若你已手动给正股分过组，脚本/迁移不会覆盖。

## 限制

- 正股行情复用 `global_stock` / `cn_stock`：腾讯实时报价 + Yahoo K 线；延迟/休市以数据源为准。
- 正股 K 线健康徽标目前按 `futures` 查询（与股票现货来源不同），可能显示 `数据健康 —`；不影响价格与 K 线。
- 港股/A股映射只覆盖有明确代码的合约；私有公司不生成占位。
