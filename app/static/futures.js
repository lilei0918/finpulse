"use strict";

// 美股永续 · 紧凑卡片网格
//  - 币安永续：成交额 > $10M，按成交额倒序，点击看 K 线（实时更新当前蜡烛）
//  - 富途美股：盘前/盘后，同款卡片

const INTERVAL_SEC = { "1m": 60, "3m": 180, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 };
const KL_LIMIT = {
  "1m": 3000, "3m": 3000, "5m": 3000, "15m": 3000, "1h": 5000, "4h": 5000,
  "1d": 20000, "1w": 20000, "1M": 20000,
};
const FUTU_LIMIT = {
  "1m": 740, "3m": 740, "5m": 740, "15m": 740, "1h": 1480, "4h": 1480,
  "1d": 740, "1w": 740, "1M": 740,
};
const KL_INTERVALS = new Set(Object.keys(KL_LIMIT));
let pendingInterval = null;
const SESSION_LABEL = { pre: "盘前", post: "盘后", overnight: "夜盘", regular: "盘中", closed: "休市", "24x7": "24h" };
const TICKER_ALIAS = {
  "US..VIX": "VIX",
  "US..TYX": "US30Y",
  "US..TNX": "US10Y",
  "FX.USDindex": "DXY",
};

const state = {
  meta: null,
  ticks: {},
  prevPrices: {},
  search: "",
  futuRefs: {},
  futuOrder: [],
  userRefs: {},
  userOrder: [],
  userGroups: {},
  watchFilter: null,
  watchGrid: null,
  allWatchChip: null,
  allWatchCount: null,
  newsAutoSelected: false,
  knownStocks: new Set(),
  searchTimer: null,
  searchSeq: 0,
  searchQuery: "",
  lastWatchSort: 0,
};

const kl = {
  chart: null, series: null, ro: null, timer: null,
  key: null, symbol: null, source: null, interval: "3m", needFit: true, bars: [],
  volumeSeries: null, maSeries: {}, showMA: { 5: false, 10: false, 20: false, 60: false, 200: false },
  highLine: null, lowLine: null, hovering: false, loadedLimit: 0,
  alertLines: {},
};

const newsState = {
  seq: 0,
  symbol: null,
  items: [],
  total: 0,
  first: null,
  last: null,
  limit: 80,
};

// ---------------- 提醒状态 ----------------
const ALERT_STORE_KEY = "tboard_alerts_v1";
const alertState = { key: null, item: null };
let alerts = [];
const alertHistory = {};
const alertSeeded = new Set();

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function fmtPrice(x) {
  if (x === null || x === undefined || isNaN(x)) return "—";
  const a = Math.abs(x);
  const dec = a >= 100 ? 2 : a >= 1 ? 3 : 4;
  return Number(x).toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });
}

function fmtPct(x) {
  if (x === null || x === undefined || isNaN(x)) return "—";
  return (x > 0 ? "+" : "") + Number(x).toFixed(2) + "%";
}

function fmtCompact(x) {
  if (x === null || x === undefined || isNaN(x)) return "—";
  const a = Math.abs(x);
  if (a >= 1e9) return (x / 1e9).toFixed(2) + "B";
  if (a >= 1e6) return (x / 1e6).toFixed(2) + "M";
  if (a >= 1e3) return (x / 1e3).toFixed(1) + "K";
  return Number(x).toFixed(0);
}

function upDown(x) {
  if (x === null || x === undefined || isNaN(x) || x === 0) return "";
  return x > 0 ? "up" : "down";
}

function flash(elem, prev, next) {
  if (prev === undefined || next === undefined || prev === next) return;
  if (next > prev) {
    elem.classList.remove("flash-up", "flash-down");
    void elem.offsetWidth;
    elem.classList.add("flash-up");
  } else if (next < prev) {
    elem.classList.remove("flash-up", "flash-down");
    void elem.offsetWidth;
    elem.classList.add("flash-down");
  }
}

// 当前蜡烛的起始时间（周=周一 UTC，月=当月 1 号 UTC）
function bucketStart(interval) {
  const now = Math.floor(Date.now() / 1000);
  if (interval === "1w") {
    const day = Math.floor(now / 86400);
    const weekday = (day + 4) % 7; // 0=周日；1970-01-01 是周四
    const daysSinceMonday = (weekday + 6) % 7;
    return (day - daysSinceMonday) * 86400;
  }
  if (interval === "1M") {
    const d = new Date();
    return Math.floor(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1) / 1000);
  }
  const dur = INTERVAL_SEC[interval] || 60;
  return Math.floor(now / dur) * dur;
}

// ---------------- 主题 ----------------
const THEME_KEY = "tboard_theme";

function currentTheme() {
  return document.documentElement.dataset.theme === "light" ? "light" : "dark";
}

function themePalette() {
  const cs = getComputedStyle(document.documentElement);
  const v = (name) => cs.getPropertyValue(name).trim();
  return {
    bg: v("--panel"),
    text: v("--muted-strong"),
    border: v("--border"),
    up: v("--up-red"),
    down: v("--down-green"),
  };
}

function applyChartTheme() {
  if (!kl.chart) return;
  const p = themePalette();
  kl.chart.applyOptions({
    layout: { background: { type: "solid", color: p.bg }, textColor: p.text },
    grid: { vertLines: { color: p.border }, horzLines: { color: p.border } },
    timeScale: { borderColor: p.border },
    rightPriceScale: { borderColor: p.border },
  });
  if (kl.series) {
    kl.series.applyOptions({
      upColor: p.up, downColor: p.down,
      borderUpColor: p.up, borderDownColor: p.down,
      wickUpColor: p.up, wickDownColor: p.down,
    });
  }
}

function applyTheme(theme, persist = true) {
  const t = theme === "light" ? "light" : "dark";
  if (t === "light") document.documentElement.dataset.theme = "light";
  else delete document.documentElement.dataset.theme;
  if (persist) {
    try { localStorage.setItem(THEME_KEY, t); } catch { /* ignore */ }
  }
  const btn = document.getElementById("theme-toggle");
  if (btn) {
    btn.textContent = t === "light" ? "🌙" : "☀️";
    btn.title = t === "light" ? "切换到深色主题" : "切换到浅色主题";
  }
  applyChartTheme();
}

// ---------------- 构建 ----------------

function buildRows(meta) {
  state.meta = meta;
  const known = new Set(
    Object.values(meta.items || {})
      .filter((it) => it.market === "us_perp")
      .map((it) => String(it.symbol || "").replace(/USDT$/i, ""))
      .filter(Boolean)
  );
  for (const it of Object.values(meta.items || {})) {
    if (it.source === "futu" && /^US\./i.test(String(it.symbol || ""))) {
      known.add(String(it.symbol).replace(/^US\./i, "").toUpperCase());
    }
  }
  state.knownStocks = known;
  buildWatchlist(meta);
  buildFutu(meta);
  applyVisibility();
  seedAlertHistories();
  updateAlertBadge();

  const params = new URLSearchParams(location.search);
  const open = params.get("open");
  const qi = params.get("interval");
  if (qi && KL_INTERVALS.has(qi)) pendingInterval = qi;
  if (open && (state.userRefs[open] || state.futuRefs[open])) {
    openKline(open);
    if (params.get("alert") === "1") openAlertPanel();
  }
}

function buildFutu(meta) {
  const seen = new Set();
  const keys = [];
  for (const g of meta.groups || []) {
    if (g.market !== "us") continue;
    for (const k of g.keys) {
      if (!seen.has(k)) { seen.add(k); keys.push(k); }
    }
  }
  state.futuOrder = keys;
  const grid = document.getElementById("futu-grid");
  grid.innerHTML = "";
  state.futuRefs = {};

  for (const key of keys) {
    const item = meta.items[key];
    if (!item) continue;
    const card = el("div", "mk-card");
    card.dataset.key = key;

    const head = el("div", "mk-card-head");
    let sym = item.symbol || "";
    sym = TICKER_ALIAS[sym] || sym.replace(/^US\.+/i, "").replace(/^FX\./i, "");
    head.appendChild(el("span", "mk-sym", sym));
    const session = el("span", "mk-session", "");
    head.appendChild(session);
    const name = el("div", "mk-name", item.label || "");

    const foot = el("div", "mk-card-foot");
    const price = el("span", "mk-price", "—");
    const change = el("span", "chg-pill", "—");
    foot.appendChild(price);
    foot.appendChild(change);

    card.appendChild(head);
    card.appendChild(name);
    card.appendChild(foot);
    card.addEventListener("click", () => openKline(key));
    grid.appendChild(card);

    state.futuRefs[key] = {
      card, price, change, session,
      sym: sym.toLowerCase(),
      name: (item.label || "").toLowerCase(),
      suffix: item.suffix || "",
    };
  }
}

