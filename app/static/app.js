"use strict";

// ============================================================
// Tboard 前端
// - WebSocket 接收 meta（静态结构）与 snapshot（数据）
// - 加密货币/宏观/美股/A股 面板
// - TradingView Advanced Chart 主图，点击行切换品种
// ============================================================

const state = {
  meta: null,
  ticks: {},
  sources: {},
  selectedKey: null,
  chartSymbol: null,
  cardRefs: {},   // key -> {el, price, change, funding, settle, oi, oiUsd, basis, ratio, badge, note}
  macroRefs: {},  // key -> {el, price, chg, tags, label}
  rowRefs: {},    // key -> {tr, price, chg, session, extra}
  built: false,
  chartTimer: null,
};

const EXCHANGE_MAP = {
  TSM: "NYSE", NVO: "NYSE", BABA: "NYSE", V: "NYSE", JPM: "NYSE",
  UNH: "NYSE", XOM: "NYSE", JNJ: "NYSE", WMT: "NYSE", KO: "NYSE",
  SPY: "AMEX", DIA: "AMEX", IWM: "AMEX", VIXY: "AMEX", UUP: "AMEX",
  SMH: "AMEX", GDX: "AMEX", USO: "AMEX", QQQ: "NASDAQ", TLT: "NASDAQ", IBIT: "NASDAQ",
};

// ------------------------------------------------------------
// 工具函数
// ------------------------------------------------------------
function fmtNum(x, dec) {
  if (x === null || x === undefined || isNaN(x)) return "—";
  if (dec === undefined) {
    const a = Math.abs(x);
    dec = a >= 100 ? 2 : a >= 1 ? 3 : 5;
  }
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
  return Number(x).toLocaleString("en-US");
}

