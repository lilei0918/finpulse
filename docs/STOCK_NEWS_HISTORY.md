# 个股历史资讯模块（2026-12-05）

## 目标与入口

在热力图工作区打开个股后，K 线下方由原来的整宽「个股信息」拆为左右两栏：

- 左 1/2：现有 `InstrumentDetails`（简况、行业、概念、52 周、市值、成交、合约指标）。
- 右 1/2：`StockNewsPanel`（Google News 历史资讯）。

股票/合约切换时资讯面板同步切换；旧请求通过 request id + active symbol 双重校验丢弃，不会串到新股票。

## 数据源与媒体白名单

只允许以下核心媒体入库；Google RSS 的 `source:` 查询并不严格，因此服务端按 `<source>` 再做 canonical 过滤，非白名单直接丢弃。

**英文：** Reuters、Bloomberg、WSJ、Financial Times、CNBC、Yahoo Finance、MarketWatch、Barron's、Benzinga、Seeking Alpha、Investing.com、Nikkei Asia、The Information、DigiTimes、SemiAnalysis。

**中文（14 家，已按要求移除雪球）：** 财联社、华尔街见闻、财新网、第一财经、证券时报、东方财富、新浪财经、界面新闻、每日经济新闻、智通财经、格隆汇、富途资讯、集微网、科创板日报。

合计 **29 家**。

Google News RSS Search，无 API Key：

- 美国英文版：`hl=en-US&gl=US&ceid=US:en`
- 中国大陆简体版：`hl=zh-CN&gl=CN&ceid=CN:zh-Hans`

2026-12-05 实测两版均可用。中国大陆版 `CN:zh-Hans` 对常见中文公司名和股票代码均返回中文结果；英文关键词也会返回部分英文原文，因此数据库同时记录 `region`（地区版本）和实际文章语言 `lang`。

## 后端结构

### `app/news/history.py`

- `parse_rss`：解析 `item/title/link/guid/pubDate/description/source`。
- `query_terms`：US 从现有 `symbol_aliases()` 取代码、英文名、中文别名；A/HK 使用面板传来的中文名称+数字代码，并记录 `market`。
- `HistoryNewsStore`：与现有资讯库共用 SQLite 文件，独立连接与表：
  - `stock_news`：文章主表，`published_at` 毫秒/秒统一为 Unix 秒；`ORDER BY published_at DESC, id DESC`。
  - `stock_news_symbols`：文章与多个股票的多对多关联。
  - `stock_news_windows`：每个 symbol/地区/日期窗口的抓取时间、条数、是否封顶、错误。
  - `stock_news_meta`：最近同步时间、最后错误、覆盖起始时间。
- 历史数据永久保留，不参与现有实时资讯的 400 天清理。
- 旧文章通过 `dedupe_key`（标准化标题+媒体）去重；同一文章可关联多个股票；不同媒体的相似标题保留，前端「隐藏相似」按 `event_key` 在展示层折叠。
- 严格时间排序只在 SQL 层完成，不按抓取时间/Google 返回顺序替代。

### 动态时间分片

`HistoryNewsService` 首次回补 30 天：

1. 从最新一天向前以 7 天窗口查询，两地区并行/顺序抓取。
2. 单窗口 ≥90 条时二分，最小到 1 天。
3. 每个窗口成功/失败都写 `stock_news_windows`；1 天仍 ≥90 条记录 capped，用于后续覆盖率复盘。
4. 首次回补部分窗口失败且此前无成功同步时，不把 `last_sync_at` 设为当前，下一次进入会重试缺失窗口。
5. 之后只增量检查最近 3 天，15 分钟内不重复检查；手动刷新才强制完整回补。
6. 每 100 条 RSS 结果最多返回 100 条，不宣称完整覆盖 Google News。

`parse_rss` 在 `asyncio.to_thread` 执行；HTTP 使用共享 `app.state.http`，并发 semaphore=4，429/403/网络/解析错误记录到窗口与 meta，不伪造空结果。

### API

- `GET /api/news/history?symbol=NVDA&days=30&limit=100&offset=0&lang=all&q=&direct=false&hide_similar=false`
  - 本地优先返回；同时 `service.ensure()` 启动后台回补。
  - 返回 total/en_count/zh_count/last_sync_at/coverage_start/refreshing/status/last_error/items。
- `POST /api/news/history/refresh`：强制当前股票完整回补。
- `GET /api/news/history/status`：同步状态与覆盖。

## 前端

`web/src/components/StockNewsPanel.tsx`：

- 默认 30 天；时间范围 24h/3d/7d/14d/30d。
- 语言全部/英文/中文；关键词；仅直接相关；隐藏相似。
- 显示精确时间、相对时间、语言、媒体、Google 原文链接；媒体名称可直接点击打开该媒体网站（`source_url` 优先，旧数据用白名单域名兜底）。
- 标题和「打开原文」图标打开 Google News 文章聚合页，聚合页再进入发布者文章；媒体名打开发布者首页。
- 当前股票每 15 分钟自动检查；后台 `refreshing` 时 3 秒轮询一次；手动刷新。
- 错误不伪装为空态；后台部分窗口失败显示错误和重试。
- 新闻行「图」按钮把发布时间定位到当前 K 线附近；不改变文章时间。

## 实测记录（2026-12-05）

| 股票 | 近 1 天英文版（白名单） | 近 1 天中文版（白名单） |
|---|---:|---:|
| NVDA | 14 | 7 |
| TSLA | 6 | 1 |
| AVGO | 1 | 0 |
| MU | 7 | 0 |
| TSM | 1 | 2 |
| MSFT | 2 | 1 |
| AMD | 0 | 1 |
| AAPL | 4 | 1 |

NVDA 30 天白名单回补：约 1649 条（EN 965 / 中文 684，持续增量更新），覆盖 2026-11-06 至 2026-12-05；API 首条发布时间 13:20:32 UTC，严格 DESC。110 个窗口记录，58 个 1 天窗口被原始 RSS 100 条上限封顶，说明 Google News 单日热股仍可能遗漏。A股贵州茅台、港股腾讯控股 7 天也分别回补到 10 条和 6 条白名单资讯，证明三市场均走通。

## 已知限制

- 仅保存 Google News 跳转链接；未稳定解析发布者原始 URL。
- 严格白名单显著减少结果量；Google News 每窗口最多约 100 条，1 天热股仍会封顶。
- 不翻译英文标题（按本次需求「不需要翻译英文资讯」）；只展示原文标题；`lang` 为实际语言。
- Google News RSS 单次最多约 100 条；1 天窗口仍可能封顶，不能保证完全覆盖。
- 首次回补热门股票请求较多，界面立即展示本地数据并后台继续；没有固定 100 条总量上限。
- 当前 UI 使用分页列表（每页 100），未引入虚拟列表；3000+ 条历史仍靠分页控制 DOM。
- 重复日程/资讯的语义聚合仍是展示层折叠，不是事实核查或事件因果判断。
- Windows/macOS/60 分钟长稳未在本轮验证。