// ---------------- 自选 ----------------

const WATCH_GROUP_ORDER = [
  "加密货币·主流",
  "加密货币·Meme",
  "美股·杠杆ETF",
  "美股·个股",
  "港股",
  "A股",
  "商品",
  "其他市场",
];
const LEVERAGED_WATCH = new Set([
  "SOXLUSDT", "SOXSUSDT", "TQQQUSDT", "SQQQUSDT", "UVXYUSDT", "MUUUSDT",
]);
const MEME_RE = /(PEPE|BONK|DOGE|WIF|FARTCOIN|PENGU|FLOKI|SPX|PUMP|BRETT|MEW|SHIB)/;

function watchGroup(item) {
  const tag = item.tag || "";
  const sym = String(item.symbol || "").toUpperCase();
  if (tag === "加密" || item.market === "crypto") {
    return MEME_RE.test(sym) ? "加密货币·Meme" : "加密货币·主流";
  }
  if (tag === "韩国" || tag === "盘前") return "其他市场";
  if (tag === "港股") return "港股";
  if (tag === "A股") return "A股";
  if (tag === "商品") return "商品";
  if (tag === "美股" || tag === "美国" || tag === "永续" || item.market === "us" || item.market === "us_perp") {
    if (LEVERAGED_WATCH.has(sym)) return "美股·杠杆ETF";
    return "美股·个股";
  }
  return "美股·个股";
}

function groupTitle(name) {
  if (name === "美股·个股") return "美股 · 个股/ETF";
  if (name === "其他市场") return "其他市场 · 盘前/韩国";
  return name.replace("·", " · ");
}

function buildWatchlist(meta) {
  const group = (meta.groups || []).find((g) => g.id === "user:watchlist");
  const keys = group ? group.keys : [];
  state.userOrder = keys;
  state.userRefs = {};
  state.userGroups = {};
  state.watchFilter = null;
  const host = document.getElementById("user-groups");
  host.innerHTML = "";

  const legend = el("div", "watch-legend");
  const grid = el("div", "mk-grid user-grid");
  host.appendChild(legend);
  host.appendChild(grid);
  state.watchGrid = grid;

  const allChip = el("button", "watch-chip active");
  allChip.type = "button";
  allChip.appendChild(el("span", "wc-name", "全部"));
  const allCount = el("span", "wc-count", String(keys.length));
  allChip.appendChild(allCount);
  allChip.addEventListener("click", () => {
    state.watchFilter = null;
    applyVisibility();
  });
  legend.appendChild(allChip);
  state.allWatchChip = allChip;
  state.allWatchCount = allCount;

  const byGroup = new Map();
  for (const key of keys) {
    const item = meta.items[key];
    if (!item) continue;
    const g = watchGroup(item);
    if (!byGroup.has(g)) byGroup.set(g, []);
    byGroup.get(g).push(key);
  }

  for (const groupName of WATCH_GROUP_ORDER) {
    const gkeys = byGroup.get(groupName) || [];
    if (!gkeys.length) continue;
    const chip = el("button", "watch-chip");
    chip.type = "button";
    chip.dataset.group = groupName;
    chip.appendChild(el("span", "wc-name", groupTitle(groupName)));
    const countEl = el("span", "wc-count", String(gkeys.length));
    chip.appendChild(countEl);
    chip.addEventListener("click", () => {
      state.watchFilter = state.watchFilter === groupName ? null : groupName;
      applyVisibility();
    });
    legend.appendChild(chip);
    state.userGroups[groupName] = { chip, countEl, keys: gkeys.slice() };
  }

  for (const key of keys) {
    const item = meta.items[key];
    if (!item) continue;
    const groupName = watchGroup(item);
    const isFutu = item.source === "futu";
    const isCrypto = item.market === "crypto" || item.source === "binance_futures";
    const card = el("div", "mk-card mk-watch-card");
    card.dataset.key = key;
    card.dataset.group = groupName;

    const remove = el("button", "mk-remove", "×");
    remove.title = "移除自选";
    remove.addEventListener("click", (e) => {
      e.stopPropagation();
      removeWatchlist(key);
    });
    card.appendChild(remove);

    const headEl = el("div", "mk-card-head");
    const sym = String(item.symbol || key);
    headEl.appendChild(el("span", "mk-sym", sym));
    const tagText = item.tag || (isCrypto ? "加密" : isFutu ? "美股" : "永续");
    const tagEl = el("span", "mk-perp", tagText);
    tagEl.dataset.tag = tagText;
    headEl.appendChild(tagEl);
    const name = el("div", "mk-name", item.label || "");
    name.title = item.label || "";

    const foot = el("div", "mk-card-foot");
    const price = el("span", "mk-price", "—");
    const change = el("span", "chg-pill", "—");
    foot.appendChild(price);
    foot.appendChild(change);
    const sub = el("div", "mk-watch-sub", isCrypto ? "24h" : isFutu ? "—" : "成交额 —");

    card.appendChild(headEl);
    card.appendChild(name);
    card.appendChild(foot);
    card.appendChild(sub);
    card.addEventListener("click", () => openKline(key));
    grid.appendChild(card);

    state.userRefs[key] = {
      card, price, change, sub,
      provider: item.source,
      group: groupName,
      sym: sym.toLowerCase(),
      name: (item.label || "").toLowerCase(),
    };
  }

  document.getElementById("user-count").textContent = String(keys.length);
  document.getElementById("user-empty").classList.toggle("hidden", keys.length > 0);
  state.lastWatchSort = 0;
}

// ---------------- 可见性 / 排序 ----------------

function matchesSearch(ref) {
  return !state.search || ref.sym.includes(state.search) || ref.name.includes(state.search);
}

function applyVisibility() {
  let fshown = 0;
  for (const [key, ref] of Object.entries(state.futuRefs)) {
    const t = state.ticks[key];
    const show = !!(t && t.price !== null && t.price !== undefined) && matchesSearch(ref);
    ref.card.style.display = show ? "" : "none";
    if (show) fshown++;
  }
  document.getElementById("futu-count").textContent = `${fshown} / ${state.futuOrder.length}`;
  document.getElementById("futu-empty").classList.toggle("hidden", fshown > 0);

  let ushown = 0;
  const filter = state.watchFilter;
  for (const [, ref] of Object.entries(state.userRefs)) {
    const show = matchesSearch(ref) && (!filter || ref.group === filter);
    ref.card.style.display = show ? "" : "none";
    if (show) ushown++;
  }
  for (const [name, g] of Object.entries(state.userGroups)) {
    let shown = 0;
    for (const key of g.keys) {
      const ref = state.userRefs[key];
      if (ref && ref.card.style.display !== "none") shown++;
    }
    g.countEl.textContent = `${shown}/${g.keys.length}`;
    g.chip.classList.toggle("active", filter === name);
  }
  if (state.allWatchChip) {
    state.allWatchChip.classList.toggle("active", !filter);
    state.allWatchCount.textContent = `${ushown}/${state.userOrder.length}`;
  }
  document.getElementById("user-count").textContent = String(ushown);
  document.getElementById("user-empty").classList.toggle(
    "hidden", ushown > 0 || state.userOrder.length > 0
  );
}

function watchTurnover(key) {
  const t = state.ticks[key];
  const v = t && t.extra ? t.extra.turnover : null;
  if (v === null || v === undefined || isNaN(Number(v))) return -Infinity;
  return Number(v);
}

