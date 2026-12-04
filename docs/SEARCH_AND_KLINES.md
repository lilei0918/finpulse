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

## 3. 正股 K 线（统一源）

| 市场 | 1m–4h 盘中 | 1d / 3d / 1w / 1M |
|---|---|---|
| A股 | 腾讯 | 腾讯 |
| 美股 / 港股 | **Yahoo** | **Yahoo** |

- **统一规则**：美股/港股所有周期统一走 Yahoo，避免同一标的在 1d 显示腾讯、4h 显示 Yahoo。
- 原因：腾讯美股/港股只有日/周/月线，盘中 K 线接口不可用（实测 `mkline` 对 US/HK 返回 param error）；腾讯仍负责实时报价/搜索/个股详情；盘前盘后由新浪扩展行情提供。
- A股继续由 `cn_stock` 走腾讯，保持原生实时性。
- `/api/klines` 返回值：A股 `x-tboard-kline-source: cn-tencent`；美股/港股 `global-yahoo`。
- 图表状态栏显示「腾讯」（A股）/「Yahoo」（美股/港股）；加载中或失败显示「—」，不再拿报价源冒充 K 线源。
- Yahoo 盘中区间限制：1m 用 5d，5m/15m/30m 用 60d（3mo 会 422），1h 用 2y。
- 日/周/月/3d/1y 用 `period1=0&period2=now` 拉全历史；Yahoo 的 `range=max` 会退化成 170 个季度点，导致 1d/1w/1M 完全相同（已修复并有测试）。

## 4. 验证

- `pytest`：449 passed（新增腾讯搜索解析、动态现货存取、统一 Yahoo K 线、盘前盘后解析）
- `npm run test:static`：88 passed
- `tsc` / `vite build` 通过
- 实测：搜索「腾讯」返回合约 + 00700/01698/TCEHY 等正股；`01698.HK` 加入自选后立即出现，K 线统一为 `global-yahoo`，重启后仍在。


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


## 7. 盘前 / 盘后涨跌幅（自动）

数据获取：

- 美股扩展时段用**新浪** `hq.sinajs.cn/list=gb_<ticker>`：字段 21–23 为扩展时段最新价/涨跌额/涨跌幅，字段 24 为扩展时段北京时间串。
- 后端 `GlobalStockSource` 只在 `session_for("us")` 为 `pre`/`post` 时拉取（10 秒缓存），按「扩展价 / 常规收盘价 − 1」重算同口径涨跌幅，写入 `tick.extra.extended = {session, price, change_pct, regular_price, ts}`。
- 常规时段/休市返回 `null`，不会把上一交易日的盘后数据当成当前值。

前端展示：

- **K 线图头部**：价格旁显示 `盘前 +0.95%` / `盘后 -0.69%`，颜色按涨跌。
- **自选列表右侧涨跌幅**：盘前/盘后时该列自动显示 `盘前/盘后` 标签 + 扩展涨跌幅；鼠标悬停可看常规收盘涨跌幅。常规时段自动恢复 24h 涨跌幅。
- 卡片（全部页）同样显示扩展标签。
- 交易时段来自 `/api/market-sessions` 同一套规则（美东 04:00–09:30 盘前、16:00–20:00 盘后）。


## 8. 本轮体验修复（2026-12-04）

- **K 线标题中文名**：A股/美股/港股正股图头显示 `贵州茅台 / 英伟达 / 腾讯控股`，不再只显示代码；代码保留在 title 提示中。
- **健康徽标范围**：只对币安加密 K 线显示「数据健康 / 缺 N 根」。股票是 Yahoo 交易日数据、TradFi 合约有休市缺口，按币安 24/7 口径会误报缺失，已隐藏。
- **收藏页分组**：收藏页显示全部自选，并按“我的分组”中的移动结果分段（默认「收藏」+ 自定义分组）；列表模式有分组标题，卡片模式仍平铺。
- **资讯语音播报**：设置 → 资讯语音播报 → 开启后，新收到的 1ms/EQN 标题由后端合成：
  - 首选 **Edge TTS**（默认 `zh-CN-YunyangNeural`，可选 Yunxi/Yunjian/Xiaoxiao/Xiaoyi，默认语速 `+15%`）
  - Edge 失败时自动回退 **Kokoro 82M + Sherpa-ONNX** 本地模型（需 `uv sync --extra tts-local` 并运行 `scripts/setup_kokoro_tts.py`）
  - 两者都失败时前端回退浏览器 `SpeechSynthesis`
  - 结果缓存到 `cache/tts`，播报队列最多 5 条
- **Windows 盘前盘后兜底**：`tzdata` 显式写入 PyInstaller；新浪扩展行情失败/为空时回退 CNBC `ExtendedMktQuote`，避免 Win11 上盘前盘后为空。
