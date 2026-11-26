import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Bell, GripVertical, Moon, Search, Settings, Sun, X } from "lucide-react";
import { addWatchlist, removeWatchlist, saveWatchOrder, searchSymbols } from "./api";
import { AlertManager, AlertModal } from "./AlertModal";
import { ChartPanel } from "./Chart";
import { readUiPrefs, writeUiPrefs, type ChartSlot } from "./prefs";
import {
  WATCH_GROUP_ORDER,
  displaySymbol,
  fmtCompact,
  fmtPct,
  fmtPrice,
  groupFor,
  groupLabel,
  sortedWatchKeys,
  useApp,
} from "./store";
import type { Alert, MetaItem, SearchItem, Tick } from "./types";
import { SESSION_LABEL } from "./types";
import "./styles.css";

const CLOCKS: [string, string | null][] = [
  ["本地", null],
  ["美东", "America/New_York"],
  ["UTC", "UTC"],
];

const GRID_GAP = 6;
const CARD_MAX = 150;
const CARD_MIN = 38;

function squareGrid(width: number, height: number, count: number): { cols: number; size: number } {
  if (width <= 0 || height <= 0 || count <= 0) return { cols: 1, size: 120 };
  let best = { cols: 1, size: CARD_MIN };
  for (let cols = 1; cols <= count; cols++) {
    const rows = Math.ceil(count / cols);
    const byWidth = (width - (cols - 1) * GRID_GAP) / cols;
    const byHeight = (height - (rows - 1) * GRID_GAP) / rows;
    const size = Math.min(byWidth, byHeight, CARD_MAX);
    if (size >= best.size) best = { cols, size };
  }
  return { cols: best.cols, size: Math.max(CARD_MIN, Math.floor(best.size)) };
}

function clockText(tz: string | null): string {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: tz || undefined,
    hourCycle: "h23",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(new Date());
}

const BINANCE_SOURCES: [string, string][] = [
  ["binance_futures", "永续"],
  ["binance_spot", "现货"],
  ["binance_us_perps", "美股"],
];

function BinanceLink() {
  const connected = useApp((s) => s.connected);
  const sources = useApp((s) => s.sources);
  const items = BINANCE_SOURCES.map(([id, label]) => ({ id, label, status: sources[id] }));
  const online = items.filter((x) => connected && x.status?.connected).length;
  const known = items.filter((x) => x.status).length;
  const state = !connected || (known > 0 && online === 0) ? "off" : online === items.length ? "on" : known === 0 ? "unknown" : "warn";
  return (
    <div className={`binance-links ${state}`} title={connected ? "币安数据源连接状态" : "WebSocket 已断开"}>
      <span className="bl-label">币安</span>
      {items.map(({ id, label, status }) => {
        const on = connected && status?.connected;
        const cls = !connected || (status && !status.connected) ? "off" : on ? "on" : "unknown";
        return (
          <span className={`bl-item ${cls}`} key={id} title={`${label}：${on ? "已连接" : status?.detail || (connected ? "未连接" : "界面离线")}`}>
            <i />{label}
          </span>
        );
      })}
      <b className="bl-count">{connected ? `${online}/${items.length}` : "离线"}</b>
    </div>
  );
}