// 自选按类型分组、组内按成交额倒序；每 10 秒重排一次，避免每 2.5 秒跳动。
function sortWatchlistByTurnover() {
  const keys = state.userOrder.slice().sort((a, b) => {
    const va = watchTurnover(a);
    const vb = watchTurnover(b);
    if (va === vb) return a.localeCompare(b);
    return vb - va;
  });
  const grid = state.watchGrid;
  if (!grid) return;
  // 先按分类顺序，再按组内成交额排序
  const rank = new Map(WATCH_GROUP_ORDER.map((g, i) => [g, i]));
  keys.sort((a, b) => {
    const ga = state.userRefs[a] ? state.userRefs[a].group : "";
    const gb = state.userRefs[b] ? state.userRefs[b].group : "";
    const ra = rank.has(ga) ? rank.get(ga) : 99;
    const rb = rank.has(gb) ? rank.get(gb) : 99;
    if (ra !== rb) return ra - rb;
    const va = watchTurnover(a);
    const vb = watchTurnover(b);
    if (va === vb) return a.localeCompare(b);
    return vb - va;
  });
  for (const key of keys) {
    const ref = state.userRefs[key];
    if (ref) grid.appendChild(ref.card);
  }
  state.userOrder = keys;

  if (!state.newsAutoSelected && state.meta) {
    const preferred = keys.find((k) => /NVDAUSDT|AAPLUSDT|MSFTUSDT|TSLAUSDT/.test(k));
    const key = preferred || keys.find((k) => stockTicker(state.meta.items[k]));
    if (key) {
      state.newsAutoSelected = true;
      prepareNews(state.meta.items[key]);
    }
  }
}

// ---------------- 快照更新 ----------------

function updateSnapshot(snap) {
  const ticks = snap.ticks || {};
  state.ticks = ticks;
  let newest = 0;

  for (const [key, ref] of Object.entries(state.futuRefs)) {
    const t = ticks[key];
    if (!t || t.price === null || t.price === undefined) continue;
    flash(ref.price, state.prevPrices[key], t.price);
    ref.price.textContent = fmtPrice(t.price) + (ref.suffix || "");
    ref.price.className = "mk-price " + upDown(t.change_pct);
    ref.change.textContent = fmtPct(t.change_pct);
    ref.change.className = "chg-pill " + upDown(t.change_pct);
    const sess = t.session || "";
    ref.session.textContent = SESSION_LABEL[sess] || "";
    ref.session.className = "mk-session " + sess;
    ref.card.classList.toggle("stale", !!t.stale);
    if (t.ts_recv) newest = Math.max(newest, t.ts_recv);
  }

  for (const [key, ref] of Object.entries(state.userRefs)) {
    const t = ticks[key];
    if (!t || t.price === null || t.price === undefined) continue;
    flash(ref.price, state.prevPrices[key], t.price);
    ref.price.textContent = fmtPrice(t.price);
    ref.price.className = "mk-price " + upDown(t.change_pct);
    ref.change.textContent = fmtPct(t.change_pct);
    ref.change.className = "chg-pill " + upDown(t.change_pct);
    const tv = t.extra && t.extra.turnover;
    let sub = "成交额 " + (tv !== null && tv !== undefined ? "$" + fmtCompact(tv) : "—");
    if (ref.provider === "futu" && t.session) {
      sub += " · " + (SESSION_LABEL[t.session] || t.session);
    } else if (ref.provider === "binance_futures") {
      const fr = t.extra && t.extra.funding_rate;
      if (fr !== null && fr !== undefined) sub += ` · 资金费 ${(Number(fr) * 100).toFixed(4)}%`;
    }
    ref.sub.textContent = sub;
    ref.card.classList.toggle("stale", !!t.stale);
    if (t.ts_recv) newest = Math.max(newest, t.ts_recv);
  }

  recordAlertHistory(ticks);
  evaluateAlerts(ticks);
  updateFutuSession(ticks);

  let up = 0;
  let down = 0;
  let flat = 0;
  for (const [key] of Object.entries(state.userRefs)) {
    const t = ticks[key];
    if (!t || t.price === null || t.price === undefined) continue;
    const c = t.change_pct;
    if (c > 0) up++;
    else if (c < 0) down++;
    else flat++;
  }
  document.getElementById("mk-up").textContent = up;
  document.getElementById("mk-down").textContent = down;
  document.getElementById("mk-flat").textContent = flat;
  const tot = Math.max(1, up + down + flat);
  document.getElementById("mk-breadth-up").style.width = ((up / tot) * 100).toFixed(1) + "%";
  document.getElementById("mk-breadth-down").style.width = ((down / tot) * 100).toFixed(1) + "%";

  state.prevPrices = {};
  for (const [k, t] of Object.entries(ticks)) {
    if (t.price !== null && t.price !== undefined) state.prevPrices[k] = t.price;
  }

  applyVisibility();
  const nowMs = Date.now();
  if (nowMs - state.lastWatchSort > 10_000) {
    sortWatchlistByTurnover();
    state.lastWatchSort = nowMs;
  }
  updateSource(snap.sources || {});
  if (newest) {
    document.getElementById("mk-updated").textContent =
      "更新 " + new Date(newest).toLocaleTimeString("zh-CN", { hour12: false });
  }

  updateModalQuote();
  if (kl.key) updateKlineFromTick(ticks[kl.key]);
}

function updateSource(sources) {
  const host = document.getElementById("sources");
  const b = sources["binance_us_perps"];
  const f = sources["futu"];
  host.innerHTML = "";

  const row = el("span", "source " + (b && b.connected ? "up" : "down"));
  row.appendChild(el("span", "dot"));
  row.appendChild(el("span", "name", "币安永续"));
  row.appendChild(el("span", "detail", b ? (b.connected ? "在线" : (b.detail || "离线")) : "未启动"));
  host.appendChild(row);

  const row2 = el("span", "source " + (f && f.connected ? "up" : "down"));
  row2.appendChild(el("span", "dot"));
  row2.appendChild(el("span", "name", "富途"));
  row2.appendChild(el("span", "detail", f ? (f.connected ? "在线" : (f.detail || "离线")) : "未启动"));
  host.appendChild(row2);
}

// ---------------- K 线弹窗（TradingView Lightweight Charts） ----------------

function calcMA(bars, period) {
  const out = [];
  let sum = 0;
  for (let i = 0; i < bars.length; i++) {
    sum += bars[i].close;
    if (i >= period) sum -= bars[i - period].close;
    if (i >= period - 1) out.push({ time: bars[i].time, value: sum / period });
  }
  return out;
}

function updateHighLow(data) {
  if (!kl.series || !data.length) return;
  let hi = -Infinity;
  let lo = Infinity;
  let hiBar = null;
  let loBar = null;
  for (const b of data) {
    if (b.high > hi) { hi = b.high; hiBar = b; }
    if (b.low < lo) { lo = b.low; loBar = b; }
  }
  if (kl.highLine) { kl.series.removePriceLine(kl.highLine); kl.highLine = null; }
  if (kl.lowLine) { kl.series.removePriceLine(kl.lowLine); kl.lowLine = null; }
  kl.highLine = kl.series.createPriceLine({
    price: hi, color: "#f6465d", lineWidth: 1,
    lineStyle: LightweightCharts.LineStyle.Dashed,
    axisLabelVisible: true, title: "最高",
  });
  kl.lowLine = kl.series.createPriceLine({
    price: lo, color: "#0ecb81", lineWidth: 1,
    lineStyle: LightweightCharts.LineStyle.Dashed,
    axisLabelVisible: true, title: "最低",
  });
  kl.series.setMarkers([
    { time: hiBar.time, position: "aboveBar", color: "#f6465d", shape: "arrowDown", text: "最高 " + fmtPrice(hi) },
    { time: loBar.time, position: "belowBar", color: "#0ecb81", shape: "arrowUp", text: "最低 " + fmtPrice(lo) },
  ]);
  const ext = document.getElementById("kl-extremes");
  if (ext) {
    ext.innerHTML = `载入区间 最高 <span class="hi">${fmtPrice(hi)}</span> · 最低 <span class="lo">${fmtPrice(lo)}</span>`;
  }
}

function updateLegend(bar, vol) {
  const el = document.getElementById("kl-ohlc");
  if (!bar) { el.innerHTML = ""; return; }
  const up = bar.close >= bar.open;
  const chg = bar.open ? ((bar.close - bar.open) / bar.open) * 100 : 0;
  el.innerHTML =
    `<span class="lg-o">O</span> ${fmtPrice(bar.open)}  ` +
    `<span class="lg-h">H</span> ${fmtPrice(bar.high)}  ` +
    `<span class="lg-l">L</span> ${fmtPrice(bar.low)}  ` +
    `<span class="${up ? "up" : "down"}">C</span> ${fmtPrice(bar.close)}  ` +
    `<span class="${up ? "up" : "down"}">${fmtPct(chg)}</span>  ` +
    `<span class="lg-v">Vol</span> ${vol !== null && vol !== undefined ? fmtCompact(vol) : "—"}`;
}

