/**
 * 图卡顶部静态校验：报价头分组、四图/单图行策略、状态行不折行、次要指标分档展示。
 * 防止九类元素重新平铺回一个 flex-wrap 行导致 K 线图顶部拥挤。
 *
 * 追加 W2 图表修复门禁：指标配置按 key 重载、绿涨红跌重着色、指标层状态机、
 * 视觉变更不触发全量 warmup、palette/formatter 缓存、OI 副图跟随周期。
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const chartSource = fs.readFileSync(path.join(root, "web/src/Chart.tsx"), "utf8");
const cssSource = fs.readFileSync(path.join(root, "web/src/styles.css"), "utf8");
const layerSource = fs.readFileSync(path.join(root, "web/src/indicators/chartIndicators.ts"), "utf8");

test("报价头拆分为主信息 / 状态 / 操作三组", () => {
  for (const cls of ["qh-main", "qh-id", "qh-price", "qh-actions", "qh-sub"]) {
    assert.match(chartSource, new RegExp(`className="${cls}"`), `Chart.tsx 应包含 ${cls}`);
    assert.match(cssSource, new RegExp(`\\.${cls}[ {]`), `CSS 应定义 .${cls}`);
  }
  assert.doesNotMatch(chartSource, /className="quote-head"[\s\S]{0,120}<strong className="chart-sym"/, "不能再把报价元素直接平铺在 quote-head 下");
});

test("四图与单图统一两行，状态行不折行", () => {
  assert.match(cssSource, /\.qh-main \{ order: 1;/);
  assert.match(cssSource, /\.qh-actions \{ order: 2;/);
  assert.match(cssSource, /\.qh-sub \{ order: 3; flex: 1 0 100%;/);
  assert.match(cssSource, /\.qh-sub \{[^}]*display: flex;[^}]*white-space: nowrap;/);
  // 单图不再单独把状态行折成第三行：两种布局都是两行封顶。
  assert.doesNotMatch(cssSource, /\.single-chart \.quote-head \.qh-meta/);
});

test("状态行承载上下文，次要指标按布局分档展示", () => {
  assert.match(cssSource, /\.chart-grid:not\(\.single-chart\) \.chart-metric/);
  assert.equal((chartSource.match(/chart-metric/g) || []).length, 4, "RVOL/ATR/Funding/Premium 四项应标记 chart-metric");
  assert.match(cssSource, /\.chart-note \{[^}]*max-width: min\(360px, 45vw\);/);
  assert.doesNotMatch(cssSource, /\.chart-status \{/, "旧的三行状态栏样式应已删除");
});

test("报价头与雷达条已收紧，为 K 线让出空间", () => {
  assert.match(cssSource, /\.quote-head \{[^}]*padding: 4px 8px 2px;/);
  assert.match(cssSource, /\.radar-cell \{[^}]*padding: 5px 9px;/);
  assert.match(cssSource, /\.chart-controls \{ padding: 2px;/);
  assert.match(cssSource, /grid-template-rows: minmax\(0, 1fr\) minmax\(0, 1fr\); gap: 6px;/);
});

test("原有交互入口全部保留", () => {
  for (const token of ["chart-trade-btns", "chart-menu-buttons", "judge-btn", "quote-premium", "market-state", "quote-source"]) {
    assert.match(chartSource, new RegExp(token), `不应丢失 ${token}`);
  }
  assert.match(chartSource, /aria-label="买入"/);
  assert.match(chartSource, /aria-label="卖出"/);
});

// ---------------------------------------------------------------- W2 图表修复门禁

test("切标的/周期时按 key 重载指标配置，且不覆盖已存配置", () => {
  const reload = chartSource.match(
    /useEffect\(\(\) => \{\n\s+const nextKey = configKey\(slot, item\.key, mode, interval\);[\s\S]*?\}, \[slot, item\.key, mode, interval\]\);/,
  );
  assert.ok(reload, "缺少 [slot,item.key,mode,interval] 变化时的配置重载 effect");
  assert.match(reload[0], /setIndicatorConfig\(loadConfig\(slot, item\.key, mode, interval\)\)/,
    "key 切换后必须 loadConfig 该 key 的配置");
  assert.match(reload[0], /skipConfigSaveRef\.current = true/, "重载帧必须标记跳过自动保存");
  assert.match(chartSource, /const configKeyRef = useRef\(configKey\(slot, item\.key, mode, interval\)\)/,
    "需要 ref 记录当前配置 key");

  const save = chartSource.match(
    /useEffect\(\(\) => \{\n\s+if \(skipConfigSaveRef\.current\) \{[\s\S]*?saveConfig\(slot, item\.key, mode, interval, indicatorConfig\);/,
  );
  assert.ok(save, "自动 save 必须跳过配置重载帧，避免旧配置覆盖新 key");
  assert.match(save[0], /skipConfigSaveRef\.current = false;[\s\S]*?saveConfig/,
    "跳过一帧后仍要正常保存后续编辑");
  // 旧写法（无条件 save）不得回归
  assert.doesNotMatch(chartSource, /useEffect\(\(\) => \{\n\s+saveConfig\(slot, item\.key, mode, interval, indicatorConfig\);/,
    "不能保留无条件 saveConfig 的 effect");
});

test("绿涨红跌作用于 K 线与成交量，价格线颜色走 palette 语义色", () => {
  assert.match(chartSource, /const updown = useApp\(\(s\) => s\.updown\)/, "Chart 必须订阅 updown");
  const recolor = chartSource.match(
    /const p = palette\(theme\);[\s\S]*?candleRef\.current\?\.applyOptions\(\{ upColor: p\.up, downColor: p\.down,[\s\S]*?volRef\.current\.setData\(candleListRef\.current\.map\(\(d\) => volumeBar\(d, p\)\)\);\n  \}, \[theme, updown\]\);/,
  );
  assert.ok(recolor, "theme/updown 变化必须同时重着色 K 线与成交量（不重建 chart）");

  // 提醒线/成本线/爆仓线不再硬编码颜色
  for (const hex of ["#50d2c1", "#657072", "#5ab8ff", "#ff5a5a"]) {
    assert.ok(!chartSource.includes(`color: "${hex}"`), `价格线不得再硬编码 ${hex}`);
  }
  assert.match(chartSource, /color: a\.enabled \? p\.accent : p\.dim/, "提醒线用语义色 accent/dim");
  assert.match(chartSource, /color: colors\.info/, "成本线用语义色 info");
  assert.match(chartSource, /color: colors\.error/, "爆仓线用语义色 error");
  assert.match(chartSource, /up: read\("--up-red", "#f6465d"\)/, "palette 语义 up 来自 --up-red 重映射");
  assert.match(chartSource, /down: read\("--down-green", "#0ecb81"\)/, "palette 语义 down 来自 --down-green 重映射");
});

test("指标层按状态机更新：末根 provisional、收盘提交、漏根回补", () => {
  assert.match(layerSource, /update\(candle: ChartCandle, closed = true\): LayerUpdateResult/,
    "ChartIndicatorLayer.update 必须接收 closed 参数");
  assert.match(layerSource, /instance\.update\(asIndicatorCandle\(candle\), closed\)/,
    "增量更新必须把 closed 传给指标状态机");
  assert.doesNotMatch(layerSource, /instance\.update\(asIndicatorCandle\(candle\), true\)/,
    "不得再恒传 closed=true");
  // 历史 warmup 后末根必须 update(..., false) 派生 provisional
  assert.match(layerSource, /instance\.warmup\(this\.candles\.slice\(0, -1\)\.map\(asIndicatorCandle\)\)/,
    "历史 warmup 必须排除末根");
  assert.match(layerSource, /instance\.update\(asIndicatorCandle\(this\.candles\[length - 1\]\), false\)/,
    "末根必须按未收盘 provisional 派生");
  // 跳根/乱序由层返回 needsBackfill
  assert.match(layerSource, /if \(candle\.time < last\.time\) return \{ needsBackfill: true \};/);
  assert.match(layerSource, /needsBackfill = true/);

  // Chart 侧：REST 末根 false / 其余 true；WS 用收盘标记
  assert.match(chartSource, /const closed = index < data\.length - 1;/, "REST 轮询末根按未收盘处理");
  assert.match(chartSource, /layerRef\.current\?\.update\(d, closed\)/, "REST 增量传 closed");
  assert.match(chartSource, /layerRef\.current\?\.update\(d, liveKline\.closed\)/, "WS 增量用 x 收盘标记");
  // 漏根不再静默 continue，而是触发一次整段重载
  assert.match(chartSource, /if \(!candleMapRef\.current\.has\(d\.time\)\) needsBackfill = true;/,
    "晚到旧根若本地缺失必须标记回补");
  assert.match(chartSource, /setKlineEpoch\(\(epoch\) => epoch \+ 1\)/, "回补用 epoch 触发整段重载");
  assert.match(chartSource, /if \(needsBackfill && autoBackfill\) requestBackfill\(\);/, "跳根后请求整段重载");

  // 后端 WS 12 列：成交额 / 主动买卖量不能丢
  for (const column of [7, 9, 10]) {
    assert.ok(chartSource.includes(`row[${column}]`), `WS 行应读取 row[${column}]`);
  }
  assert.match(chartSource, /takerBuyQuote: r\[10\]/, "REST 行补齐主动买入额");
});

test("改颜色/可见性只更新 series options，不触发全量 warmup", () => {
  const applyConfig = layerSource.match(/applyConfig\(config: ChartIndicatorConfig\): void \{[\s\S]*?\n  \}/);
  assert.ok(applyConfig, "应存在 applyConfig");
  assert.doesNotMatch(applyConfig[0], /setData\(/, "applyConfig 不得直接全量 setData");
  assert.doesNotMatch(applyConfig[0], /warmup\(/, "applyConfig 不得直接 warmup");
  assert.match(applyConfig[0], /for \(const id of compute\) this\.refreshSeries\(id\);/,
    "只有计算配置变化才重算该指标");
  assert.match(applyConfig[0], /this\.syncOverlays\(compute\);\n\s+this\.syncPanes\(compute\);/,
    "applyConfig 只同步 series 并收集计算变更");

  const syncOverlays = layerSource.match(/private syncOverlays\(compute: Set<string>\): void \{[\s\S]*?\n  \}/);
  assert.ok(syncOverlays, "应存在 syncOverlays");
  assert.doesNotMatch(syncOverlays[0], /warmup\(|setData\(/, "视觉配置同步不得 warmup/setData");
  assert.match(syncOverlays[0], /color: overlay\.color,[\s\S]*?visible: overlay\.visible/,
    "颜色/可见性只走 applyOptions");

  const signature = layerSource.match(/const signature = `\$\{name\}[^`]*`;/);
  assert.ok(signature, "应有计算参数签名");
  assert.doesNotMatch(signature[0], /color|visible/, "颜色/可见性不得进入计算签名");

  const setQuality = layerSource.match(/setQuality\(quality: "ok" \| "partial" \| "unknown"\): void \{[\s\S]*?\n  \}/);
  assert.ok(setQuality, "应存在 setQuality");
  assert.doesNotMatch(setQuality[0], /warmup\(|setData\(/, "质量变化只改可见性");

  // warmup 只允许出现在历史/参数变化路径（computeValues），全层唯一
  assert.equal((layerSource.match(/\.warmup\(/g) || []).length, 1, "warmup 只应有一处入口");
});

test("palette 缓存 / Intl formatter 复用 / OI 副图跟随周期", () => {
  assert.match(chartSource, /let paletteCache: \{ key: string; value: Palette \} \| null = null;/, "palette 需要模块级缓存");
  assert.match(chartSource, /paletteCache = \{ key, value \};/);
  assert.match(chartSource, /root\.dataset\.updown/, "palette 缓存键必须包含涨跌配置");
  assert.match(chartSource, /const SESSION_FORMATTERS = new Map<string, Intl\.DateTimeFormat>\(\);/, "formatter 需要复用");
  assert.match(chartSource, /sessionFormatter\(cfg\.tz\)\.formatToParts\(new Date\(\)\)/);
  assert.equal((chartSource.match(/new Intl\.DateTimeFormat\(/g) || []).length, 1,
    "Intl.DateTimeFormat 只应在 formatter 缓存里构造一次");

  const oi = chartSource.match(/fetch\(`\/api\/derivatives\/oi[\s\S]*?\}, \[hasOiPane, item\.symbol, interval\]\);/);
  assert.ok(oi, "OI 副图 effect 需要 interval 依赖，切周期后要重拉");
});