function Header() {
  const theme = useApp((s) => s.theme);
  const setTheme = useApp((s) => s.setTheme);
  const connected = useApp((s) => s.connected);
  const sources = useApp((s) => s.sources);
  const alerts = useApp((s) => s.alerts);
  const setAlertsOpen = useApp((s) => s.setAlertsOpen);
  const [, tick] = useState(0);
  const enabledAlerts = alerts.filter((a) => a.enabled).length;
  useEffect(() => {
    const timer = window.setInterval(() => tick((x) => x + 1), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const online = connected && Object.values(sources).some((x) => x.connected);
  return (
    <header className="topbar">
      <div className="brand"><span>TBOARD</span><em>v2</em></div>
      <div className={`live ${online ? "on" : "off"}`}><i />{online ? "LIVE" : "离线"}</div>
      <BinanceLink />
      <div className="clock-row">
        {CLOCKS.map(([label, tz]) => (
          <span className="clock" key={label}><b>{label}</b><span>{clockText(tz)}</span></span>
        ))}
      </div>
      <button className={`icon-btn alert-manage-btn ${alerts.length ? "has" : ""}`} title={`提醒管理（${alerts.length} 条，${enabledAlerts} 条监控中）`} onClick={() => setAlertsOpen(true)}>
        <Bell size={15} />
        {alerts.length > 0 && <span className="icon-badge">{alerts.length}</span>}
      </button>
      <button className="icon-btn" title="切换主题" onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>
        {theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
      </button>
    </header>
  );
}

function Radar({ keys }: { keys: string[] }) {
  const ticks = useApp((s) => s.ticks);
  const meta = useApp((s) => s.meta);
  const stats = useMemo(() => {
    let up = 0, down = 0, flat = 0, volume = 0, sum = 0, n = 0;
    let gainer: [string, Tick] | null = null;
    let loser: [string, Tick] | null = null;
    for (const k of keys) {
      const t = ticks[k];
      if (!t || t.price == null) continue;
      n++;
      if ((t.change_pct ?? 0) > 0) up++;
      else if ((t.change_pct ?? 0) < 0) down++;
      else flat++;
      volume += Number(t.extra?.turnover || 0);
      sum += Number(t.change_pct || 0);
      if (!gainer || Number(t.change_pct) > Number(gainer[1].change_pct)) gainer = [k, t];
      if (!loser || Number(t.change_pct) < Number(loser[1].change_pct)) loser = [k, t];
    }
    return { up, down, flat, volume, avg: n ? sum / n : 0, gainer, loser, n };
  }, [keys, ticks]);
  const total = Math.max(1, stats.up + stats.down + stats.flat);
  return (
    <section className="radar">
      <div className="radar-cell breadth">
        <span className="radar-label">涨跌分布</span>
        <span className="radar-main"><b className="up">▲ {stats.up}</b><b className="flat">▬ {stats.flat}</b><b className="down">▼ {stats.down}</b></span>
        <span className="bar"><i className="up" style={{ width: `${(stats.up / total) * 100}%` }} /><i className="flat" style={{ width: `${(stats.flat / total) * 100}%` }} /><i className="down" style={{ width: `${(stats.down / total) * 100}%` }} /></span>
      </div>
      <div className="radar-cell"><span className="radar-label">24H 成交额</span><span className="radar-value">${fmtCompact(stats.volume)}</span></div>
      <div className="radar-cell"><span className="radar-label">平均涨跌</span><span className={`radar-value ${stats.avg >= 0 ? "up" : "down"}`}>{fmtPct(stats.avg)}</span></div>
      <div className="radar-cell"><span className="radar-label">领涨</span>{stats.gainer ? <button className="pick up" onClick={() => useApp.getState().selectKey(stats.gainer![0])}>{displaySymbol(meta!.items[stats.gainer[0]])}<b>{fmtPct(stats.gainer[1].change_pct)}</b></button> : <span className="dim">--</span>}</div>
      <div className="radar-cell"><span className="radar-label">领跌</span>{stats.loser ? <button className="pick down" onClick={() => useApp.getState().selectKey(stats.loser![0])}>{displaySymbol(meta!.items[stats.loser[0]])}<b>{fmtPct(stats.loser[1].change_pct)}</b></button> : <span className="dim">--</span>}</div>
      <div className="radar-cell"><span className="radar-label">行情覆盖</span><span className="radar-value"><b>{stats.n}</b><em>/{keys.length}</em></span></div>
    </section>
  );
}

function SearchBox({ onPick }: { onPick: () => void }) {
  const [q, setQ] = useState("");
  const [items, setItems] = useState<SearchItem[]>([]);
  const [errors, setErrors] = useState<string[]>([]);
  const [open, setOpen] = useState(false);
  const seq = useRef(0);
  useEffect(() => {
    if (!q.trim()) { setItems([]); setOpen(false); return; }
    const timer = window.setTimeout(async () => {
      const id = ++seq.current;
      try {
        const data = await searchSymbols(q.trim());
        if (id !== seq.current) return;
        setItems(data.items || []);
        setErrors(data.errors || []);
        setOpen(true);
      } catch (e) {
        setErrors([String(e)]);
      }
    }, 280);
    return () => window.clearTimeout(timer);
  }, [q]);

  const add = async (it: SearchItem) => {
    try {
      const payload: Record<string, unknown> = { source: it.source, name: it.name, label: it.label, tag: it.tag || "", sec_type: it.sec_type || "" };
      if (it.source === "binance") payload.ticker = it.ticker;
      else payload.code = it.code;
      await addWatchlist(payload);
      await useApp.getState().reloadWatchlist();
      setQ("");
      setOpen(false);
      onPick();
    } catch (e) {
      setErrors([String(e)]);
    }
  };
  const remove = async (key: string) => {
    try {
      await removeWatchlist(key);
      await useApp.getState().reloadWatchlist();
      setItems((list) => list.map((x) => (x.key === key ? { ...x, in_watchlist: false } : x)));
      onPick();
    } catch (e) {
      setErrors([String(e)]);
    }
  };

  return (
    <div className="search-wrap">
      <Search size={13} className="search-icon" />
      <input className="search" placeholder="搜索代码 / 名称（币安 + 富途）" value={q} onChange={(e) => setQ(e.target.value)} onFocus={() => q && setOpen(true)} />
      {q && <button className="search-clear" onClick={() => { setQ(""); setOpen(false); }}><X size={12} /></button>}
      {open && (
        <div className="search-pop">
          {items.length === 0 && <div className="pop-empty">没有找到结果 {errors.length ? `· ${errors.join(" ")}` : ""}</div>}
          {items.map((it) => (
            <div className="pop-item" key={`${it.source}:${it.symbol}`}>
              <span className="pop-sym">{it.symbol}</span>
              <span className="pop-name">{it.label}{it.name && it.name !== it.label ? ` · ${it.name}` : ""}</span>
              <span className="pop-tag">{it.tag || it.sec_type || "合约"}</span>
              {it.in_watchlist ? (
                <button className="mini danger" onClick={() => remove(it.key!)}>− 移除</button>
              ) : (
                <button className="mini" onClick={() => add(it)}>＋ 自选</button>
              )}
            </div>
          ))}
          {errors.length > 0 && <div className="pop-empty">部分源不可用：{errors.join("，")}</div>}
        </div>
      )}
    </div>
  );
}

function Card({ item, tick, size, onOpen, onRemove, onDragStart, onDrop, onDragEnd, removable = true, dragEnabled = true }: {
  item: MetaItem; tick?: Tick; size: number; onOpen: () => void; onRemove: () => void;
  onDragStart: () => void; onDrop: () => void; onDragEnd: () => void;
  removable?: boolean; dragEnabled?: boolean;
}) {
  const tag = item.tag || "永续";
  const compact = size < 108;
  const tiny = size < 78;
  const group = groupFor(item);
  const price = tick?.price;
  const pct = tick?.change_pct;
  const volume = tick?.extra?.turnover;
  const funding = tick?.extra?.funding_rate;
  const sess = tick?.session ? SESSION_LABEL[tick.session] || tick.session : "";
  const connected = useApp((s) => s.connected);
  const sources = useApp((s) => s.sources);
  const sourceConnected = tick?.source ? sources[tick.source]?.connected !== false : true;
  const offline = !connected || !tick || tick.price == null || !!tick.stale || !sourceConnected;
  const prevPrice = useRef<number | null>(null);
  const flashId = useRef(0);
  const [flash, setFlash] = useState<{ id: number; dir: "up" | "down" } | null>(null);

  useEffect(() => {
    const next = price == null ? null : Number(price);
    if (offline) {
      prevPrice.current = next;
      setFlash(null);
      return;
    }
    const prev = prevPrice.current;
    prevPrice.current = next;
    if (next == null || prev == null || next === prev) return;
    flashId.current += 1;
    setFlash({ id: flashId.current, dir: next > prev ? "up" : "down" });
    const timer = window.setTimeout(() => setFlash(null), 700);
    return () => window.clearTimeout(timer);
  }, [price, tick?.ts_recv, offline]);

  return (
    <div className={`card ${compact ? "compact" : ""} ${tiny ? "tiny" : ""} ${pct != null && pct >= 0 ? "up" : pct != null ? "down" : ""} ${offline ? "offline" : ""}`} data-group={group} data-offline={offline ? "1" : "0"} title={`${displaySymbol(item)} · ${item.label}`} draggable={dragEnabled} onDragStart={(e) => { if (!dragEnabled) return; e.dataTransfer.effectAllowed = "move"; onDragStart(); }} onDragOver={(e) => { if (dragEnabled) e.preventDefault(); }} onDrop={(e) => { if (dragEnabled) { e.preventDefault(); onDrop(); } }} onDragEnd={onDragEnd} onClick={onOpen} data-key={item.key}>
      <div className="card-head">
        <span className="sym">{displaySymbol(item)}</span>
        <span className="tag" data-tag={tag}>{tag}</span>
        {dragEnabled && <span className="drag" title="拖动排序"><GripVertical size={12} /></span>}
        {removable && <button className="remove" title="移除" onClick={(e) => { e.stopPropagation(); onRemove(); }}><X size={11} /></button>}
      </div>
      <div className="name" title={item.label}>{item.label}</div>
      <div className="quote">
        <span key={flash ? flash.id : "idle"} className={`price ${flash ? `flash-${flash.dir}` : ""}`}>{fmtPrice(price)}</span>
        <span className="pct">{fmtPct(pct)}</span>
      </div>
      <div className="sub">
        {offline && <span className="offline-tag">离线</span>}
        <span>{volume != null ? `成交额 $${fmtCompact(volume)}` : "成交额 —"}</span>
        {funding != null ? <span>资金费 {(Number(funding) * 100).toFixed(4)}%</span> : null}
        {sess ? <span>{sess}</span> : null}
      </div>
    </div>
  );
}

function CardGrid({ keys, onOpen, onRemove, onReorder, removable = true, dragEnabled = true }: {
  keys: string[]; onOpen: (k: string) => void; onRemove: (k: string) => void; onReorder: (from: string, to: string) => void;
  removable?: boolean; dragEnabled?: boolean;
}) {
  const meta = useApp((s) => s.meta);
  const ticks = useApp((s) => s.ticks);
  const host = useRef<HTMLDivElement | null>(null);
  const [layout, setLayout] = useState<{ cols: number; size: number } | null>(null);
  const drag = useRef<string | null>(null);

  useLayoutEffect(() => {
    const parent = host.current?.parentElement;
    if (!parent) return;
    const update = () => {
      const cs = getComputedStyle(parent);
      const width = parent.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
      const height = parent.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
      const next = squareGrid(width, height, keys.length);
      setLayout((prev) => (prev && prev.cols === next.cols && prev.size === next.size ? prev : next));
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(parent);
    return () => ro.disconnect();
  }, [keys.length, meta]);

  if (!meta) return <div className="empty">等待元数据…</div>;
  const size = layout?.size ?? 120;
  return (
    <div
      className="grid"
      ref={host}
      style={layout ? { gridTemplateColumns: `repeat(${layout.cols}, ${layout.size}px)`, gridAutoRows: `${layout.size}px` } : undefined}
    >
      {keys.map((k) => {
        const item = meta.items[k];
        if (!item) return null;
        return (
          <Card
            key={k}
            item={item}
            tick={ticks[k]}
            size={size}
            onOpen={() => onOpen(k)}
            onRemove={() => onRemove(k)}
            onDragStart={() => { drag.current = k; }}
            onDrop={() => { if (drag.current && drag.current !== k) onReorder(drag.current, k); drag.current = null; }}
            onDragEnd={() => { drag.current = null; }}
            removable={removable}
            dragEnabled={dragEnabled}
          />
        );
      })}
      {keys.length === 0 && <div className="empty">没有匹配的标的</div>}
    </div>
  );
}

function SettingsModal() {
  const open = useApp((s) => s.settingsOpen);
  const setOpen = useApp((s) => s.setSettingsOpen);
  const theme = useApp((s) => s.theme);
  const setTheme = useApp((s) => s.setTheme);
  if (!open) return null;
  return (
    <div className="modal" onClick={() => setOpen(false)}>
      <div className="modal-panel small" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head"><h3>设置</h3><button className="icon-btn" onClick={() => setOpen(false)}><X size={14} /></button></div>
        <div className="settings-body">
          <div className="setting-row"><span>主题</span><div className="seg"><button className={theme === "dark" ? "on" : ""} onClick={() => setTheme("dark")}>深色</button><button className={theme === "light" ? "on" : ""} onClick={() => setTheme("light")}>浅色</button></div></div>
          <div className="setting-row"><span>默认 K 线</span><b className="mono">3m · 无 MA</b></div>
          <div className="setting-note">新前端由 React + Vite 构建，后端仍是本地 FastAPI。提醒保存在浏览器 localStorage。</div>
        </div>
      </div>
    </div>
  );
}

function Toast({ alert, value, onClose }: { alert: Alert; value: number; onClose: () => void }) {
  return (
    <div className="toast">
      <div className="toast-title">🔔 {alert.symbol} · {alert.label}</div>
      <div className="toast-body">
        {alert.kind === "price" ? `价格 ${alert.dir === "above" ? "≥" : "≤"} ${fmtPrice(alert.threshold)}，现价 ${fmtPrice(value)}` : `${alert.windowMin} 分钟${alert.dir === "above" ? "涨幅 ≥" : "跌幅 ≤"} ${alert.threshold}% ，当前 ${fmtPct(value)}`}
      </div>
      <div className="toast-actions"><button onClick={() => { useApp.getState().selectKey(alert.key); onClose(); }}>查看</button><button onClick={onClose}>关闭</button></div>
    </div>
  );
}

export default function App() {
  const init = useApp((s) => s.init);
  const meta = useApp((s) => s.meta);
  const ticks = useApp((s) => s.ticks);
  const theme = useApp((s) => s.theme);
  const tab = useApp((s) => s.tab);
  const setTab = useApp((s) => s.setTab);
  const category = useApp((s) => s.category);
  const setCategory = useApp((s) => s.setCategory);
  const selectedKey = useApp((s) => s.selectedKey);
  const selectKey = useApp((s) => s.selectKey);
  const order = useApp((s) => s.order);
  const manual = useApp((s) => s.manual);
  const setManualOrder = useApp((s) => s.setManualOrder);
  const alerts = useApp((s) => s.alerts);
  const updateAlert = useApp((s) => s.updateAlert);
  const setAlertOpen = useApp((s) => s.setAlertOpen);
  const setSettingsOpen = useApp((s) => s.setSettingsOpen);
  const watchKeys = useApp((s) => s.watchKeys);
  const futuKeys = useApp((s) => s.futuKeys);
  const [initialUi] = useState(readUiPrefs);
  const [query, setQuery] = useState("");
  const [chartTop, setChartTop] = useState<string | null>(initialUi.chartTop);
  const [chartBottom, setChartBottom] = useState<string | null>(initialUi.chartBottom);
  const [intervalTop, setIntervalTop] = useState(initialUi.intervalTop);
  const [intervalBottom, setIntervalBottom] = useState(initialUi.intervalBottom);
  const [activeSlot, setActiveSlot] = useState<ChartSlot>(initialUi.activeSlot);
  const [toasts, setToasts] = useState<{ alert: Alert; value: number }[]>([]);
  const history = useRef<Record<string, { t: number; p: number }[]>>({});
  const lastValues = useRef<Record<string, number>>({});

  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  useEffect(() => init(), [init]);
  useEffect(() => {
    writeUiPrefs({ chartTop, chartBottom, intervalTop, intervalBottom, activeSlot, tab, category });
  }, [chartTop, chartBottom, intervalTop, intervalBottom, activeSlot, tab, category]);

  useEffect(() => {
    const keys = tab === "watch" ? watchKeys : futuKeys;
    if (!keys.length) return;
    const fallbackTop = keys.find((k) => k.startsWith("NVDAUSDT")) || keys[0];
    const fallbackBottom = keys.find((k) => k !== fallbackTop) || fallbackTop;
    const nextTop = chartTop && keys.includes(chartTop) ? chartTop : fallbackTop;
    const nextBottom = chartBottom && keys.includes(chartBottom) ? chartBottom : fallbackBottom;
    setChartTop(nextTop);
    setChartBottom(nextBottom);
    const current = useApp.getState().selectedKey;
    if (!current || !keys.includes(current)) selectKey(activeSlot === "top" ? nextTop : nextBottom);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, watchKeys, futuKeys]);

  useEffect(() => {
    if (tab !== "watch" || category === "全部" || !meta) return;
    const exists = watchKeys.some((k) => meta.items[k] && groupFor(meta.items[k]) === category);
    if (!exists) setCategory("全部");
  }, [tab, category, meta, watchKeys, setCategory]);

  useEffect(() => {
    const now = Date.now();
    for (const [k, t] of Object.entries(ticks)) {
      if (t.price == null) continue;
      const arr = history.current[k] || (history.current[k] = []);
      if (!arr.length || now - arr[arr.length - 1].t > 1500) arr.push({ t: now, p: Number(t.price) });
      else arr[arr.length - 1].p = Number(t.price);
      const cut = now - 65 * 60_000;
      while (arr.length > 2 && arr[0].t < cut) arr.shift();
    }
    for (const a of alerts) {
      if (!a.enabled) continue;
      const t = ticks[a.key];
      if (!t || t.price == null) continue;
      let value = Number(t.price);
      if (a.kind === "change") {
        const arr = history.current[a.key];
        if (!arr || arr.length < 2) continue;
        const cutoff = now - a.windowMin * 60_000;
        let base = arr[0];
        for (let i = arr.length - 1; i >= 0; i--) if (arr[i].t <= cutoff) { base = arr[i]; break; }
        const last = arr[arr.length - 1];
        if (last.t - base.t < Math.min(a.windowMin * 60_000 * 0.8, 30_000)) continue;
        value = (last.p / base.p - 1) * 100;
      }
      const cond = a.kind === "price"
        ? (a.dir === "above" ? value >= a.threshold : value <= a.threshold)
        : (a.dir === "above" ? value >= a.threshold : value <= -a.threshold);
      const prev = lastValues.current[a.id];
      lastValues.current[a.id] = value;
      if (cond && (prev === undefined || !(a.kind === "price" ? (a.dir === "above" ? prev >= a.threshold : prev <= a.threshold) : (a.dir === "above" ? prev >= a.threshold : prev <= -a.threshold)))) {
        updateAlert(a.id, { enabled: false, triggeredAt: Date.now() });
        setToasts((list) => [{ alert: a, value }, ...list].slice(0, 4));
        try {
          if ("Notification" in window && Notification.permission === "granted") new Notification(`Tboard 提醒 · ${a.symbol}`, { body: `${a.kind === "price" ? fmtPrice(value) : fmtPct(value)}` });
        } catch { /* ignore */ }
      }
    }
  }, [ticks, alerts, updateAlert]);

  const topItem = chartTop && meta ? meta.items[chartTop] : undefined;
  const bottomItem = chartBottom && meta ? meta.items[chartBottom] : undefined;
  const sourceKeys = tab === "watch" ? sortedWatchKeys(useApp.getState()) : futuKeys;
  const filtered = useMemo(() => {
    let keys = sourceKeys;
    if (query.trim()) {
      const q = query.trim().toLowerCase();
      keys = keys.filter((k) => {
        const it = meta?.items[k];
        return it && (it.symbol.toLowerCase().includes(q) || it.label.toLowerCase().includes(q));
      });
    }
    if (tab === "watch" && category !== "全部") keys = keys.filter((k) => meta && groupFor(meta.items[k]) === category);
    if (tab === "watch" && !manual) {
      const rank = new Map(WATCH_GROUP_ORDER.map((g, i) => [g, i]));
      keys = [...keys].sort((a, b) => {
        const ia = meta?.items[a], ib = meta?.items[b];
        if (!ia || !ib) return 0;
        const ga = rank.get(groupFor(ia)) ?? 99, gb = rank.get(groupFor(ib)) ?? 99;
        if (ga !== gb) return ga - gb;
        return Number(ticks[b]?.extra?.turnover ?? -1) - Number(ticks[a]?.extra?.turnover ?? -1);
      });
    }
    return keys;
  }, [sourceKeys, query, category, tab, manual, meta, ticks]);

  const remove = async (key: string) => {
    if (!window.confirm("从自选移除 " + key + "？")) return;
    await removeWatchlist(key);
    await useApp.getState().reloadWatchlist();
    if (selectedKey === key) selectKey(null);
  };

  const reorder = async (from: string, to: string) => {
    const base = [...(manual ? order : sourceKeys)];
    const fi = base.indexOf(from), ti = base.indexOf(to);
    if (fi < 0 || ti < 0) return;
    const next = [...base];
    const [moved] = next.splice(fi, 1);
    next.splice(ti, 0, moved);
    setManualOrder(next);
    try { await saveWatchOrder(next); } catch { /* keep local */ }
  };

  const categories = tab === "watch" ? ["全部", ...WATCH_GROUP_ORDER.filter((g) => sourceKeys.some((k) => meta && groupFor(meta.items[k]) === g))] : ["全部"];

  return (
    <div className="app">
      <Header />
      <div className="page">
        <Radar keys={sourceKeys} />
        <div className="toolbar">
          <div className="tabs">
            <button className={tab === "watch" ? "on" : ""} onClick={() => setTab("watch")}>自选永续</button>
            <button className={tab === "futu" ? "on" : ""} onClick={() => setTab("futu")}>富途美股</button>
          </div>
          <div className="cats">
            {categories.map((c) => <button key={c} className={category === c ? "on" : ""} onClick={() => setCategory(c)}>{c === "全部" ? "全部" : groupLabel(c)}</button>)}
          </div>
          <div className="toolbar-right">
            <input className="filter-input" placeholder="过滤当前列表" value={query} onChange={(e) => setQuery(e.target.value)} />
            <SearchBox onPick={() => setQuery("")} />
            <button className="icon-btn" title="设置" onClick={() => setSettingsOpen(true)}><Settings size={14} /></button>
          </div>
        </div>

        <div className="split">
          <div className="charts">
            <div
              className={`chart-slot ${activeSlot === "top" ? "active" : ""}`}
              onClick={() => { setActiveSlot("top"); if (chartTop) selectKey(chartTop); }}
            >
              <div className="slot-head"><span>上方 K 线</span><em>点击卡片加载到上方</em></div>
              {topItem ? (
                <ChartPanel item={topItem} alerts={alerts} interval={intervalTop} onIntervalChange={setIntervalTop} onAlert={(k) => { selectKey(k); setAlertOpen(true); }} />
              ) : <div className="slot-empty">选择上方标的</div>}
            </div>
            <div
              className={`chart-slot ${activeSlot === "bottom" ? "active" : ""}`}
              onClick={() => { setActiveSlot("bottom"); if (chartBottom) selectKey(chartBottom); }}
            >
              <div className="slot-head"><span>下方 K 线</span><em>点击卡片加载到下方</em></div>
              {bottomItem ? (
                <ChartPanel item={bottomItem} alerts={alerts} interval={intervalBottom} onIntervalChange={setIntervalBottom} onAlert={(k) => { selectKey(k); setAlertOpen(true); }} />
              ) : <div className="slot-empty">选择下方标的</div>}
            </div>
          </div>

          <aside className="watch-side">
            <div className="watch-head">
              <div className="watch-title">自选 <span>{filtered.length}</span></div>
              <div className="slot-switch">
                <span>点击卡片加载到</span>
                <button className={activeSlot === "top" ? "on" : ""} onClick={() => setActiveSlot("top")}>上方</button>
                <button className={activeSlot === "bottom" ? "on" : ""} onClick={() => setActiveSlot("bottom")}>下方</button>
              </div>
            </div>
            <div className="watch-scroll">
              <CardGrid
                keys={filtered}
                onOpen={(k) => {
                  selectKey(k);
                  if (activeSlot === "top") setChartTop(k);
                  else setChartBottom(k);
                }}
                onRemove={remove}
                onReorder={reorder}
                removable={tab === "watch"}
                dragEnabled={tab === "watch"}
              />
            </div>
          </aside>
        </div>
      </div>

      <AlertModal />
      <AlertManager />
      <SettingsModal />
      <div className="toasts">{toasts.map((t, i) => <Toast key={t.alert.id + i} alert={t.alert} value={t.value} onClose={() => setToasts((list) => list.filter((_, j) => j !== i))} />)}</div>
    </div>
  );
}