function showLastLegend() {
  if (!kl.bars.length) {
    document.getElementById("kl-ohlc").innerHTML = "";
    return;
  }
  const b = kl.bars[kl.bars.length - 1];
  updateLegend(b, b.volume);
}

// 适配：显示最近 N 根，让每根 K 线都清晰可见（按窗口宽度计算）
function fitReadable() {
  if (!kl.chart || !kl.bars.length) return;
  const host = document.getElementById("kl-chart");
  const width = host.clientWidth || 1000;
  const n = Math.max(60, Math.min(300, Math.floor(width / 9)));
  const total = kl.bars.length;
  const from = Math.max(0, total - n);
  const to = total + 2;
  kl.chart.timeScale().setVisibleLogicalRange({ from, to });
}

// ---------------- 个股资讯 ----------------

// 只对真正的美股个股显示资讯；指数/收益率/加密/宏观代理不请求新闻。
function stockTicker(item) {
  if (!item) return null;
  let ticker = null;
  if (item.source === "binance_tradifi") {
    const m = /^([A-Z0-9]+)USDT$/.exec(String(item.symbol || ""));
    if (m) ticker = m[1];
  } else if (item.source === "futu" && item.market !== "macro") {
    const m = /^US\.([A-Z0-9]+)$/.exec(String(item.symbol || ""));
    if (m) ticker = m[1];
  }
  if (!ticker) return null;
  return state.knownStocks.has(ticker) ? ticker : null;
}

function fmtNewsTime(ts) {
  if (!ts) return "—";
  const diff = Date.now() / 1000 - Number(ts);
  if (diff < 60) return "刚刚";
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  if (diff < 7 * 86400) return `${Math.floor(diff / 86400)} 天前`;
  return new Date(Number(ts) * 1000).toLocaleDateString("zh-CN");
}

function showNewsEmpty(message) {
  const list = document.getElementById("news-list");
  list.innerHTML = "";
  const div = el("div", "news-empty");
  div.textContent = message;
  list.appendChild(div);
}

function updateNewsFooter() {
  const countEl = document.getElementById("news-count-text");
  const moreEl = document.getElementById("news-more");
  if (newsState.total <= 0) {
    countEl.textContent = "暂无资讯";
    moreEl.classList.add("hidden");
    return;
  }
  countEl.textContent = `近 200 天 · 已显示 ${newsState.items.length}/${newsState.total} 条`;
  moreEl.classList.toggle("hidden", newsState.items.length >= newsState.total);
}

function safeNewsUrl(value) {
  if (!value) return null;
  try {
    const u = new URL(value, location.origin);
    return (u.protocol === "http:" || u.protocol === "https:") ? u.href : null;
  } catch {
    return null;
  }
}

function renderNewsItems(items) {
  const list = document.getElementById("news-list");
  list.innerHTML = "";
  if (!items.length) return;
  for (const item of items) {
    const card = document.createElement("a");
    card.className = "news-item";
    card.dataset.tier = item.tier || "normal";
    const href = safeNewsUrl(item.url);
    if (href) {
      card.href = href;
      card.target = "_blank";
      card.rel = "noopener noreferrer";
    } else {
      card.href = "#";
      card.addEventListener("click", (e) => e.preventDefault());
    }

    const meta = el("div", "news-item-meta");
    meta.appendChild(el("span", "news-source", item.source || item.source_id || "资讯"));
    if (item.tier === "breaking") {
      meta.appendChild(el("span", "news-tier breaking", "突发"));
    } else if (item.tier === "important") {
      meta.appendChild(el("span", "news-tier important", "重要"));
    }
    meta.appendChild(el("span", "news-time", fmtNewsTime(item.published_at)));
    card.appendChild(meta);

    const title = el("div", "news-headline", item.title || "");
    card.appendChild(title);

    const summary = String(item.summary || "").trim();
    if (summary && summary !== item.title) {
      card.appendChild(el("div", "news-summary", summary));
    }
    list.appendChild(card);
  }
}

async function loadNews(ticker, reset) {
  if (!ticker) return;
  const seq = ++newsState.seq;
  if (reset) {
    newsState.items = [];
    newsState.total = 0;
    newsState.first = null;
    newsState.last = null;
    newsState.symbol = ticker;
    document.getElementById("news-meta").textContent = `${ticker} · 加载中…`;
    showNewsEmpty(`正在加载 ${ticker} 近 200 天资讯…`);
    document.getElementById("news-count-text").textContent = "加载中…";
    document.getElementById("news-more").classList.add("hidden");
  }
  const offset = reset ? 0 : newsState.items.length;
  const params = new URLSearchParams({
    symbol: ticker, days: "200", limit: String(newsState.limit), offset: String(offset),
  });
  try {
    const r = await fetch(`/api/news?${params.toString()}`);
    if (seq !== newsState.seq) return;
    const data = await r.json().catch(() => ({}));
    if (seq !== newsState.seq) return;
    if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
    const incoming = Array.isArray(data.items) ? data.items : [];
    const merged = reset ? incoming : newsState.items.concat(incoming);
    const seen = new Set();
    newsState.items = merged.filter((it) => {
      if (!it.id || seen.has(it.id)) return false;
      seen.add(it.id);
      return true;
    });
    newsState.total = Number(data.total || 0);
    newsState.first = data.first_published_at || null;
    newsState.last = data.last_published_at || null;
    const activeDays = Number(data.active_days || 0);
    const spanDays = Number(data.span_days || 0);
    let metaText = `${ticker} · ${newsState.total} 条 · 有记录 ${activeDays} 天`;
    if (spanDays > activeDays) metaText += `（跨度 ${spanDays} 天）`;
    document.getElementById("news-meta").textContent = metaText;
    if (!newsState.items.length) {
      showNewsEmpty(
        "暂无该股资讯。\n资讯库会持续累积，稍后刷新即可；采集源包括财联社与主流财经 RSS。"
      );
    } else {
      renderNewsItems(newsState.items);
    }
    updateNewsFooter();
  } catch (e) {
    if (seq !== newsState.seq) return;
    if (!reset) {
      document.getElementById("news-count-text").textContent =
        "加载更多失败：" + (e && e.message ? e.message : e);
      return;
    }
    document.getElementById("news-meta").textContent = `${ticker} · 加载失败`;
    showNewsEmpty("资讯加载失败：" + (e && e.message ? e.message : e));
    newsState.total = 0;
    updateNewsFooter();
  }
}

function resetNews(message = "点击左侧卡片查看近 200 天资讯") {
  newsState.seq++;
  newsState.symbol = null;
  newsState.items = [];
  newsState.total = 0;
  newsState.first = null;
  newsState.last = null;
  showNewsEmpty(message);
  const meta = document.getElementById("news-meta");
  if (meta) meta.textContent = "—";
  const status = document.getElementById("news-count-text");
  if (status) status.textContent = "—";
  document.getElementById("news-more").classList.add("hidden");
}

function prepareNews(item) {
  const ticker = stockTicker(item);
  if (!ticker) {
    resetNews("该标的暂无个股资讯；右侧资讯栏保留给股票/ETF。");
    return;
  }
  loadNews(ticker, true);
}

