"use strict";

// 美股永续 · 紧凑卡片网格：代码 / 名称 / 价格 / 24h 涨跌幅同块显示

const state = {
  meta: null,
  ticks: {},
  prevPrices: {},
  refs: {},
  order: [],
  sortField: "turnover",
  sortDir: -1,
};

const kl = {
  chart: null, series: null, ro: null, timer: null,
  key: null, symbol: null, interval: "1m", needFit: true,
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
  applySort();
  updateCount();

  const open = new URLSearchParams(location.search).get("open");
  if (open && state.refs[open]) openKline(open);
}

function updateCount() {
  const total = state.order.length;
  const visible = Object.values(state.refs).filter((r) => r.card.style.display !== "none").length;
  document.getElementById("mk-count").textContent = `${visible} / ${total}`;
}

function updateSnapshot(snap) {
  const ticks = snap.ticks || {};
  state.ticks = ticks;
  let hasData = 0;
  let newest = 0;
  let up = 0;
  let down = 0;
  let flat = 0;

  for (const [key, ref] of Object.entries(state.refs)) {
    const t = ticks[key];
    if (!t || t.price === null || t.price === undefined) continue;
    hasData++;
    const c = t.change_pct;
    if (c > 0) up++;
    else if (c < 0) down++;
    else flat++;

    flash(ref.price, state.prevPrices[key], t.price);
    ref.price.textContent = fmtPrice(t.price);
    ref.price.className = "mk-price " + upDown(c);
    ref.change.textContent = fmtPct(c);
    ref.change.className = "chg-pill " + upDown(c);
    const tv = t.extra && t.extra.turnover;
    ref.turnover.textContent = "成交额 " + (tv !== null && tv !== undefined ? "$" + fmtCompact(tv) : "—");
    ref.card.classList.toggle("stale", !!t.stale);
    if (t.ts_recv) newest = Math.max(newest, t.ts_recv);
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

  document.getElementById("mk-empty").classList.toggle("hidden", hasData > 0);
  updateCount();
  updateSource(snap.sources || {});
  if (newest) {
    document.getElementById("mk-updated").textContent =
      "更新 " + new Date(newest).toLocaleTimeString("zh-CN", { hour12: false });
  }
  if (state.sortField) applySort();
  updateModalQuote();
}

// ---------------- K 线弹窗（TradingView Lightweight Charts） ----------------

function openKline(key) {
  const item = state.meta && state.meta.items[key];
  if (!item || !window.LightweightCharts) return;
  kl.key = key;
  kl.symbol = item.symbol;
  document.getElementById("kl-sym").textContent = item.symbol;
  document.getElementById("kl-name").textContent = item.label || "";
  document.getElementById("kline-modal").classList.remove("hidden");
  document.getElementById("kline-modal").setAttribute("aria-hidden", "false");
  updateModalQuote();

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

  loadKlines();
  if (kl.timer) clearInterval(kl.timer);
  kl.timer = setInterval(loadKlines, 10000);
  kl.needFit = true;
}

async function loadKlines() {
  if (!kl.symbol || !kl.series) return;
  const status = document.getElementById("kl-status");
  status.textContent = `加载 ${kl.symbol} ${kl.interval} K线…`;
  try {
    const url = `/api/klines?symbol=${encodeURIComponent(kl.symbol)}&interval=${encodeURIComponent(kl.interval)}&limit=500`;
    const r = await fetch(url);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const raw = await r.json();
    if (!Array.isArray(raw)) throw new Error(raw.error || "bad response");
    const data = raw.map((k) => ({
      time: Math.floor(k[0] / 1000),
      open: +k[1], high: +k[2], low: +k[3], close: +k[4],
    }));
    kl.series.setData(data);
    if (kl.needFit) {
      kl.chart.timeScale().fitContent();
      kl.needFit = false;
    }
    status.textContent = `${kl.symbol} · ${kl.interval} · ${data.length} 根K线 · ${new Date().toLocaleTimeString("zh-CN", { hour12: false })}`;
  } catch (e) {
    status.textContent = "K线加载失败：" + (e && e.message ? e.message : e);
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

function updateSource(sources) {
  const host = document.getElementById("sources");
  const s = sources["binance_us_perps"];
  host.innerHTML = "";
  const row = el("span", "source " + (s && s.connected ? "up" : "down"));
  row.appendChild(el("span", "dot"));
  row.appendChild(el("span", "name", "币安美股永续"));
  let detail = "未启动";
  if (s) detail = s.connected ? `在线 · ${s.detail || ""}` : (s.detail || "离线");
  row.appendChild(el("span", "detail", detail));
  host.appendChild(row);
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

function setupControls() {
  document.querySelectorAll(".mk-tabs button").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".mk-tabs button").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const f = btn.dataset.sort;
      if (f === "config") {
        state.sortField = null;
        applySort();
        return;
      }
      if (state.sortField === f) state.sortDir = -state.sortDir;
      else {
        state.sortField = f;
        state.sortDir = f === "name" ? 1 : -1;
      }
      applySort();
    });
  });

  document.getElementById("mk-search").addEventListener("input", (e) => {
    const q = e.target.value.trim().toLowerCase();
    for (const r of Object.values(state.refs)) {
      const hit = !q || r.sym.includes(q) || r.name.includes(q);
      r.card.style.display = hit ? "" : "none";
    }
    updateCount();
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
