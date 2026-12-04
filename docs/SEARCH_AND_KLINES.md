# 搜索 / 加自选 / 正股 K 线（2026-12-04）

## 1. 搜索

`/api/search?q=...` 现在并发查两个源：

| 源 | 范围 | 接入 |
|---|---|---|
| Binance exchangeInfo | 加密永续 + TradFi 美股/港股/A股/商品/盘前合约 | 原有 `search_binance` |
| 腾讯 smartbox | 美股（GP/ETF）、港股（GP）、A股（GP-A）现货 | 新增 `search_tencent` |

- 腾讯返回 `v_hint="市场~代码~名称~拼音~类型"`，只保留 `GP` / `ETF` / `GP-A`；权证、基金、指数不导入。
- 网络失败时单源失败不影响另一源，返回 `errors` 字段。
- 搜索框占位提示：`搜索代码 / 名称（币安 + 腾讯美股/港股/A股）`。
- 实测耗时约 60ms（Binance exchangeInfo 有 1h 缓存）。

## 2. 加入自选

- 已注册的合约/现货：走 `ref`，只追加分组，不重订阅；通常 <5ms。
- 搜索到的**新现货**（如 `01698.HK`）：
  - 写入 `watchlist.json` 的新 `stocks` 数组（source/symbol/market/label/key）；
  - `config._load_user_watchlist` 启动时合并为 DisplayItem；
  - `global_stock` / `cn_stock` 的 `add_item` 只追加轮询列表，请求立即返回；
  - 下一轮报价（≤3s）自动出现，重启后仍保留。
- 搜索到的**新合约**（Binance 动态 `*.WATCH`）：
  - 先写自选并注册展示项，`add_item` 的 WS 重订阅/REST 快照放到后台任务；
  - 接口不再等待网络，UI 立即关闭并显示「加入中…」。
- 删除动态现货会同步移除展示项、行情订阅和 `stocks` 记录。

## 3. 正股 K 线

| 市场 | 1d / 3d / 1w / 1M | 盘中周期 |
|---|---|---|
| A股 | 腾讯（原有 `cn_stock`） | 腾讯（原有） |
| 港股 | 腾讯优先（最多 320 根） | Yahoo（腾讯盘中接口不支持港股） |
| 美股 | 腾讯优先（先用实时报价解析 AAPL.OQ/SOXL.AM 交易所后缀，最多 320 根） | Yahoo |

- `/api/klines` 对 `global_stock` 返回 `x-tboard-kline-source: global-tencent` 或 `global-yahoo`；图表状态栏显示「腾讯 / Yahoo」。
- 美股必须带交易所后缀（`AAPL.OQ` / `SOXL.AM`），代码会先从腾讯实时报价解析并缓存 24h；解析失败或历史不足 30 根时回退 Yahoo。
- 港股/美股 1d 请求 5000 根时腾讯只给 320 根，这是腾讯免费接口上限；需要更长历史可改用 Yahoo（代码里可把阈值调大）。

## 4. 验证

- `pytest`：444 passed（新增腾讯搜索解析、腾讯/Yahoo 回退、动态现货存取、美股后缀解析）
- `npm run test:static`：85 passed
- `tsc` / `vite build` 通过
- 实测：搜索「腾讯」返回合约 + 00700/01698/TCEHY 等正股；`01698.HK` 加入自选后立即出现，K 线为 `global-tencent`，重启后仍在。


## 5. 个股信息看板（2026-12-04）

自选列表底部速览卡已接入腾讯正股字段（美股/港股/A股）：

- 今开 / 昨收 / 最高 / 最低
- 成交额 / 成交量 / 换手率 / 振幅
- PE / PB / 总市值 / 流通市值
- 52 周高 / 低
- 合约仍显示 OI / 费率 / 标记 / 指数

字段缺失自动隐藏，货币按 `USD/HKD/CNY` 显示为 `$ / HK$ / ¥`。

## 6. 四图顶部工具栏

- 顶部周期改为 **1m 3m 15m 1h 4h 8h 1d 1w 1M** 九个内联按钮，不再用下拉。
- 点击任一周期 → 四图一起切换；图内周期条只改当前图。
- 移除了冗余的「图表布局」下拉：监控默认四图，分析固定单图，双击图卡切换单图/四图。