function openKline(key) {
  const item = state.meta && state.meta.items[key];
  if (!item || !window.LightweightCharts) return;
  kl.key = key;
  kl.symbol = item.symbol;
  kl.source = item.source || "";
  kl.bars = [];
  document.getElementById("kl-sym").textContent = item.symbol;
  document.getElementById("kl-name").textContent = item.label || "";
  document.getElementById("kl-tag").textContent =
    item.tag || (item.source === "futu" ? "美股" : "永续");
  document.getElementById("kline-modal").classList.remove("hidden");
  document.getElementById("kline-modal").setAttribute("aria-hidden", "false");
  closeAlertPanel();
  alertState.key = key;
  alertState.item = item;
  updateAlertBadge();
  updateModalQuote();
  prepareNews(item);

  if (pendingInterval && KL_INTERVALS.has(pendingInterval)) {
    kl.interval = pendingInterval;
    pendingInterval = null;
    document.querySelectorAll("#kl-intervals button").forEach((b) => {
      b.classList.toggle("active", b.dataset.interval === kl.interval);
    });
  }

  const host = document.getElementById("kl-chart");
  if (kl.chart) { kl.chart.remove(); kl.chart = null; kl.series = null; }
  kl.alertLines = {};
  host.innerHTML = "";

  const palette = themePalette();
  const chart = LightweightCharts.createChart(host, {
    layout: { background: { type: "solid", color: palette.bg }, textColor: palette.text },
    grid: { vertLines: { color: palette.border }, horzLines: { color: palette.border } },
    timeScale: { borderColor: palette.border, timeVisible: true, secondsVisible: false },
    rightPriceScale: { borderColor: palette.border },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
    width: host.clientWidth || 900,
    height: host.clientHeight || 500,
  });
  const series = chart.addCandlestickSeries({
    upColor: palette.up, downColor: palette.down,
    borderUpColor: palette.up, borderDownColor: palette.down,
    wickUpColor: palette.up, wickDownColor: palette.down,
  });
  kl.chart = chart;
  kl.series = series;

  // 成交量
  const vol = chart.addHistogramSeries({
    priceFormat: { type: "volume" },
    priceScaleId: "vol",
    priceLineVisible: false,
    lastValueVisible: false,
  });
  chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  kl.volumeSeries = vol;

  // 均线
  kl.maSeries = {};
  const maColors = { 5: "#fcd535", 10: "#2dbdb6", 20: "#b18cff", 60: "#929aa5", 200: "#ff9f43" };
  const maParam = new URLSearchParams(location.search).get("ma");
  if (maParam) {
    for (const p of maParam.split(",")) {
      const n = Number(p);
      if (n in kl.showMA) kl.showMA[n] = true;
    }
  }
  for (const p of [5, 10, 20, 60, 200]) {
    const s = chart.addLineSeries({
      color: maColors[p],
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      title: "MA" + p,
    });
    s.applyOptions({ visible: !!kl.showMA[p] });
    kl.maSeries[p] = s;
  }
  kl.highLine = null;
  kl.lowLine = null;
  kl.hovering = false;
  document.querySelectorAll("#kl-ma button").forEach((b) => {
    b.classList.toggle("active", !!kl.showMA[Number(b.dataset.ma)]);
  });
  refreshAlertLines();

  chart.subscribeCrosshairMove((param) => {
    if (!param || !param.time || !param.seriesData) {
      kl.hovering = false;
      showLastLegend();
      return;
    }
    const bar = param.seriesData.get(series);
    if (!bar) {
      kl.hovering = false;
      showLastLegend();
      return;
    }
    kl.hovering = true;
    const v = param.seriesData.get(vol);
    updateLegend(bar, v ? v.value : null);
  });
  const tvEl = document.getElementById("kl-tv");
  const tvSymbol = item.source === "futu"
    ? "NASDAQ:" + String(item.symbol).replace(/^US\./i, "")
    : "BINANCE:" + item.symbol + ".P";
  tvEl.href = "https://www.tradingview.com/chart/?symbol=" + encodeURIComponent(tvSymbol);

  const bnEl = document.getElementById("kl-binance");
  if (String(item.source || "").startsWith("binance")) {
    bnEl.href = "https://www.binance.com/zh-CN/futures/" + encodeURIComponent(String(item.symbol));
    bnEl.classList.remove("hidden");
  } else {
    bnEl.removeAttribute("href");
    bnEl.classList.add("hidden");
  }

  if (kl.ro) kl.ro.disconnect();
  kl.ro = new ResizeObserver(() => {
    if (!kl.chart) return;
    kl.chart.applyOptions({ width: host.clientWidth, height: host.clientHeight });
  });
  kl.ro.observe(host);

  kl.needFit = true;
  kl.loadedLimit = 0;
  const fitAll = new URLSearchParams(location.search).get("fit") === "all";
  if (fitAll) loadKlines(20000, true);
  else loadKlines();
}

async function loadKlines(limitOverride = null, fitAll = false) {
  if (!kl.symbol || !kl.series) return;
  const status = document.getElementById("kl-status");
  status.textContent = fitAll
    ? `加载 ${kl.symbol} ${kl.interval} 全部历史…`
    : `加载 ${kl.symbol} ${kl.interval} K线…`;
  try {
    const isFutu = kl.source === "futu";
    const reqInterval = isFutu && kl.interval === "3m" ? "5m" : kl.interval;
    const limit = limitOverride || (isFutu
      ? (FUTU_LIMIT[reqInterval] || 740)
      : (KL_LIMIT[kl.interval] || 3000));
    const url = isFutu
      ? `/api/futu-klines?symbol=${encodeURIComponent(kl.symbol)}&interval=${encodeURIComponent(reqInterval)}&limit=${limit}`
      : `/api/klines?symbol=${encodeURIComponent(kl.symbol)}&interval=${encodeURIComponent(kl.interval)}&limit=${limit}`;
    const r = await fetch(url);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const raw = await r.json();
    if (!Array.isArray(raw)) throw new Error(raw.error || "bad response");
    const data = raw.map((k) => ({
      time: Math.floor(k[0] / 1000),
      open: +k[1], high: +k[2], low: +k[3], close: +k[4], volume: +k[5],
    }));
    kl.bars = data;
    kl.series.setData(data);
    kl.volumeSeries.setData(data.map((b) => ({
      time: b.time,
      value: b.volume,
      color: b.close >= b.open ? "rgba(246, 70, 93, .45)" : "rgba(14, 203, 129, .45)",
    })));
    for (const p of [5, 10, 20, 60, 200]) {
      if (kl.maSeries[p]) kl.maSeries[p].setData(calcMA(data, p));
    }
    updateHighLow(data);
    showLastLegend();
    kl.loadedLimit = limit;
    if (kl.needFit || fitAll) {
      if (fitAll) {
        kl.chart.timeScale().fitContent();
      } else {
        fitReadable();
      }
      kl.needFit = false;
    }
    const first = data.length ? new Date(data[0].time * 1000) : null;
    const lastBar = data.length ? new Date(data[data.length - 1].time * 1000) : null;
    const range = first && lastBar
      ? `${first.toLocaleDateString("zh-CN")} ~ ${lastBar.toLocaleDateString("zh-CN")}`
      : "";
    status.textContent = `${kl.symbol} · ${kl.interval} · ${data.length} 根K线 · ${range} · 实时更新 · ${new Date().toLocaleTimeString("zh-CN", { hour12: false })}`;
  } catch (e) {
    status.textContent = "K线加载失败：" + (e && e.message ? e.message : e);
  }
}

// 任意周期：用最新成交价实时更新当前蜡烛
function updateKlineFromTick(t) {
  if (!kl.chart || !kl.series || !kl.bars.length || !t || t.price === null || t.price === undefined) return;
  const bucket = bucketStart(kl.interval);
  const price = Number(t.price);
  const last = kl.bars[kl.bars.length - 1];
  if (bucket === last.time) {
    last.close = price;
    last.high = Math.max(last.high, price);
    last.low = Math.min(last.low, price);
    kl.series.update({ time: last.time, open: last.open, high: last.high, low: last.low, close: last.close });
  } else if (bucket > last.time) {
    const bar = {
      time: bucket,
      open: last.close,
      high: Math.max(last.close, price),
      low: Math.min(last.close, price),
      close: price,
    };
    kl.bars.push(bar);
    kl.series.update(bar);
  }

  // 实时更新 MA 末值
  for (const p of [5, 10, 20, 60, 200]) {
    const s = kl.maSeries[p];
    if (!s || kl.bars.length < p) continue;
    let sum = 0;
    for (let i = kl.bars.length - p; i < kl.bars.length; i++) sum += kl.bars[i].close;
    s.update({ time: kl.bars[kl.bars.length - 1].time, value: sum / p });
  }
  if (!kl.hovering) showLastLegend();
}

