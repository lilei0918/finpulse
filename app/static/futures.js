"use strict";

// 美股永续 · 紧凑卡片网格
//  - 币安永续：成交额 > $10M，按成交额倒序，点击看 K 线（实时更新当前蜡烛）
//  - 富途美股：盘前/盘后，同款卡片

const TURNOVER_MIN = 10_000_000;
const INTERVAL_SEC = { "1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400 };
const KL_LIMIT = {
  "1m": 3000, "5m": 3000, "15m": 3000, "1h": 5000, "4h": 5000,
  "1d": 20000, "1w": 20000, "1M": 20000,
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
  refs: {},
  order: [],
  sortField: "turnover",
  sortDir: -1,
  search: "",
  futuRefs: {},
  futuOrder: [],
};

const kl = {
  chart: null, series: null, ro: null, timer: null,
  key: null, symbol: null, interval: "1m", needFit: true, bars: [],
};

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

// ---------------- 构建 ----------------

function buildRows(meta) {
  state.meta = meta;
  const group = (meta.groups || []).find((g) => g.id === "us_perp:all")
    || { keys: Object.keys(meta.items || {}).filter((k) => meta.items[k].market === "us_perp") };
  const keys = group.keys || [];
  state.order = keys;

  const grid = document.getElementById("mk-grid");
  grid.innerHTML = "";
  state.refs = {};

  for (const key of keys) {
    const item = meta.items[key];
    if (!item) continue;

    const card = el("div", "mk-card");
    card.dataset.key = key;

    const head = el("div", "mk-card-head");
    head.appendChild(el("span", "mk-sym", item.symbol || key.replace(".PERP", "")));
    head.appendChild(el("span", "mk-perp", "永续"));
    const name = el("div", "mk-name", item.label || "");

    const foot = el("div", "mk-card-foot");
    const price = el("span", "mk-price", "—");
    const change = el("span", "chg-pill", "—");
    foot.appendChild(price);
    foot.appendChild(change);
    const turnover = el("div", "mk-turnover", "成交额 —");

    card.appendChild(head);
    card.appendChild(name);
    card.appendChild(foot);
    card.appendChild(turnover);
    card.addEventListener("click", () => openKline(key));
    grid.appendChild(card);

    state.refs[key] = {
      card, price, change, turnover,
      sym: (item.symbol || "").toLowerCase(),
      name: (item.label || "").toLowerCase(),
    };
  }

  buildFutu(meta);
  applySort();
  applyVisibility();

  const params = new URLSearchParams(location.search);
  const open = params.get("open");
  const qi = params.get("interval");
  if (qi && KL_INTERVALS.has(qi)) pendingInterval = qi;
  if (open && state.refs[open]) openKline(open);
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
    const card = el("div", "mk-card static");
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
    grid.appendChild(card);

    state.futuRefs[key] = {
      card, price, change, session,
      sym: sym.toLowerCase(),
      name: (item.label || "").toLowerCase(),
      suffix: item.suffix || "",
    };
  }
}

// ---------------- 可见性 / 排序 ----------------

function qualifies(t) {
  if (!t || t.price === null || t.price === undefined) return false;
  const tv = t.extra ? t.extra.turnover : null;
  return tv === null || tv === undefined || Number(tv) >= TURNOVER_MIN;
}

function matchesSearch(ref) {
  return !state.search || ref.sym.includes(state.search) || ref.name.includes(state.search);
}

function applyVisibility() {
  let shown = 0;
  for (const [key, ref] of Object.entries(state.refs)) {
    const show = qualifies(state.ticks[key]) && matchesSearch(ref);
    ref.card.style.display = show ? "" : "none";
    if (show) shown++;
  }
  document.getElementById("mk-count").textContent = `${shown} / ${state.order.length}`;
  document.getElementById("mk-empty").classList.toggle("hidden", shown > 0);

  let fshown = 0;
  for (const [key, ref] of Object.entries(state.futuRefs)) {
    const t = state.ticks[key];
    const show = !!(t && t.price !== null && t.price !== undefined) && matchesSearch(ref);
    ref.card.style.display = show ? "" : "none";
    if (show) fshown++;
  }
  document.getElementById("futu-count").textContent = `${fshown} / ${state.futuOrder.length}`;
  document.getElementById("futu-empty").classList.toggle("hidden", fshown > 0);
}

function sortVal(t, field) {
  if (!t) return -Infinity;
  if (field === "turnover") {
    return t.extra && t.extra.turnover !== null && t.extra.turnover !== undefined
      ? Number(t.extra.turnover) : -Infinity;
  }
  const v = t[field];
  return v !== null && v !== undefined ? v : -Infinity;
}

function applySort() {
  const grid = document.getElementById("mk-grid");
  if (!state.sortField) {
    for (const key of state.order) {
      const r = state.refs[key];
      if (r) grid.appendChild(r.card);
    }
    return;
  }
  const field = state.sortField;
  const dir = state.sortDir;
  const arr = Object.entries(state.refs).slice().sort((a, b) => {
    if (field === "name") return dir * a[1].name.localeCompare(b[1].name);
    const va = sortVal(state.ticks[a[0]], field);
    const vb = sortVal(state.ticks[b[0]], field);
    return dir * (va - vb);
  });
  for (const [, r] of arr) grid.appendChild(r.card);
}

// ---------------- 快照更新 ----------------