function fmtCountdown(ms) {
  if (!ms) return "—";
  let d = ms - Date.now();
  if (d <= 0) return "结算中";
  const h = Math.floor(d / 3600000);
  d -= h * 3600000;
  const m = Math.floor(d / 60000);
  d -= m * 60000;
  const s = Math.floor(d / 1000);
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function ageText(ms) {
  if (ms === null || ms === undefined) return "";
  const s = Math.floor(ms / 1000);
  if (s < 1) return "刚刚";
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  return `${m}m${s % 60}s`;
}

function upDownClass(x) {
  if (x === null || x === undefined || isNaN(x) || x === 0) return "";
  return x > 0 ? "up" : "down";
}

function flash(el, prev, next) {
  if (prev === undefined || next === undefined || prev === next) return;
  if (next > prev) {
    el.classList.remove("flash-up", "flash-down");
    void el.offsetWidth;
    el.classList.add("flash-up");
  } else if (next < prev) {
    el.classList.remove("flash-up", "flash-down");
    void el.offsetWidth;
    el.classList.add("flash-down");
  }
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

// ------------------------------------------------------------
// TradingView 主图
// ------------------------------------------------------------
function tvSymbolFor(item) {
  if (!item) return null;
  const sym = item.symbol || "";
  if (item.market === "crypto") {
    return "BINANCE:" + sym.toUpperCase() + ".P";
  }
  if (sym.toUpperCase().startsWith("US.")) {
    const ticker = sym.slice(3).toUpperCase();
    return (EXCHANGE_MAP[ticker] || "NASDAQ") + ":" + ticker;
  }
  const cn = sym.match(/^(SH|SZ|BJ)\.(\d{6})$/i);
  if (cn) {
    const ex = cn[1].toUpperCase() === "SH" ? "SSE" : cn[1].toUpperCase() === "SZ" ? "SZSE" : "BSE";
    return ex + ":" + cn[2];
  }
  const hk = sym.match(/^HK\.(\d+)$/i);
  if (hk) return "HKEX:" + hk[1].replace(/^0+/, "");
  return null;
}

function setChart(key) {
  const item = state.meta && state.meta.items[key];
  const sym = tvSymbolFor(item);
  if (!sym) return;
  state.selectedKey = key;
  state.chartSymbol = sym;
  const host = document.getElementById("tv-chart");
  const err = document.getElementById("chart-error");
  host.innerHTML = "";
  err.classList.add("hidden");
  document.getElementById("chart-symbol").textContent = sym;

  const container = el("div", "tradingview-widget-container");
  container.style.height = "100%";
  container.style.width = "100%";
  const inner = el("div", "tradingview-widget-container__widget");
  inner.style.height = "100%";
  inner.style.width = "100%";
  container.appendChild(inner);
  host.appendChild(container);

  const script = document.createElement("script");
  script.src = "https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js";
  script.async = true;
  script.innerHTML = JSON.stringify({
    autosize: true,
    symbol: sym,
    interval: "15",
    timezone: "Asia/Shanghai",
    theme: "dark",
    style: "1",
    locale: "zh_CN",
    allow_symbol_change: true,
    details: false,
    hide_side_toolbar: false,
    studies: [],
    support_host: "https://www.tradingview.com",
  });
  script.onerror = () => err.classList.remove("hidden");
  container.appendChild(script);

  // 8s 后仍无 iframe 则提示加载失败
  if (state.chartTimer) clearTimeout(state.chartTimer);
  state.chartTimer = setTimeout(() => {
    if (!host.querySelector("iframe")) err.classList.remove("hidden");
  }, 8000);
}

// ------------------------------------------------------------
// 股指期货 / VIX / DXY 对照（TradingView Ticker Tape）
// ------------------------------------------------------------
function initFuturesTape() {
  const host = document.getElementById("tv-tape");
  if (!host) return;
  host.innerHTML = "";
  const container = el("div", "tradingview-widget-container");
  const inner = el("div", "tradingview-widget-container__widget");
  container.appendChild(inner);
  host.appendChild(container);
  const script = document.createElement("script");
  script.src = "https://s3.tradingview.com/external-embedding/embed-widget-ticker-tape.js";
  script.async = true;
  script.innerHTML = JSON.stringify({
    symbols: [
      { proName: "CME_MINI:ES1!", title: "标普期货 ES" },
      { proName: "CME_MINI:NQ1!", title: "纳指期货 NQ" },
      { proName: "CBOT_MINI:YM1!", title: "道指期货 YM" },
      { proName: "CME_MINI:RTY1!", title: "罗素期货 RTY" },
      { proName: "CBOE:VIX", title: "VIX" },
      { proName: "TVC:DXY", title: "美元指数" }
    ],
    showSymbolLogo: true,
    isTransparent: true,
    displayMode: "compact",
    colorTheme: "dark",
    locale: "zh_CN"
  });
  script.onerror = () => {
    host.appendChild(el("div", "disclaimer", "TradingView 期货行情加载失败（可能无外网）"));
  };
  container.appendChild(script);
  setTimeout(() => {
    if (!host.querySelector("iframe")) {
      host.appendChild(el("div", "disclaimer", "TradingView 期货行情未加载（可能无外网）"));
    }
  }, 8000);
}

// ------------------------------------------------------------
// 静态结构构建
// ------------------------------------------------------------
function buildStatic(meta) {
  state.meta = meta;
  state.built = true;

  // 加密卡片
  const cc = document.getElementById("crypto-cards");
  cc.innerHTML = "";
  state.cardRefs = {};
  for (const g of meta.groups) {
    if (g.market !== "crypto") continue;
    const key = g.keys[0];
    const item = meta.items[key];
    if (!item) continue;
    if (!state.selectedKey) state.selectedKey = key;

    const card = el("div", "crypto-card");
    card.dataset.key = key;
    card.addEventListener("click", () => setChart(key));

    const head = el("div", "cc-head");
    head.appendChild(el("span", "label", item.label));
    head.appendChild(el("span", "sym", item.symbol));
    const badge = el("span", "badge", "");
    head.appendChild(badge);
    card.appendChild(head);

    const price = el("div", "cc-price", "—");
    const change = el("div", "cc-change", "—");
    card.appendChild(price);
    card.appendChild(change);

    const metrics = el("div", "cc-metrics");
    function metricRow(k) {
      const row = el("div", "row");
      row.appendChild(el("span", "k", k));
      const v = el("span", "v", "—");
      row.appendChild(v);
      metrics.appendChild(row);
      return v;
    }
    const funding = metricRow("资金费率");
    const settle = metricRow("结算倒计时");
    const oi = metricRow("持仓量");
    const oiUsd = metricRow("持仓额");
    const basis = metricRow("基差");
    const ratio = metricRow("多空比");
    card.appendChild(metrics);

    const note = el("div", "cc-stale-note hidden");
    card.appendChild(note);

    cc.appendChild(card);
    const base = (item.symbol || "").replace(/USDT$/i, "").replace(/USDC$/i, "");
    state.cardRefs[key] = { el: card, price, change, funding, settle, oi, oiUsd, basis, ratio, badge, note, base };
  }

  // 宏观：重点项 → 顶部定盘条；其余 → 右侧代理面板
  const tilesHost = document.getElementById("macro-tiles");
  const proxyHost = document.getElementById("proxy-grid");
  tilesHost.innerHTML = "";
  proxyHost.innerHTML = "";
  state.macroRefs = {};
  for (const g of meta.groups) {
    if (g.market !== "macro") continue;
    const key = g.keys[0];
    const item = meta.items[key];
    if (!item) continue;
    const cell = el("div", "macro-cell");
    cell.dataset.key = key;
    cell.addEventListener("click", () => setChart(key));
    cell.appendChild(el("div", "label", item.label));
    const price = el("div", "price", "—");
    const chg = el("div", "chg", "—");
    const tags = el("div", "tags");
    cell.appendChild(price);
    cell.appendChild(chg);
    cell.appendChild(tags);
    (g.prominent ? tilesHost : proxyHost).appendChild(cell);
    state.macroRefs[key] = { el: cell, price, chg, tags, label: item.label };
  }
  initFuturesTape();

  // 美股分组表
  const usHost = document.getElementById("us-tables");
  usHost.innerHTML = "";
  state.rowRefs = {};
  let usGroups = meta.groups.filter((g) => g.market === "us");
  for (const g of usGroups) {
    usHost.appendChild(el("div", "group-title", g.title));
    usHost.appendChild(buildTable(g.keys, "us"));
  }
  if (!usGroups.length) {
    usHost.appendChild(el("div", "empty-note", "尚未配置美股自选。"));
  }

  // A股表
  const cnHost = document.getElementById("cn-table");
  cnHost.innerHTML = "";
  const cnGroups = meta.groups.filter((g) => g.market === "cn");
  for (const g of cnGroups) {
    cnHost.appendChild(buildTable(g.keys, "cn"));
  }
  if (!cnGroups.length) {
    cnHost.appendChild(el("div", "empty-note", "尚未配置 A 股自选。"));
  }

  // 默认主图
  if (state.selectedKey) setChart(state.selectedKey);
}

function buildTable(keys, market) {
  const table = el("table", "quote-table");
  const thead = el("thead");
  const htr = el("tr");
  ["名称", "价格", "涨跌幅", "状态"].forEach((h) => htr.appendChild(el("th", "", h)));
  thead.appendChild(htr);
  table.appendChild(thead);
  const tbody = el("tbody");
  const rows = [];
  for (const key of keys) {
    const item = state.meta.items[key];
    if (!item) continue;
    // 同一 key 可能在多个分组出现；rowRefs 用 key 覆盖，仍能正确显示
    const tr = el("tr");
    tr.dataset.key = key;
    tr.addEventListener("click", () => setChart(key));
    const tdName = el("td", "name", item.label);
    const tdPrice = el("td", "", "—");
    const tdChg = el("td", "", "—");
    const tdSess = el("td", "");
    tr.appendChild(tdName);
    tr.appendChild(tdPrice);
    tr.appendChild(tdChg);
    tr.appendChild(tdSess);
    tbody.appendChild(tr);
    rows.push(tr);
    if (!state.rowRefs[key]) state.rowRefs[key] = [];
    state.rowRefs[key].push({ tr, price: tdPrice, chg: tdChg, session: tdSess });
  }
  table.appendChild(tbody);

  // 点击"价格"/"涨跌幅"表头排序
  let sortDir = {};
  const headers = htr.querySelectorAll("th");
  const applySort = (field, dir) => {
    const sorted = rows.slice().sort((a, b) => {
      const ta = state.ticks[a.dataset.key];
      const tb = state.ticks[b.dataset.key];
      const va = ta && ta[field] !== null && ta[field] !== undefined ? ta[field] : -Infinity;
      const vb = tb && tb[field] !== null && tb[field] !== undefined ? tb[field] : -Infinity;
      return dir === "asc" ? va - vb : vb - va;
    });
    for (const r of sorted) tbody.appendChild(r);
  };
  [["价格", "price", 1], ["涨跌幅", "change_pct", 2]].forEach(([label, field, idx]) => {
    headers[idx].style.cursor = "pointer";
    headers[idx].title = "点击排序";
    headers[idx].addEventListener("click", () => {
      sortDir[field] = sortDir[field] === "desc" ? "asc" : "desc";
      applySort(field, sortDir[field]);
    });
  });
  return table;
}

// ------------------------------------------------------------
// 数据更新
// ------------------------------------------------------------
function updateSources(sources) {
  state.sources = sources;
  const host = document.getElementById("sources");
  host.innerHTML = "";
  const order = ["binance_futures", "binance_spot", "futu"];
  const labels = {
    binance_futures: "Binance",
    binance_spot: "Binance现货",
    futu: "富途",
  };
  const names = order.filter((n) => sources[n] || n !== "binance_spot" || sources[n]);
  for (const name of order) {
    const s = sources[name];
    const row = el("span", "source " + (s && s.connected ? "up" : "down"));
    row.appendChild(el("span", "dot"));
    row.appendChild(el("span", "name", labels[name] || name));
    if (s) {
      let detail = s.connected ? "在线" : (s.detail || "离线");
      if (s.error_count) detail += ` · 错误${s.error_count}`;
      if (s.reconnects) detail += ` · 重连${s.reconnects}`;
      row.appendChild(el("span", "detail", detail));
    } else {
      row.appendChild(el("span", "detail", "未启动"));
    }
    host.appendChild(row);
  }
}

function updateCrypto(ticks) {
  for (const [key, ref] of Object.entries(state.cardRefs)) {
    const t = ticks[key];
    if (!t) continue;
    const prev = state.ticks[key];
    flash(ref.price, prev ? prev.price : undefined, t.price);

    const priceTxt = fmtNum(t.price, t.price !== null && t.price !== undefined && t.price >= 1000 ? 1 : undefined);
    ref.price.textContent = priceTxt;
    ref.change.textContent = fmtPct(t.change_pct);
    ref.change.className = "cc-change " + upDownClass(t.change_pct);

    const ex = t.extra || {};
    ref.funding.textContent = ex.funding_rate !== undefined && ex.funding_rate !== null
      ? (ex.funding_rate * 100).toFixed(4) + "%" : "—";
    ref.settle.dataset.next = ex.next_funding_ts || "";
    ref.settle.textContent = fmtCountdown(ex.next_funding_ts);

    if (ex.open_interest !== undefined && ex.open_interest !== null) {
      ref.oi.textContent = fmtCompact(ex.open_interest) + (ref.base ? " " + ref.base : "");
      const mark = ex.mark_price || t.price;
      ref.oiUsd.textContent = mark ? "$" + fmtCompact(ex.open_interest * mark) : "—";
    } else {
      ref.oi.textContent = "—";
      ref.oiUsd.textContent = "—";
    }

    if (ex.basis !== undefined && ex.basis !== null) {
      ref.basis.textContent = (ex.basis > 0 ? "+" : "") + fmtNum(ex.basis, 2) +
        " (" + fmtPct(ex.basis_pct) + ")";
      ref.basis.className = "v " + upDownClass(ex.basis);
    } else {
      ref.basis.textContent = "—";
      ref.basis.className = "v";
    }

    if (ex.long_short_ratio !== undefined && ex.long_short_ratio !== null) {
      ref.ratio.textContent = Number(ex.long_short_ratio).toFixed(2) +
        (ex.taker_ratio ? " / " + Number(ex.taker_ratio).toFixed(2) : "");
    } else {
      ref.ratio.textContent = "—";
    }

    // 质量/新鲜度
    if (t.stale) {
      ref.el.classList.add("stale");
      ref.badge.textContent = "延迟 " + Math.round((t.age_ms || 0) / 1000) + "s";
      ref.badge.className = "badge stale";
      ref.note.classList.remove("hidden");
      ref.note.textContent = "数据延迟 " + ((t.age_ms || 0) / 1000).toFixed(1) + "s，谨慎参考";
    } else {
      ref.el.classList.remove("stale");
      ref.badge.textContent = "实时";
      ref.badge.className = "badge realtime";
      ref.note.classList.add("hidden");
    }
  }
}

function updateMacro(ticks) {
  for (const [key, ref] of Object.entries(state.macroRefs)) {
    const t = ticks[key];
    if (!t) continue;
    const prev = state.ticks[key];
    flash(ref.price, prev ? prev.price : undefined, t.price);
    ref.price.textContent = fmtNum(t.price);
    ref.price.className = "price " + upDownClass(t.change_pct);
    ref.chg.textContent = fmtPct(t.change_pct);
    ref.chg.className = "chg " + upDownClass(t.change_pct);
    ref.tags.innerHTML = "";
    if (t.stale) {
      ref.el.classList.add("stale");
      ref.tags.appendChild(el("span", "badge stale", "延迟 " + Math.round((t.age_ms || 0) / 1000) + "s"));
    } else {
      ref.el.classList.remove("stale");
      if (t.session === "closed") {
        ref.tags.appendChild(el("span", "badge closed", "休市"));
      } else if (t.quality === "proxy") {
        ref.tags.appendChild(el("span", "badge proxy", "代理"));
      } else {
        ref.tags.appendChild(el("span", "badge realtime", "实时"));
      }
      if (t.proxy_of) ref.tags.appendChild(el("span", "badge", t.proxy_of));
    }
  }
}

function updateRows(ticks) {
  for (const [key, refs] of Object.entries(state.rowRefs)) {
    const t = ticks[key];
    if (!t) continue;
    const prev = state.ticks[key];
    for (const ref of refs) {
      flash(ref.price, prev ? prev.price : undefined, t.price);
      ref.price.textContent = fmtNum(t.price);
      ref.price.className = upDownClass(t.change_pct);
      ref.chg.textContent = fmtPct(t.change_pct);
      ref.chg.className = upDownClass(t.change_pct);
      ref.session.innerHTML = "";
      const sess = t.session || "";
      if (sess === "closed") {
        ref.tr.classList.remove("stale");
        ref.session.appendChild(el("span", "badge closed", "休市"));
      } else if (t.stale) {
        ref.tr.classList.add("stale");
        ref.session.appendChild(el("span", "badge stale", "延迟 " + Math.round((t.age_ms || 0) / 1000) + "s"));
      } else {
        ref.tr.classList.remove("stale");
        const map = { pre: "盘前", regular: "盘中", post: "盘后", overnight: "夜盘" };
        ref.session.appendChild(el("span", "badge " + sess, map[sess] || "实时"));
      }
    }
  }
}

function updateSnapshot(snap) {
  state.sources = snap.sources || {};
  updateSources(state.sources);
  updateCrypto(snap.ticks || {});
  updateMacro(snap.ticks || {});
  updateRows(snap.ticks || {});
  state.ticks = snap.ticks || {};

  // 美股 / A股 富途状态提示
  const futu = state.sources["futu"];
  const usPanel = document.getElementById("us-panel");
  const cnPanel = document.getElementById("cn-panel");

  let usNote = document.getElementById("futu-note");
  if (!futu || !futu.connected) {
    if (!usNote) {
      usNote = el("div", "empty-note");
      usNote.id = "futu-note";
      usNote.style.color = "var(--warn)";
      usPanel.insertBefore(usNote, document.getElementById("us-tables"));
    }
    usNote.textContent = "富途行情不可用：" + ((futu && futu.detail) || "等待凭证") + "（美股暂不可用）";
  } else if (usNote) {
    usNote.remove();
  }

  let cnNote = document.getElementById("futu-note-cn");
  const cnKeys = (state.meta && state.meta.groups || [])
    .filter((g) => g.market === "cn").flatMap((g) => g.keys);
  const hasCn = cnKeys.some((k) => snap.ticks[k] && snap.ticks[k].price !== null);
  if (futu && futu.connected && !hasCn) {
    if (!cnNote) {
      cnNote = el("div", "empty-note");
      cnNote.id = "futu-note-cn";
      cnNote.style.color = "var(--warn)";
      cnPanel.insertBefore(cnNote, document.getElementById("cn-table"));
    }
    cnNote.textContent = "富途 A股行情无权限：请在富途 AppKey 授权 A股，或使用支持 A股 行情的账户。";
  } else if (cnNote) {
    cnNote.remove();
  }
}

// ------------------------------------------------------------
// 计时器：倒计时 + 时钟
// ------------------------------------------------------------
function tickTimers() {
  for (const ref of Object.values(state.cardRefs)) {
    const next = parseInt(ref.settle.dataset.next || "0", 10);
    if (next) ref.settle.textContent = fmtCountdown(next);
  }
  const now = new Date();
  document.getElementById("clock").textContent =
    now.toLocaleTimeString("zh-CN", { hour12: false }) + " CST";
}

// ------------------------------------------------------------
// WebSocket
// ------------------------------------------------------------
function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.onmessage = (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    if (msg.type === "meta") {
      buildStatic(msg);
    } else if (msg.type === "snapshot") {
      if (!state.built) return;
      updateSnapshot(msg);
    }
  };
  ws.onclose = () => {
    setTimeout(connect, 2000);
  };
  ws.onerror = () => { try { ws.close(); } catch {} };
}

document.addEventListener("DOMContentLoaded", () => {
  setInterval(tickTimers, 1000);
  connect();
});