function closeKline() {
  document.getElementById("kline-modal").classList.add("hidden");
  document.getElementById("kline-modal").setAttribute("aria-hidden", "true");
  if (kl.timer) { clearInterval(kl.timer); kl.timer = null; }
  if (kl.ro) { kl.ro.disconnect(); kl.ro = null; }
  clearAlertLines();
  if (kl.chart) { kl.chart.remove(); kl.chart = null; kl.series = null; }
  kl.key = null;
  kl.symbol = null;
  kl.source = null;
  kl.bars = [];
  kl.volumeSeries = null;
  kl.maSeries = {};
  kl.highLine = null;
  kl.lowLine = null;
  kl.hovering = false;
  kl.loadedLimit = 0;
  document.getElementById("kl-ohlc").innerHTML = "";
  document.getElementById("kl-extremes").innerHTML = "";
  closeAlertPanel();
  alertState.key = null;
  alertState.item = null;
  updateAlertBadge();
}

function updateModalQuote() {
  if (!kl.key) return;
  const t = state.ticks[kl.key];
  const priceEl = document.getElementById("kl-price");
  const chgEl = document.getElementById("kl-change");
  if (!t) {
    priceEl.textContent = "—";
    chgEl.textContent = "—";
    return;
  }
  priceEl.textContent = fmtPrice(t.price);
  priceEl.className = "kl-price " + upDown(t.change_pct);
  chgEl.textContent = fmtPct(t.change_pct);
  chgEl.className = "chg-pill " + upDown(t.change_pct);
}

// ---------------- 官方搜索 / 自选 ----------------

function hideSearchResults() {
  const el = document.getElementById("mk-search-results");
  if (el) el.classList.add("hidden");
}

function showSearchNote(text) {
  const box = document.getElementById("mk-search-results");
  box.innerHTML = "";
  const note = el("div", "sr-note", text);
  box.appendChild(note);
  box.classList.remove("hidden");
}

function renderSearchRow(item, query) {
  const row = el("div", "sr-item");
  row.tabIndex = 0;
  const isBinance = item.source === "binance";
  const sym = isBinance ? (item.symbol || item.ticker) : (item.code || item.symbol);
  row.appendChild(el("span", "sr-sym", sym));
  let label = item.label || item.name || "";
  if (item.name && item.name !== label && /[A-Za-z]/.test(item.name)) {
    label = `${label} · ${item.name}`;
  }
  row.appendChild(el("span", "sr-name", label));
  row.appendChild(el("span", "sr-tag", item.tag || (isBinance ? "永续" : (item.sec_type === "ETF" ? "ETF" : "股票"))));

  const action = el("button", "sr-action");
  if (item.in_watchlist) {
    action.textContent = "− 移除";
    action.classList.add("remove");
  } else {
    action.textContent = "＋ 自选";
  }
  action.addEventListener("click", (e) => {
    e.stopPropagation();
    if (item.in_watchlist) removeWatchlist(item.key);
    else addWatchlist(item, query);
  });
  row.appendChild(action);

  row.addEventListener("click", () => {
    if (item.in_dashboard && item.key) {
      hideSearchResults();
      openKline(item.key);
    }
  });
  return row;
}

function renderOfficialSearch(data) {
  const box = document.getElementById("mk-search-results");
  box.innerHTML = "";
  const items = data.items || [];
  if (!items.length) {
    const lines = [`没有找到「${data.q || ""}」`];
    lines.push("币安查美股永续，富途查美股股票/ETF。");
    if ((data.errors || []).length) lines.push("部分数据源不可用：" + data.errors.join("，"));
    const note = el("div", "sr-note", lines.join("\n"));
    note.style.whiteSpace = "pre-line";
    box.appendChild(note);
    box.classList.remove("hidden");
    return;
  }

  for (const [src, title, sub] of [
    ["binance", "币安官方", "USDT 永续"],
    ["futu", "富途官方", "美股股票 / ETF"],
  ]) {
    const rows = items.filter((it) => it.source === src);
    if (!rows.length) continue;
    const head = el("div", "sr-head");
    head.appendChild(el("b", null, title));
    head.appendChild(el("span", null, sub));
    box.appendChild(head);
    for (const item of rows) box.appendChild(renderSearchRow(item, data.q || ""));
  }
  if ((data.errors || []).length) {
    box.appendChild(el("div", "sr-note", "部分数据源不可用：" + data.errors.join("，")));
  }
  box.classList.remove("hidden");
}

async function runOfficialSearch(query) {
  const q = String(query || "").trim();
  if (!q) { hideSearchResults(); return; }
  const seq = ++state.searchSeq;
  try {
    const r = await fetch(`/api/search?q=${encodeURIComponent(q)}&limit=12`);
    const data = await r.json();
    if (seq !== state.searchSeq) return;
    if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
    renderOfficialSearch(data);
  } catch (e) {
    if (seq !== state.searchSeq) return;
    showSearchNote("搜索失败：" + (e && e.message ? e.message : e));
  }
}

function scheduleOfficialSearch(query) {
  state.searchQuery = String(query || "").trim();
  if (state.searchTimer) clearTimeout(state.searchTimer);
  if (!state.searchQuery) { hideSearchResults(); return; }
  showSearchNote("正在查询币安 / 富途官方库…");
  state.searchTimer = setTimeout(() => runOfficialSearch(state.searchQuery), 280);
}

function showNotice(text, isError = false) {
  const box = document.getElementById("alert-toasts");
  if (!box) return;
  const toast = el("div", "alert-toast");
  if (isError) toast.style.borderLeftColor = "var(--up-red)";
  toast.appendChild(el("div", "at-body", text));
  box.appendChild(toast);
  setTimeout(() => toast.remove(), 6000);
}