function updateSnapshot(snap) {
  const ticks = snap.ticks || {};
  state.ticks = ticks;
  let newest = 0;

  for (const [key, ref] of Object.entries(state.refs)) {
    const t = ticks[key];
    if (!t || t.price === null || t.price === undefined) continue;
    flash(ref.price, state.prevPrices[key], t.price);
    ref.price.textContent = fmtPrice(t.price);
    ref.price.className = "mk-price " + upDown(t.change_pct);
    ref.change.textContent = fmtPct(t.change_pct);
    ref.change.className = "chg-pill " + upDown(t.change_pct);
    const tv = t.extra && t.extra.turnover;
    ref.turnover.textContent = "成交额 " + (tv !== null && tv !== undefined ? "$" + fmtCompact(tv) : "—");
    ref.card.classList.toggle("stale", !!t.stale);
    if (t.ts_recv) newest = Math.max(newest, t.ts_recv);
  }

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
  }

  let up = 0;
  let down = 0;
  let flat = 0;
  for (const [key] of Object.entries(state.refs)) {
    const t = ticks[key];
    if (!qualifies(t)) continue;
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
  updateSource(snap.sources || {});
  if (newest) {
    document.getElementById("mk-updated").textContent =
      "更新 " + new Date(newest).toLocaleTimeString("zh-CN", { hour12: false });
  }
  if (state.sortField) applySort();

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

function openKline(key) {
  const item = state.meta && state.meta.items[key];
  if (!item || !window.LightweightCharts) return;
  kl.key = key;
  kl.symbol = item.symbol;
  kl.bars = [];
  document.getElementById("kl-sym").textContent = item.symbol;
  document.getElementById("kl-name").textContent = item.label || "";
  document.getElementById("kline-modal").classList.remove("hidden");
  document.getElementById("kline-modal").setAttribute("aria-hidden", "false");
  updateModalQuote();

  if (pendingInterval && KL_INTERVALS.has(pendingInterval)) {
    kl.interval = pendingInterval;
    pendingInterval = null;
    document.querySelectorAll("#kl-intervals button").forEach((b) => {
      b.classList.toggle("active", b.dataset.interval === kl.interval);
    });
  }

  const host = document.getElementById("kl-chart");
  if (kl.chart) { kl.chart.remove(); kl.chart = null; kl.series = null; }
  host.innerHTML = "";

  const chart = LightweightCharts.createChart(host, {
    layout: { background: { type: "solid", color: "#1e2329" }, textColor: "#929aa5" },
    grid: { vertLines: { color: "#2b3139" }, horzLines: { color: "#2b3139" } },
    timeScale: { borderColor: "#2b3139", timeVisible: true, secondsVisible: false },
    rightPriceScale: { borderColor: "#2b3139" },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
    width: host.clientWidth || 900,
    height: host.clientHeight || 500,
  });
  const series = chart.addCandlestickSeries({
    upColor: "#f6465d", downColor: "#0ecb81",
    borderUpColor: "#f6465d", borderDownColor: "#0ecb81",
    wickUpColor: "#f6465d", wickDownColor: "#0ecb81",
  });
  kl.chart = chart;
  kl.series = series;

  if (kl.ro) kl.ro.disconnect();
  kl.ro = new ResizeObserver(() => {
    if (!kl.chart) return;
    kl.chart.applyOptions({ width: host.clientWidth, height: host.clientHeight });
  });
  kl.ro.observe(host);

  kl.needFit = true;
  loadKlines();
  if (kl.timer) clearInterval(kl.timer);
  kl.timer = setInterval(loadKlines, 10000);
}

async function loadKlines() {
  if (!kl.symbol || !kl.series) return;
  const status = document.getElementById("kl-status");
  status.textContent = `加载 ${kl.symbol} ${kl.interval} K线…`;
  try {
    const limit = KL_LIMIT[kl.interval] || 3000;
    const url = `/api/klines?symbol=${encodeURIComponent(kl.symbol)}&interval=${encodeURIComponent(kl.interval)}&limit=${limit}`;
    const r = await fetch(url);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const raw = await r.json();
    if (!Array.isArray(raw)) throw new Error(raw.error || "bad response");
    const data = raw.map((k) => ({
      time: Math.floor(k[0] / 1000),
      open: +k[1], high: +k[2], low: +k[3], close: +k[4],
    }));
    kl.bars = data;
    kl.series.setData(data);
    if (kl.needFit) {
      kl.chart.timeScale().fitContent();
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
}

function closeKline() {
  document.getElementById("kline-modal").classList.add("hidden");
  document.getElementById("kline-modal").setAttribute("aria-hidden", "true");
  if (kl.timer) { clearInterval(kl.timer); kl.timer = null; }
  if (kl.ro) { kl.ro.disconnect(); kl.ro = null; }
  if (kl.chart) { kl.chart.remove(); kl.chart = null; kl.series = null; }
  kl.key = null;
  kl.symbol = null;
  kl.bars = [];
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

// ---------------- 控件 ----------------

function setupControls() {
  document.querySelectorAll(".mk-tabs button").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".mk-tabs button").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.sortField = btn.dataset.sort;
      state.sortDir = state.sortField === "name" ? 1 : -1;
      applySort();
    });
  });

  document.getElementById("mk-search").addEventListener("input", (e) => {
    state.search = e.target.value.trim().toLowerCase();
    applyVisibility();
  });

  document.getElementById("kl-close").addEventListener("click", closeKline);
  document.getElementById("kl-backdrop").addEventListener("click", closeKline);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeKline();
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

document.addEventListener("DOMContentLoaded", () => {
  setupControls();
  setInterval(() => {
    document.getElementById("clock").textContent =
      new Date().toLocaleTimeString("zh-CN", { hour12: false }) + " CST";
  }, 1000);
  connect();
});
