/**
 * 合约正股联动门禁：
 * - 生成映射包含美股/港股/A股代表；
 * - 正股已注册到 sources/watchlist；
 * - 前端按映射把正股加入合约所在自定义分组。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const read = (p) => fs.readFileSync(path.join(root, p), "utf8");
const map = JSON.parse(read("web/src/underlying-map.generated.json"));
const groups = read("web/src/groups.ts");
const sources = read("config/sources.yaml");
const watch = read("config/watchlist.yaml");

test("合约到正股映射覆盖美股/港股/A股", () => {
  assert.equal(map["NVDAUSDT.PERP"], "NVDA.US");
  assert.equal(map["TSLAUSDT.PERP"], "TSLA.US");
  assert.equal(map["TENCENTUSDT.WATCH"], "0700.HK");
  assert.equal(map["ZHONGJIUSDT.WATCH"], "300308.SZ");
  assert.ok(Object.keys(map).length >= 30);
});

test("正股已注册来源与自选展示", () => {
  for (const key of ["TSLA.US", "0700.HK", "300308.SZ"]) {
    assert.match(sources, new RegExp(`\\n  ${key.replace(".", "\\.")}:`));
    assert.match(watch, new RegExp(`key: ${key.replace(".", "\\.")}`));
  }
});

test("自定义分组跟随合约", () => {
  assert.match(groups, /underlying-map\.generated\.json/);
  assert.match(groups, /applyUnderlyingGroups/);
  assert.match(groups, /assignments\[stockKey\] = group/);
});

test("搜索合并腾讯现货并可直接加入自选", () => {
  const app = read("web/src/App.tsx");
  const types = read("web/src/types.ts");
  assert.match(types, /source: "binance" \| "futu" \| "stock"/);
  assert.match(app, /it\.source === "stock"/);
  assert.match(app, /payload\.exchange = it\.exchange/);
  assert.match(app, /添加中|加入中/);
  assert.match(app, /腾讯美股\/港股\/A股/);
});

test("个股详情卡展示腾讯估值/成交/52周字段", () => {
  const details = read("web/src/components/SymbolDetails.tsx");
  for (const field of ["extra.open", "extra.pe_ttm", "extra.pb", "extra.amplitude", "extra.high_52w", "extra.float_mcap"]) {
    assert.match(details, new RegExp(field.replace(".", "\\.")));
  }
  const quote = read("app/sources/stock_global.py");
  assert.match(quote, /"high_52w": _num\(fields\[48\]\)/);
  assert.match(quote, /"float_mcap"/);
});

test("盘前/盘后涨跌幅展示", () => {
  const chart = read("web/src/Chart.tsx");
  const app = read("web/src/App.tsx");
  const css = read("web/src/styles.css");
  const ext = read("web/src/extended.ts");
  for (const source of [chart, app]) assert.match(source, /extendedOf|extendedOfWatch/);
  assert.match(chart, /className=\{`quote-ext/);
  assert.match(app, /className="ext-tag"/);
  assert.match(css, /\.ext-tag \{/);
  assert.match(css, /\.quote-ext \{/);
  assert.match(ext, /session !== "pre"/);
  // 收盘价与盘前/盘后价要同时在图上出现，但必须能区分：
  // 收盘价 = 涨跌色实线 + 涨跌色轴标签；扩展时段 = 中性灰虚线 + 灰底轴标签 + 只写时段名。
  const line = chart.match(/createPriceLine\(\{[\s\S]{0,500}?\}\)/g)?.find((block) => /price: extended\.price/.test(block));
  assert.ok(line, "扩展时段价线应存在");
  assert.match(line, /axisLabelVisible: true/, "扩展时段价线必须有轴标签");
  assert.match(line, /axisLabelColor: p\.extLabelBg/, "扩展时段标签用固定灰底");
  assert.match(line, /axisLabelTextColor: p\.extLabelText/, "扩展时段标签用白字");
  assert.match(line, /title: ""/, "画布上不得出现「盘前/盘后」文字");
  assert.doesNotMatch(line, /extendedLabel/, "价线不得再引用时段名");
  assert.match(chart, /priceLineVisible: false[\s\S]{0,80}lastValueVisible: false/, "默认滞后价格线应关闭");
  // 需求最终态（2026-12-10 三次确认）：
  // 右侧价格坐标完整保留；现价线保留（只要线+价格，不要「现价」二字）；
  // 区间高/低用原生价格线标在轴上。
  assert.match(chart, /createPriceLine/, "实时现价线必须存在");
  assert.doesNotMatch(chart, /title: "现价"/, "不得再出现「现价」文字");
  assert.match(chart, /title: ""/, "现价线标题应为空");
  assert.doesNotMatch(chart, /textColor: "transparent"/, "右侧刻度必须可见");
  // 高/低价沿用**原方案**：图表内浮动文字（chart-extreme），不用原生价格线
  assert.match(chart, /chart-extreme high/, "高点应使用原 chart-extreme 标签");
  assert.match(chart, /chart-extreme low/, "低点应使用原 chart-extreme 标签");
  assert.doesNotMatch(chart, /extremeLineRef/, "不应再有 High/Low 原生价格线");
});

test("全部页：动态正股市场兜底、正股优先排序、删除入口可见", () => {
  const app = read("web/src/App.tsx");
  const css = read("web/src/styles.css");
  assert.match(app, /const marketBucket =/);
  assert.match(app, /item\.source === "cn_stock" \|\| item\.market === "cn"/);
  assert.match(app, /const typeRank =/);
  assert.match(app, /typeRank\(a\) - typeRank\(b\) \|\|/);
  assert.match(app, /name: "正股"/);
  assert.match(app, /name: "合约 \/ 永续"/);
  assert.match(css, /12px 12px/);
  assert.match(app, /wl-remove \$\{showRemove \? "always" : ""\}/);
  assert.match(css, /\.wl-remove\.always/);
  assert.doesNotMatch(app, /恢复隐藏/);
  assert.match(app, /const deleteFromAll =/);
  assert.match(read("web/src/hidden.ts"), /pruneHidden/);
  assert.match(app, /aria-label=\{showRemove \? "删除"/);
});

test("K线标题中文名 / 健康徽标范围 / 收藏分组 / 语音播报", () => {
  const chart = read("web/src/Chart.tsx");
  const app = read("web/src/App.tsx");
  const prefs = read("web/src/prefs.ts");
  const voice = read("web/src/components/NewsVoice.tsx");
  assert.match(chart, /item\.source === "cn_stock" \|\| item\.source === "global_stock"[\s\S]{0,80}?item\.label/);
  assert.match(chart, /chart-sector/);
  assert.match(chart, /fetchExtended/);
  assert.match(chart, /session-tag/);
  assert.match(chart, /createPriceLine/);
  assert.match(read("web/src/api.ts"), /export async function fetchExtended/);
  assert.match(read("web/src/styles.css"), /container: watch-panel \/ inline-size/);
  // 数值列改固定 px（84/54/112），不再用 minmax(…, 10ch/auto) 这类会被内容撑开的轨道。
  assert.match(read("web/src/styles.css"), /--col-price: 84px; --col-5m: 54px; --col-24h: 112px;/);
  assert.match(read("web/src/styles.css"), /\.wl-pct-24h/);
  assert.match(read("web/src/styles.css"), /quote-note-pencil/);
  assert.match(read("web/src/styles.css"), /font-variant-numeric: tabular-nums/);
  const calendar = read("web/src/components/CalendarPanel.tsx");
  assert.match(calendar, /fetchCalendarEvents/);
  assert.match(calendar, /秘密地址|iCal/);
  assert.match(calendar, /不回显/);
  assert.match(calendar, /立即重试/);
  assert.match(calendar, /errorKind === "save"/);
  assert.match(calendar, /重试保存/);
  assert.match(calendar, /errorKind === "clear"/);
  assert.match(calendar, /start_date/);
  assert.match(app, /target\.closest\("button, input, textarea, select, a, \[contenteditable='true'\]"\)/);
  assert.match(app, /Google 日历/);
  assert.match(app, /CalendarPanel/);
  assert.match(read("web/src/api.ts"), /export async function fetchCalendarConfig/);
  const stockNews = read("web/src/components/StockNewsPanel.tsx");
  assert.match(stockNews, /fetchHistoryNews/);
  assert.match(stockNews, /published_at/);
  assert.match(stockNews, /history 资讯|历史资讯/);
  assert.match(stockNews, /sn-list/);
  assert.match(read("web/src/api.ts"), /export async function fetchHistoryNews/);
  assert.match(read("web/src/styles.css"), /\.research-bottom/);
  assert.match(read("web/src/styles.css"), /\.research-height-resizer/);
  assert.match(read("web/src/styles.css"), /\.research-info-resizer/);
  assert.match(read("web/src/styles.css"), /\.id-top/);
  assert.match(read("web/src/styles.css"), /\.id-group/);
  assert.match(read("web/src/styles.css"), /\.sn-summary/);
  assert.match(app, /finpulse_research_layout_v1/);
  assert.match(app, /resizeResearchInfo/);
  assert.match(app, /resizeResearchHeight/);
  assert.match(app, /resetResearchLayout/);
  assert.match(app, /DEFAULT_RESEARCH_LAYOUT/);
  assert.match(app, /StockNewsPanel/);
  assert.match(app, /research-bottom/);
  assert.match(app, /StockNewsPanel/);
  assert.match(stockNews, /setItems/);
  assert.match(stockNews, /published_at/);
  assert.match(stockNews, /refreshHistoryNews/);
  assert.match(stockNews, /hideSimilar/);
  assert.match(stockNews, /onLocate/);
  assert.match(stockNews, /\[item\.symbol, days, lang/);
  assert.match(stockNews, /source_url/);
  assert.match(stockNews, /打开 \$\{row\.source\} 网站/);
  assert.match(read("web/src/api.ts"), /export async function refreshHistoryNews/);
  assert.match(read("web/src/styles.css"), /sn-row/);
  assert.match(read("web/src/Chart.tsx"), /locateToken/);
  const electron = read("web/electron/main.cjs");
  for (const domain of ["news.google.com", "reuters.com", "bloomberg.com", "wsj.com", "ft.com", "cnbc.com", "finance.yahoo.com", "marketwatch.com", "barrons.com", "benzinga.com", "seekingalpha.com", "investing.com", "nikkei.com", "theinformation.com", "digitimes.com", "semianalysis.com", "cls.cn", "wallstreetcn.com", "caixin.com", "yicai.com", "stcn.com", "eastmoney.com", "sina.com.cn", "jiemian.com", "nbd.com.cn", "zhitongcaijing.com", "gelonghui.com", "futunn.com", "laoyaoba.com", "chinastarmarket.cn"]) {
    assert.ok(electron.includes(`"${domain}"`), `Electron 外链白名单缺少 ${domain}`);
  }
  assert.match(electron, /ipcMain\.handle\("finpulse:open-external"/);
  assert.match(electron, /preload: path\.join\(__dirname, "preload\.cjs"\)/);
  const preload = read("web/electron/preload.cjs");
  assert.match(preload, /contextBridge\.exposeInMainWorld\("finpulseDesktop"/);
  assert.match(read("web/src/external.ts"), /finpulseDesktop/);
  assert.match(stockNews, /openExternal\(row\.url\)/);
  assert.match(chart, /sectorFor\(primaryOf\(symbol\)/);
  assert.match(chart, /const showKlineHealth =/);
  assert.match(chart, /showKlineHealth && \(/);
  // 收藏 = 星标集合（groups.favorites），与自选 / 分组解耦，不再拆段。
  assert.match(app, /const favKeys = useMemo\([\s\S]*?groups\.favorites[\s\S]*?\);/);
  assert.match(app, /const sourceKeys = tab === "watch"[\s\S]{0,160}?fav(?:Keys|Set)/);
  assert.doesNotMatch(app, /watch:\$\{gid\}/);
  assert.match(app, /NewsVoice enabled=/);
  assert.match(app, /资讯语音播报/);
  assert.match(prefs, /voiceNews/);
  assert.match(voice, /fetch\("\/api\/tts"/);
  assert.match(voice, /speechSynthesis/);
  assert.match(voice, /SpeechSynthesisUtterance/);
  assert.match(voice, /MAX_NEWS_AGE_MS/);
  assert.match(voice, /recentTexts/);
  assert.match(voice, /\/api\/news\/latest/);
  assert.match(prefs, /ttsVoice/);
  assert.match(prefs, /ttsRate/);
  assert.match(app, /播报音色/);
  assert.match(read("finpulse-backend.spec"), /collect_data_files\("tzdata"\)/);
  assert.match(read("pyproject.toml"), /tzdata/);
  assert.match(read("app/sources/stock_global.py"), /CNBC_QUOTE/);
  // 资讯看板可恢复，详情卡默认折叠，避免挤压右侧栏。
  const scanner = read("web/src/components/ScannerModal.tsx");
  const heat = read("web/src/components/HeatmapSidebar.tsx");
  assert.match(heat, /watchKeys/);
  assert.match(heat, /bucketOf\(item\)/);
  assert.match(heat, /classificationSymbol/);
  assert.match(heat, /setInterval\(read, 1_000\)/);
  assert.match(heat, /heatSnapshot|snapshot/);
  assert.match(heat, /heatFeed|feed/);
  assert.match(heat, /行情连接断开/);
  assert.match(heat, /heatIcon/);
  assert.match(heat, /sectorById/);
  assert.match(heat, /heat-row-icon/);
  assert.match(heat, /heat-market-filter/);
  assert.match(heat, /useState<HeatMarket>\("us"\)/);
  assert.match(heat, /heat-row-bases/);
  assert.match(heat, /rowBases/);
  assert.match(read("web/src/components/InstrumentDetails.tsx"), /fetchStockProfile/);
  assert.match(read("web/src/api.ts"), /export async function fetchStockProfile/);
  assert.match(scanner, /PremiumCompareCard/);
  assert.match(scanner, /premium-toggle/);
  assert.match(scanner, /stock_quote_time/);
  assert.match(scanner, /contract_quote_time/);
  assert.match(scanner, /price_mode/);
  assert.match(read("web/src/heatSectors.ts"), /HEAT_SECTORS/);
  assert.match(read("web/src/styles.css"), /\.heat-row \{/);
  assert.match(read("web/src/styles.css"), /grid-template-columns: minmax\(0, 560px\) minmax\(320px, 1fr\)/);
  assert.match(read("web/src/styles.css"), /\.heatmap-detail-panel/);
  assert.match(read("web/src/styles.css"), /--heat-width/);
  assert.match(read("web/src/styles.css"), /\.instrument-details/);
  assert.match(read("web/src/Chart.tsx"), /showAllToken/);
  assert.match(heat, /heat-row/);
  assert.match(heat, /heat-inline-components/);
  assert.match(app, /PinnedSparkline/);
  assert.match(app, /setPinnedKeys/);
  assert.match(app, /quote-spark-line/);
  assert.match(app, /allView === "concept"/);
  assert.match(app, /allView === "market"/);
  assert.match(app, /allView === "custom"/);
  assert.doesNotMatch(app, /allView === "sector"/, "「主流」板块视图已移除");
  assert.doesNotMatch(app, />主流</, "不再渲染「主流」按钮");
  assert.match(app, /all:concept:__untagged/, "概念视图必须兜底未归类");
  assert.match(app, /all:primary:__other/, "产业视图必须兜底未分类");

  const sparkStore = read("web/src/sparklineStore.ts");
  assert.match(sparkStore, /SPARK_MAX_SAMPLES|SPARK_SAMPLE_MS/);
  assert.match(sparkStore, /tickQuality/);
  assert.match(sparkStore, /useApp\.subscribe/);
  assert.match(sparkStore, /connectionBreak/);
  assert.match(sparkStore, /SPARK_MAX_KEYS|pruneSparkSamples/);
  assert.match(read("web/src/sparkline.ts"), /break\?: boolean/);
  assert.match(scanner, /attempts < 6/);
  assert.match(scanner, /setTimeout\(load, 2_000\)/);
  assert.match(app, /mode === "heatmap"/);
  assert.match(app, /HeatmapSidebar/);
  assert.match(app, /heatmap-workspace/);
  // 2026-12-12：模式名从「热力」改为「板块」——它承担的是板块研究，
  // 真正的矩形热力图属于 Markets 页。
  assert.match(app, />板块</);
  assert.match(app, /resizeHeat/);
  assert.match(app, /--heat-width/);
  assert.match(app, /InstrumentDetails/);
  assert.match(app, /showAllToken/);
  assert.match(heat, /heat-inline-components/);
  assert.match(app, /watchKeys=\{watchKeys\}/);
  assert.match(app, /newsOpen/);
  assert.match(app, /隐藏资讯/);
  assert.match(read("web/src/components/SymbolDetails.tsx"), /useState\(false\)/);
});

test("股指期货胶囊：顶部现货条内、自轮询、不订阅整表、不再进收藏页", () => {
  const strip = read("web/src/components/IndexFuturesPills.tsx");
  const app = read("web/src/App.tsx");
  const api = read("web/src/api.ts");
  const css = read("web/src/styles.css");

  // 期货胶囊自己按 15000ms 轮询并用 AbortController 收尾，失败保留上一帧。
  assert.match(strip, /15_000|15000/);
  assert.match(strip, /AbortController/);
  assert.match(strip, /clearInterval/);
  // 性能红线：不得订阅 useApp 的行情整表。
  assert.doesNotMatch(strip, /s\.ticks|useApp\(/);
  // 只渲染三条期货，且缺一条就整组不渲染。
  for (const code of ["YM", "NQ", "ES"]) assert.match(strip, new RegExp(`"${code}"`));
  assert.match(strip, /期货涨跌幅/);
  // 顺序固定 NQ → ES → YM，且显示代码而不是中文名称。
  assert.match(strip, /const ORDER = \["NQ", "ES", "YM"\] as const;/);
  assert.match(strip, /<b>\{future\.id\}<\/b>/);

  // 旧组件与收藏页挂载点必须消失。
  assert.doesNotMatch(app, /IndexFuturesStrip/);
  assert.doesNotMatch(app, /tab === "watch" && <IndexFutures/);

  // 只挂载一次，且跟在现货胶囊后面（同一个 .spot-ticker 容器）。
  const mounts = app.match(/<IndexFuturesPills\s*\/>/g) || [];
  assert.equal(mounts.length, 1, "IndexFuturesPills 只应挂载一次");
  assert.match(app, /className="spot-ticker"[\s\S]*?<IndexFuturesPills \/>/);

  assert.match(api, /\/api\/index-futures/);
  assert.match(css, /\.idx-pill \{/);
  assert.doesNotMatch(css, /\.idx-futures \{/);
  assert.doesNotMatch(strip, /\b(?:item|future)\.(?:price|prev_close)\b/);
});