async function addWatchlist(item, query) {
  const body = {
    source: item.source,
    name: item.name || item.label || "",
    label: item.label || item.name || "",
    sec_type: item.sec_type || "",
    tag: item.tag || "",
  };
  if (item.source === "binance") body.ticker = item.ticker;
  else body.code = item.code;
  try {
    const r = await fetch("/api/watchlist", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
    showNotice(`已加入自选：${item.label || item.symbol || ""} ${item.symbol || ""}`.trim());
    state.searchQuery = query || state.searchQuery;
    await runOfficialSearch(state.searchQuery);
  } catch (e) {
    showSearchNote("添加自选失败：" + (e && e.message ? e.message : e));
  }
}

async function removeWatchlist(key) {
  if (!key) return;
  try {
    const r = await fetch(`/api/watchlist?key=${encodeURIComponent(key)}`, { method: "DELETE" });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
    const label = (state.meta && state.meta.items[key] && state.meta.items[key].label) || "";
    showNotice(`已移除自选：${label ? label + " " : ""}${key}`);
    if (state.searchQuery) await runOfficialSearch(state.searchQuery);
  } catch (e) {
    showSearchNote("移除自选失败：" + (e && e.message ? e.message : e));
    showNotice("移除自选失败：" + (e && e.message ? e.message : e), true);
  }
}

// ---------------- 价格 / 涨跌幅提醒 ----------------

function loadAlerts() {
  try {
    const raw = JSON.parse(localStorage.getItem(ALERT_STORE_KEY) || "[]");
    if (!Array.isArray(raw)) return [];
    return raw.filter((a) => a && a.key && (a.type === "price" || a.type === "change"))
      .map((a) => ({ ...a, last: null }));
  } catch {
    return [];
  }
}

function saveAlerts() {
  try {
    const clean = alerts.map(({ last, ...rest }) => rest);
    localStorage.setItem(ALERT_STORE_KEY, JSON.stringify(clean));
  } catch { /* ignore */ }
}

function alertItem() {
  return alertState.item || (state.meta && state.meta.items[alertState.key]) || null;
}

function alertCurrentPrice() {
  const t = alertState.key ? state.ticks[alertState.key] : null;
  return t && t.price !== null && t.price !== undefined ? Number(t.price) : null;
}

function requestNotifyPermission() {
  try {
    if ("Notification" in window && Notification.permission === "default") {
      Notification.requestPermission().catch(() => {});
    }
  } catch { /* ignore */ }
}

function alertCondition(a) {
  const sym = a.symbol || a.key;
  if (a.type === "price") {
    return `${sym} · 价格 ${a.dir === "above" ? "≥" : "≤"} ${fmtPrice(a.threshold)}`;
  }
  const v = a.dir === "above" ? a.threshold : -a.threshold;
  return `${sym} · ${a.windowMin}分钟${a.dir === "above" ? "涨幅 ≥" : "跌幅 ≤"} ${v.toFixed(2)}%`;
}

function conditionMet(a, value) {
  if (a.type === "price") {
    return a.dir === "above" ? value >= a.threshold : value <= a.threshold;
  }
  return a.dir === "above" ? value >= a.threshold : value <= -a.threshold;
}

function recordAlertHistory(ticks) {
  const now = Date.now();
  const cutoff = now - 65 * 60 * 1000;
  for (const [key, t] of Object.entries(ticks)) {
    if (!t || t.price === null || t.price === undefined) continue;
    const price = Number(t.price);
    if (!isFinite(price) || price <= 0) continue;
    const arr = alertHistory[key] || (alertHistory[key] = []);
    const last = arr[arr.length - 1];
    if (last && now - last.ts < 1500) last.price = price;
    else arr.push({ ts: now, price });
    while (arr.length > 2 && arr[0].ts < cutoff) arr.shift();
  }
}

function changeOver(key, windowMin) {
  const arr = alertHistory[key];
  if (!arr || arr.length < 2) return null;
  const now = Date.now();
  const last = arr[arr.length - 1];
  let base = arr[0];
  for (let i = arr.length - 1; i >= 0; i--) {
    if (arr[i].ts <= now - windowMin * 60000) { base = arr[i]; break; }
  }
  if (!base || !last || base.price <= 0) return null;
  if (last.ts - base.ts < Math.min(windowMin * 60000 * 0.8, 30000)) return null;
  return ((last.price / base.price) - 1) * 100;
}

async function seedAlertHistory(key) {
  if (alertSeeded.has(key)) return;
  const item = state.meta && state.meta.items[key];
  if (!item) return;
  alertSeeded.add(key);
  const isFutu = item.source === "futu";
  const url = isFutu
    ? `/api/futu-klines?symbol=${encodeURIComponent(item.symbol)}&interval=1m&limit=75`
    : `/api/klines?symbol=${encodeURIComponent(item.symbol)}&interval=1m&limit=75`;
  try {
    const r = await fetch(url);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const raw = await r.json();
    if (!Array.isArray(raw)) throw new Error("bad klines");
    const points = [];
    for (const k of raw) {
      const ts = Number(k[0]) + 60000;
      const price = Number(k[4]);
      if (ts > 0 && price > 0) points.push({ ts, price });
    }
    const map = new Map();
    for (const p of (alertHistory[key] || [])) map.set(Math.round(p.ts / 1000), p);
    for (const p of points) map.set(Math.round(p.ts / 1000), p);
    alertHistory[key] = [...map.values()].sort((a, b) => a.ts - b.ts);
  } catch {
    alertSeeded.delete(key);
  }
}

function seedAlertHistories() {
  const keys = new Set(
    alerts.filter((a) => a.type === "change").map((a) => a.key)
  );
  for (const key of keys) seedAlertHistory(key);
}

function notifyAlert(a, current) {
  const msg = a.type === "price"
    ? `${a.label || a.symbol} 现价 ${fmtPrice(current)}，触发 ${alertCondition(a)}`
    : `${a.label || a.symbol} ${a.windowMin}分钟涨跌幅 ${fmtPct(current)}，触发 ${alertCondition(a)}`;
  try {
    if ("Notification" in window && Notification.permission === "granted") {
      new Notification(`Tboard 提醒 · ${a.symbol}`, { body: msg, tag: a.id });
    }
  } catch { /* ignore */ }
}

function showAlertToast(a, current) {
  const box = document.getElementById("alert-toasts");
  if (!box) return;
  const toast = el("div", "alert-toast");
  toast.appendChild(el("div", "at-title", `🔔 ${a.symbol} · ${a.label || ""}`));
  toast.appendChild(el("div", "at-body", alertCondition(a) + (a.type === "price"
    ? `　现价 ${fmtPrice(current)}`
    : `　当前 ${fmtPct(current)}`)));
  toast.appendChild(el("div", "at-meta",
    new Date().toLocaleString("zh-CN", { hour12: false })));

  const actions = el("div", "at-actions");
  const view = el("button", null, "查看 K 线");
  view.addEventListener("click", () => {
    toast.remove();
    if (state.meta && state.meta.items[a.key]) openKline(a.key);
  });
  const close = el("button", null, "关闭");
  close.addEventListener("click", () => toast.remove());
  actions.appendChild(view);
  actions.appendChild(close);
  toast.appendChild(actions);
  box.appendChild(toast);
  setTimeout(() => toast.remove(), 20000);
}

function triggerAlert(a, current) {
  a.enabled = false;
  a.triggeredAt = Date.now();
  saveAlerts();
  showAlertToast(a, current);
  notifyAlert(a, current);
  if (alertState.key === a.key) renderAlertPanel();
  updateAlertBadge();
  refreshAlertLines();
}

function evaluateAlerts(ticks) {
  if (!alerts.length) return;
  for (const a of alerts) {
    if (!a.enabled) continue;
    const t = ticks[a.key];
    if (!t || t.price === null || t.price === undefined) continue;
    let current = Number(t.price);
    if (a.type === "change") {
      const pct = changeOver(a.key, a.windowMin);
      if (pct === null) continue;
      current = pct;
    }
    const cond = conditionMet(a, current);
    const prev = a.last;
    a.last = current;
    if (cond && (prev === null || prev === undefined || !conditionMet(a, prev))) {
      triggerAlert(a, current);
    }
  }
}

function refreshAlertForm(resetValue) {
  const item = alertItem();
  if (!item) return;
  const typeEl = document.getElementById("alert-type");
  const dirEl = document.getElementById("alert-dir");
  const winWrap = document.getElementById("alert-window-wrap");
  const type = typeEl.value;
  const prevDir = dirEl.value;
  dirEl.innerHTML = "";
  const opts = type === "price"
    ? [["above", "价格 ≥"], ["below", "价格 ≤"]]
    : [["above", "涨幅 ≥"], ["below", "跌幅 ≤"]];
  for (const [value, text] of opts) {
    const o = document.createElement("option");
    o.value = value;
    o.textContent = text;
    dirEl.appendChild(o);
  }
  if (opts.some(([v]) => v === prevDir)) dirEl.value = prevDir;
  winWrap.classList.toggle("hidden", type !== "change");

  const valEl = document.getElementById("alert-value");
  valEl.step = type === "price" ? "0.01" : "0.1";
  if (resetValue) {
    const price = alertCurrentPrice();
    valEl.value = type === "price"
      ? (price === null ? "" : String(Number(price.toFixed(4))))
      : "2";
  }
  const current = alertCurrentPrice();
  const hint = type === "price"
    ? `当前价格 ${fmtPrice(current)}；触发后弹窗 + 浏览器通知一次。`
    : `${document.getElementById("alert-window").value} 分钟涨跌幅 = 窗口起点到现在的百分比；创建后先用最近 1 分钟 K 线补基准。`;
  document.getElementById("alert-hint").textContent = hint;
}

function renderAlertPanel() {
  const list = document.getElementById("alert-list");
  if (!list) return;
  const rows = alerts.filter((a) => a.key === alertState.key);
  document.getElementById("alert-count").textContent = String(rows.length);
  list.innerHTML = "";
  refreshAlertLines();
  if (!rows.length) {
    list.appendChild(el("div", "alert-empty", "暂无提醒，创建一个价格或区间涨跌幅提醒。"));
    return;
  }
  for (const a of rows) {
    const row = el("div", "alert-row");
    row.appendChild(el("div", "alert-cond", alertCondition(a)));
    const status = a.enabled
      ? el("span", "alert-status on", "监控中")
      : el("span", "alert-status hit",
        "已触发 " + new Date(a.triggeredAt || Date.now()).toLocaleTimeString("zh-CN", { hour12: false }));
    row.appendChild(status);
    if (!a.enabled) {
      const arm = el("button", null, "重新启用");
      arm.addEventListener("click", () => {
        a.enabled = true;
        a.triggeredAt = null;
        a.last = null;
        saveAlerts();
        renderAlertPanel();
        updateAlertBadge();
      });
      row.appendChild(arm);
    }
    const del = el("button", null, "删除");
    del.addEventListener("click", () => {
      alerts = alerts.filter((x) => x.id !== a.id);
      saveAlerts();
      renderAlertPanel();
      updateAlertBadge();
    });
    row.appendChild(del);
    list.appendChild(row);
  }
}

function updateAlertBadge() {
  const badge = document.getElementById("alert-badge");
  if (!badge) return;
  if (!alertState.key) {
    badge.classList.add("hidden");
    return;
  }
  const n = alerts.filter((a) => a.key === alertState.key && a.enabled).length;
  badge.textContent = String(n);
  badge.classList.toggle("hidden", n <= 0);
}

function clearAlertLines() {
  if (kl.series) {
    for (const line of Object.values(kl.alertLines || {})) {
      try { kl.series.removePriceLine(line); } catch { /* ignore */ }
    }
  }
  kl.alertLines = {};
}

// 把当前标的的价格提醒画成水平线；涨跌幅提醒不是价格位，不画线。
function refreshAlertLines() {
  clearAlertLines();
  if (!kl.series || !alertState.key || !window.LightweightCharts) return;
  for (const a of alerts) {
    if (a.key !== alertState.key || a.type !== "price") continue;
    const enabled = !!a.enabled;
    const line = kl.series.createPriceLine({
      price: Number(a.threshold),
      color: enabled ? "#fcd535" : "#707a8a",
      lineWidth: 1,
      lineStyle: enabled
        ? LightweightCharts.LineStyle.Dashed
        : LightweightCharts.LineStyle.Dotted,
      axisLabelVisible: true,
      title: `${enabled ? "提醒" : "已触发"} ${a.dir === "above" ? "≥" : "≤"}`,
    });
    kl.alertLines[a.id] = line;
  }
}

function openAlertPanel() {
  if (!alertState.key) return;
  const item = alertItem();
  if (!item) return;
  document.getElementById("alert-symbol").textContent =
    `${item.symbol} · ${item.label || ""}${item.tag ? " · " + item.tag : ""}`;
  document.getElementById("alert-type").value = "price";
  document.getElementById("alert-window").value = "2";
  refreshAlertForm(true);
  renderAlertPanel();
  document.getElementById("alert-modal").classList.remove("hidden");
  document.getElementById("alert-modal").setAttribute("aria-hidden", "false");
  requestNotifyPermission();
}

function closeAlertPanel() {
  const modal = document.getElementById("alert-modal");
  if (modal) {
    modal.classList.add("hidden");
    modal.setAttribute("aria-hidden", "true");
  }
}

function createAlert() {
  const item = alertItem();
  if (!item) return;
  const type = document.getElementById("alert-type").value;
  const dir = document.getElementById("alert-dir").value;
  const threshold = Math.abs(Number(document.getElementById("alert-value").value));
  const windowMin = Number(document.getElementById("alert-window").value) || 2;
  if (!isFinite(threshold) || threshold <= 0) {
    document.getElementById("alert-hint").textContent = "请输入大于 0 的数值。";
    return;
  }
  const alert = {
    id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    key: alertState.key,
    symbol: item.symbol,
    label: item.label || "",
    tag: item.tag || "",
    type, dir, threshold,
    windowMin: type === "change" ? windowMin : 0,
    createdAt: Date.now(),
    triggeredAt: null,
    enabled: true,
    last: null,
  };
  alerts.unshift(alert);
  saveAlerts();
  if (type === "change") seedAlertHistory(alert.key);
  renderAlertPanel();
  updateAlertBadge();
  requestNotifyPermission();
}

function updateFutuSession(ticks) {
  const el = document.getElementById("futu-session");
  if (!el) return;
  let sess = "";
  for (const key of state.futuOrder) {
    const t = ticks[key];
    if (t && t.session) { sess = t.session; break; }
  }
  el.textContent = sess ? (SESSION_LABEL[sess] || sess) : "—";
  el.className = "mk-session " + sess;
}

// ---------------- 控件 ----------------

function setupControls() {
  document.getElementById("theme-toggle").addEventListener("click", () => {
    applyTheme(currentTheme() === "light" ? "dark" : "light");
  });
  document.getElementById("mk-search").addEventListener("input", (e) => {
    const raw = e.target.value;
    state.search = raw.trim().toLowerCase();
    applyVisibility();
    scheduleOfficialSearch(raw);
  });
  document.getElementById("mk-search").addEventListener("focus", (e) => {
    if (String(e.target.value || "").trim() && document.getElementById("mk-search-results").classList.contains("hidden")) {
      scheduleOfficialSearch(e.target.value);
    }
  });
  document.addEventListener("click", (e) => {
    const wrap = document.getElementById("mk-search-wrap");
    if (wrap && !wrap.contains(e.target)) hideSearchResults();
  });

  document.getElementById("kl-close").addEventListener("click", closeKline);
  document.getElementById("kl-backdrop").addEventListener("click", closeKline);
  document.getElementById("kl-alert").addEventListener("click", openAlertPanel);
  document.getElementById("alert-close").addEventListener("click", closeAlertPanel);
  document.getElementById("alert-backdrop").addEventListener("click", closeAlertPanel);
  document.getElementById("alert-type").addEventListener("change", () => refreshAlertForm(true));
  document.getElementById("alert-window").addEventListener("change", () => refreshAlertForm(false));
  document.getElementById("alert-add").addEventListener("click", createAlert);
  document.getElementById("news-refresh").addEventListener("click", () => {
    if (newsState.symbol) loadNews(newsState.symbol, true);
  });
  document.getElementById("news-more").addEventListener("click", () => {
    if (newsState.symbol && newsState.items.length < newsState.total) {
      loadNews(newsState.symbol, false);
    }
  });
  document.getElementById("kl-fit").addEventListener("click", () => {
    fitReadable();
    kl.needFit = false;
  });
  document.getElementById("kl-all").addEventListener("click", () => {
    if (!kl.chart) return;
    if (kl.source === "futu" && (kl.loadedLimit || 0) < 20000) {
      loadKlines(20000, true);
    } else {
      kl.chart.timeScale().fitContent();
      kl.needFit = false;
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const alertModal = document.getElementById("alert-modal");
      if (alertModal && !alertModal.classList.contains("hidden")) {
        closeAlertPanel();
        return;
      }
      hideSearchResults();
      closeKline();
    }
  });
  document.querySelectorAll("#kl-intervals button").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#kl-intervals button").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      kl.interval = btn.dataset.interval;
      kl.needFit = true;
      loadKlines();
    });
  });

  document.querySelectorAll("#kl-ma button").forEach((btn) => {
    btn.addEventListener("click", () => {
      const p = Number(btn.dataset.ma);
      kl.showMA[p] = !kl.showMA[p];
      btn.classList.toggle("active", !!kl.showMA[p]);
      if (kl.maSeries[p]) kl.maSeries[p].applyOptions({ visible: !!kl.showMA[p] });
    });
  });
}

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    if (msg.type === "meta") buildRows(msg);
    else if (msg.type === "snapshot" && state.meta) updateSnapshot(msg);
  };
  ws.onclose = () => setTimeout(connect, 2000);
  ws.onerror = () => { try { ws.close(); } catch {} };
}

const CLOCK_ZONES = [
  ["clock-local", null],
  ["clock-ny", "America/New_York"],
  ["clock-lon", "Europe/London"],
  ["clock-tokyo", "Asia/Tokyo"],
  ["clock-hk", "Asia/Hong_Kong"],
];
const CLOCK_FORMATS = new Map(CLOCK_ZONES.map(([id, tz]) => [
  id,
  new Intl.DateTimeFormat("en-GB", {
    timeZone: tz || undefined,
    hourCycle: "h23",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }),
]));

function updateWorldClocks() {
  const now = new Date();
  for (const [id] of CLOCK_ZONES) {
    const el = document.getElementById(id);
    if (el) el.textContent = CLOCK_FORMATS.get(id).format(now);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  setupControls();
  applyTheme(currentTheme(), false);
  alerts = loadAlerts();
  updateAlertBadge();
  const params = new URLSearchParams(location.search);
  const q = params.get("q");
  if (q) {
    const input = document.getElementById("mk-search");
    input.value = q;
    state.search = q.trim().toLowerCase();
    scheduleOfficialSearch(q);
  }
  updateWorldClocks();
  setInterval(updateWorldClocks, 1000);
  connect();
});
