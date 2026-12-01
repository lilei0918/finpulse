import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Bell, ChevronDown, ChevronRight, ExternalLink, GripVertical, Layers, Moon, Pin, Search, Settings, Star, Sun, X } from "lucide-react";
import { addWatchRef, addWatchlist, removeWatchlist, saveWatchOrder, searchSymbols } from "./api";
import { AlertManager, AlertModal } from "./AlertModal";
import { ChartPanel, INTERVALS, INTERVAL_LABEL } from "./Chart";
import {
  CONCEPT_ORDER, MARKET_ORDER, PRIMARY_ORDER,
  listingStatusOf, marketLabel, marketOf, primaryOf, subOf, tagsOf,
} from "./classification";
import { DEFAULT_GROUP, naturalGroupId, newGroupId, readGroups, writeGroups, type GroupConfig } from "./groups";
import { LiveNews } from "./LiveNews";
import { DEFAULT_CHART_KEYS, readUiPrefs, writeUiPrefs, type CardSize, type FontFamily, type FontScale } from "./prefs";
import { THEMES, type ThemeId, type Updown } from "./theme";
import { tierFor } from "./thresholds";
import { readWorkspace, writeWorkspace, type WorkspaceMode } from "./workspace";
import { useRenderCount } from "./perf";
import { infoFor, TV_SLUG } from "./info";
import { TRADFI_GROUPS, TRADFI_KEYS, tradfiItemFor } from "./tradfi";
import {
  WATCH_GROUP_ORDER,
  displaySymbol,
  fmtCompact,
  fmtPct,
  fmtPrice,
  groupFor,
  sortedWatchKeys,
  useApp,
  useFiveMinute,
  useSourceConnected,
  useTick,
  useTickQuality,
  useWatchTick,
} from "./store";
import type { Alert, MetaItem, SearchItem, Tick } from "./types";
import { SESSION_LABEL } from "./types";
import btcIcon from "./assets/tokens/btc.png";
import ethIcon from "./assets/tokens/eth.png";
import usdtIcon from "./assets/tokens/usdt.png";
import bnbIcon from "./assets/tokens/bnb.png";
import usdcIcon from "./assets/tokens/usdc.png";
import solIcon from "./assets/tokens/sol.png";
import hypeIcon from "./assets/tokens/hype.png";
import "./styles.css";

const CLOCKS: [string, string | null][] = [
  ["本地", null],
  ["美东", "America/New_York"],
  ["UTC", "UTC"],
];

const PRIMARY_TABS = [
  ["watch", "收藏"],
  ["all", "全部"],
  ["tradfi", "TradFi"],
] as const;

const GRID_GAP = 6;
const CARD_MAX = { auto: 150, small: 100, medium: 130, large: 170 } as const;
const CARD_MIN = 38;

function squareGrid(width: number, height: number, count: number, maxSize = 150): { cols: number; size: number } {
  if (width <= 0 || height <= 0 || count <= 0) return { cols: 1, size: 120 };
  let best = { cols: 1, size: CARD_MIN };
  for (let cols = 1; cols <= count; cols++) {
    const rows = Math.ceil(count / cols);
    const byWidth = (width - (cols - 1) * GRID_GAP) / cols;
    const byHeight = (height - (rows - 1) * GRID_GAP) / rows;
    const size = Math.min(byWidth, byHeight, maxSize);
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

type SpotAsset = {
  id: string;
  label: string;
  key: string;
  icon: string;
  color: string;
  invert?: boolean;
  digits?: number;
};

const SPOT_ASSETS: SpotAsset[] = [
  { id: "BTC", label: "Bitcoin", key: "BTCUSDT.SPOT", icon: btcIcon, color: "#f7931a", digits: 2 },
  { id: "ETH", label: "Ethereum", key: "ETHUSDT.SPOT", icon: ethIcon, color: "#627eea", digits: 2 },
  { id: "USDT", label: "Tether", key: "USDCUSDT.SPOT", icon: usdtIcon, color: "#26a17b", invert: true, digits: 4 },
  { id: "BNB", label: "BNB Chain", key: "BNBUSDT.SPOT", icon: bnbIcon, color: "#f3ba2f", digits: 2 },
  { id: "USDC", label: "USD Coin", key: "USDCUSDT.SPOT", icon: usdcIcon, color: "#2775ca", digits: 4 },
  { id: "SOL", label: "Solana", key: "SOLUSDT.SPOT", icon: solIcon, color: "#9945ff", digits: 2 },
  { id: "HYPE", label: "Hyperliquid", key: "HYPEUSDT.SPOT", icon: hypeIcon, color: "#50d2c1", digits: 2 },
];

function SpotIcon({ asset }: { asset: SpotAsset }) {
  const [ok, setOk] = useState(true);
  if (!ok) return <span className="spot-icon-fallback" style={{ background: asset.color }} />;
  return <img className="spot-icon" src={asset.icon} alt="" draggable={false} onError={() => setOk(false)} />;
}

function spotPrice(asset: SpotAsset, raw: number | null | undefined): string {
  if (raw == null || !Number.isFinite(Number(raw))) return "—";
  const value = asset.invert ? 1 / Number(raw) : Number(raw);
  if (!Number.isFinite(value)) return "—";
  if (asset.digits != null) {
    return value.toLocaleString("en-US", {
      minimumFractionDigits: asset.digits,
      maximumFractionDigits: asset.digits,
    });
  }
  return fmtPrice(value);
}

function SpotTicker() {
  const ticks = useApp((s) => s.ticks);
  return (
    <div className="spot-ticker">
      {SPOT_ASSETS.map((asset) => {
        const tick = ticks[asset.key];
        return (
          <span className={`spot-pill ${tick?.stale ? "offline" : ""}`} key={asset.id} title={`${asset.label} 现货`}>
            <SpotIcon asset={asset} />
            <b>{spotPrice(asset, tick?.price)}</b>
          </span>
        );
      })}
    </div>
  );
}

function MarketModeSwitch() {
  const sources = useApp((s) => s.sources);
  const [mode, setMode] = useState<"binance" | "okx">("binance");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    fetch("/api/market-mode", { cache: "no-store" })
      .then((r) => r.json())
      .then((d) => { if (alive && (d.mode === "okx" || d.mode === "binance")) setMode(d.mode); })
      .catch(() => { /* ignore */ });
    return () => { alive = false; };
  }, []);
  const toggle = async () => {
    if (busy) return;
    const next = mode === "okx" ? "binance" : "okx";
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/market-mode", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: next }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      setMode(data.mode === "okx" ? "okx" : "binance");
    } catch (exc) {
      setError(String(exc));
    } finally {
      setBusy(false);
    }
  };
  const okx = sources.okx;
  return (
    <button
      className={`source-switch ${mode === "okx" ? "okx" : ""} ${okx?.connected ? "on" : ""}`}
      onClick={() => { void toggle(); }}
      disabled={busy}
      title={error || (mode === "okx"
        ? "当前加密行情使用 OKX；点击切回 Binance"
        : "当前加密行情使用 Binance；点击切换到 OKX 备用源")}
    >
      {busy ? "切换中…" : mode === "okx" ? "切回 Binance" : "切到 OKX"}
    </button>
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
      <div className="brand"><span>FINPULSE</span><em>v2</em></div>
      <div className={`live ${online ? "on" : "off"}`}><i />{online ? "LIVE" : "离线"}</div>
      <BinanceLink />
      <MarketModeSwitch />
      <div className="clock-row">
        {CLOCKS.map(([label, tz]) => (
          <span className="clock" key={label}><b>{label}</b><span>{clockText(tz)}</span></span>
        ))}
      </div>
      <button className={`icon-btn alert-manage-btn ${alerts.length ? "has" : ""}`} title={`提醒管理（${alerts.length} 条，${enabledAlerts} 条监控中）`} onClick={() => setAlertsOpen(true)}>
        <Bell size={15} />
        {alerts.length > 0 && <span className="icon-badge">{alerts.length}</span>}
      </button>
      <button className="icon-btn" title={theme === "light" ? "切换到深色主题" : "切换到浅色主题"} onClick={() => setTheme(theme === "light" ? "tradingview" : "light")}>
        {theme === "light" ? <Moon size={15} /> : <Sun size={15} />}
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
        setItems((data.items || []).filter((it) => it.source !== "futu"));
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
      <input className="search" placeholder="搜索代码 / 名称（币安）" value={q} onChange={(e) => setQ(e.target.value)} onFocus={() => q && setOpen(true)} />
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

function CardImpl({ item, size, pinned = false, selected = false, selectMode = false, onToggleSelect, onOpen, onRemove, onDragStart, onDrop, onDragEnd, removable = true, dragEnabled = true }: {
  item: MetaItem; size: number;
  pinned?: boolean; selected?: boolean; selectMode?: boolean; onToggleSelect?: (key: string) => void;
  onOpen: (key: string) => void; onRemove: (key: string) => void;
  onDragStart: () => void; onDrop: () => void; onDragEnd: () => void;
  removable?: boolean; dragEnabled?: boolean;
}) {
  const tick = useTick(item.key);
  const quality = useTickQuality(item.key);
  const connected = useApp((s) => s.connected);
  const sourceConnected = useSourceConnected(item.key);
  const tag = item.tag || "永续";
  const compact = size < 108;
  const tiny = size < 78;
  const group = groupFor(item);
  const price = tick?.price;
  const pct = tick?.change_pct;
  const tier = tierFor(pct, item.market);
  const volume = tick?.extra?.turnover;
  const funding = tick?.extra?.funding_rate;
  const sess = quality?.session ? SESSION_LABEL[quality.session] || quality.session : "";
  const dataStatus = quality?.data_status;
  const offline = !connected
    || !tick
    || tick.price == null
    || dataStatus === "source_offline"
    || dataStatus === "no_data"
    || (!dataStatus && (!!quality?.stale || !sourceConnected));
  const delayed = !offline && (dataStatus === "delayed" || !!quality?.stale);
  const closed = !offline && dataStatus === "closed";
  const statusText = !connected
    ? "界面离线"
    : dataStatus === "source_offline"
      ? "数据源断线"
      : dataStatus === "no_data"
        ? "无数据"
        : delayed
          ? quality?.stale_secs ? `延迟 ${Math.round(quality.stale_secs)}s` : "延迟"
          : closed ? "休市" : "";
  const prevPrice = useRef<number | null>(null);
  const priceRef = useRef<HTMLSpanElement | null>(null);

  useEffect(() => {
    const next = price == null ? null : Number(price);
    if (offline) {
      prevPrice.current = next;
      return;
    }
    const prev = prevPrice.current;
    prevPrice.current = next;
    if (next == null || prev == null || next === prev) return;
    const el = priceRef.current;
    if (!el) return;
    const cls = next > prev ? "flash-up" : "flash-down";
    el.classList.remove("flash-up", "flash-down");
    void el.offsetWidth;
    el.classList.add(cls);
    const timer = window.setTimeout(() => el.classList.remove(cls), 520);
    return () => window.clearTimeout(timer);
  }, [price, offline]);

  return (
    <div className={`card ${compact ? "compact" : ""} ${tiny ? "tiny" : ""} ${pinned ? "pinned" : ""} ${selected ? "selected" : ""} ${pct != null && pct >= 0 ? "up" : pct != null ? "down" : ""} ${offline ? "offline" : ""} ${delayed ? "delayed" : ""} ${closed ? "closed" : ""}`} data-group={group} data-offline={offline ? "1" : "0"} title={`${displaySymbol(item)} · ${item.label}${statusText ? ` · ${statusText}` : ""}${pinned ? " · 已置顶" : ""}`} draggable={dragEnabled} onDragStart={(e) => { if (!dragEnabled) return; e.dataTransfer.effectAllowed = "move"; onDragStart(); }} onDragOver={(e) => { if (dragEnabled) e.preventDefault(); }} onDrop={(e) => { if (dragEnabled) { e.preventDefault(); onDrop(); } }} onDragEnd={onDragEnd} onClick={() => selectMode ? onToggleSelect?.(item.key) : onOpen(item.key)} data-key={item.key}>
      <div className="card-head">
        <span className="sym">{displaySymbol(item)}</span>
        <span className="tag" data-tag={tag}>{tag}</span>
        {statusText && <span className={`state-dot ${offline ? "offline" : delayed ? "delayed" : "closed"}`} title={statusText} />}
        {dragEnabled && <span className="drag" title="拖动排序"><GripVertical size={12} /></span>}
        {removable && <button className="remove" title="移除" onClick={(e) => { e.stopPropagation(); onRemove(item.key); }}><X size={11} /></button>}
        {selected && <span className="select-mark">✓</span>}
      </div>
      <div className="name" title={item.label}>{item.label}</div>
      <div className="quote">
        <span ref={priceRef} className="price">{fmtPrice(price)}</span>
        <span className="pct">{fmtPct(pct)}</span>
      </div>
      <div className="sub">
        {statusText && <span className={`status-tag ${offline ? "offline" : delayed ? "delayed" : "closed"}`}>{statusText}</span>}
        <span>{volume != null ? `成交额 $${fmtCompact(volume)}` : "成交额 —"}</span>
        {funding != null ? <span>资金费 {(Number(funding) * 100).toFixed(4)}%</span> : null}
        {sess ? <span>{sess}</span> : null}
      </div>
    </div>
  );
}

const Card = memo(CardImpl, (a, b) =>
  a.item.key === b.item.key
    && a.item.label === b.item.label
    && a.item.tag === b.item.tag
    && a.size === b.size
    && a.pinned === b.pinned
    && a.selected === b.selected
    && a.selectMode === b.selectMode
    && a.removable === b.removable
    && a.dragEnabled === b.dragEnabled,
);

function CardGrid({ keys, maxSize, onOpen, onRemove, onReorder, removable = true, dragEnabled = true }: {
  keys: string[]; maxSize: number; onOpen: (k: string) => void; onRemove: (k: string) => void; onReorder: (from: string, to: string) => void;
  removable?: boolean; dragEnabled?: boolean;
}) {
  const meta = useApp((s) => s.meta);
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
      const next = squareGrid(width, height, keys.length, maxSize);
      setLayout((prev) => (prev && prev.cols === next.cols && prev.size === next.size ? prev : next));
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(parent);
    return () => ro.disconnect();
  }, [keys.length, meta, maxSize]);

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
            size={size}
            onOpen={onOpen}
            onRemove={onRemove}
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

interface WatchSubsection {
  id: string;
  name: string;
  keys: string[];
  collapsed: boolean;
}

interface WatchSection {
  id: string;
  name: string;
  keys: string[];
  collapsed: boolean;
  subsections?: WatchSubsection[];
}

function groupedGrid(width: number, height: number, sections: WatchSection[], maxSize: number): { cols: number; size: number } {
  const visible = sections.filter((s) => s.keys.length > 0);
  const count = visible.reduce((n, s) => n + s.keys.length, 0);
  if (!width || !height || !count) return { cols: 1, size: 120 };
  let best = { cols: 1, size: CARD_MIN };
  for (let cols = 1; cols <= count; cols++) {
    let fixed = Math.max(0, visible.length - 1) * 8;
    let totalRows = 0;
    for (const section of visible) {
      fixed += 22;
      if (!section.collapsed) {
        const rows = Math.ceil(section.keys.length / cols);
        totalRows += rows;
        fixed += 5 + Math.max(0, rows - 1) * GRID_GAP;
      }
    }
    const byWidth = (width - (cols - 1) * GRID_GAP) / cols;
    const byHeight = (height - fixed) / Math.max(1, totalRows);
    const size = Math.min(byWidth, byHeight, maxSize);
    if (size >= best.size) best = { cols, size };
  }
  return { cols: best.cols, size: Math.max(CARD_MIN, Math.floor(best.size)) };
}

function GroupedGrid({ sections, showHeaders, maxSize, pinned, selected, selectMode, onToggleSelect, onToggleCollapse, onOpen, onRemove, onReorder, removable = true, dragEnabled = true }: {
  sections: WatchSection[]; showHeaders: boolean; maxSize: number;
  pinned: Set<string>; selected: Set<string>; selectMode: boolean;
  onToggleSelect: (key: string) => void; onToggleCollapse: (id: string) => void;
  onOpen: (key: string) => void; onRemove: (key: string) => void; onReorder: (from: string, to: string) => void;
  removable?: boolean; dragEnabled?: boolean;
}) {
  const meta = useApp((s) => s.meta);
  const host = useRef<HTMLDivElement | null>(null);
  const drag = useRef<string | null>(null);
  const [layout, setLayout] = useState<{ cols: number; size: number } | null>(null);
  const visible = showHeaders ? sections.filter((s) => s.keys.length > 0) : sections;
  const allKeys = visible.flatMap((s) => s.keys);

  useLayoutEffect(() => {
    const parent = host.current?.parentElement;
    if (!parent) return;
    const update = () => {
      const cs = getComputedStyle(parent);
      const width = parent.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
      const height = parent.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
      const next = showHeaders
        ? groupedGrid(width, height, visible, maxSize)
        : squareGrid(width, height, allKeys.length, maxSize);
      setLayout((prev) => (prev && prev.cols === next.cols && prev.size === next.size ? prev : next));
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(parent);
    return () => ro.disconnect();
  }, [allKeys.length, showHeaders, maxSize, visible.map((s) => `${s.id}:${s.keys.length}:${s.collapsed}`).join("|"), meta]);

  if (!meta) return <div className="empty">等待元数据…</div>;
  const size = layout?.size ?? 120;
  const renderCard = (k: string) => {
    const item = meta.items[k];
    if (!item) return null;
    return (
      <Card
        key={k}
        item={item}
        size={size}
        pinned={pinned.has(k)}
        selected={selected.has(k)}
        selectMode={selectMode}
        onToggleSelect={onToggleSelect}
        onOpen={onOpen}
        onRemove={onRemove}
        onDragStart={() => { drag.current = k; }}
        onDrop={() => { if (drag.current && drag.current !== k) onReorder(drag.current, k); drag.current = null; }}
        onDragEnd={() => { drag.current = null; }}
        removable={removable && !selectMode}
        dragEnabled={dragEnabled && !selectMode}
      />
    );
  };

  if (!showHeaders) {
    return (
      <div className="grid" ref={host} style={layout ? { gridTemplateColumns: `repeat(${layout.cols}, ${layout.size}px)`, gridAutoRows: `${layout.size}px` } : undefined}>
        {allKeys.map(renderCard)}
        {allKeys.length === 0 && <div className="empty">没有匹配的标的</div>}
      </div>
    );
  }

  return (
    <div className="watch-groups" ref={host}>
      {visible.map((section) => {
        const keys = [...section.keys].sort((a, b) => Number(pinned.has(b)) - Number(pinned.has(a)));
        const pinCount = keys.filter((k) => pinned.has(k)).length;
        return (
          <section className="watch-group" key={section.id}>
            <button className="watch-group-head" onClick={() => onToggleCollapse(section.id)}>
              {section.collapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
              <b>{section.name}</b>
              <span>{keys.length}</span>
              {pinCount > 0 && <em><Pin size={9} /> {pinCount}</em>}
            </button>
            {!section.collapsed && (
              <div className="watch-group-grid" style={{ gridTemplateColumns: `repeat(${layout?.cols || 1}, ${size}px)`, gridAutoRows: `${size}px` }}>
                {keys.map(renderCard)}
              </div>
            )}
          </section>
        );
      })}
      {visible.length === 0 && <div className="empty">没有匹配的标的</div>}
    </div>
  );
}

// 标的标志：加密用币安图标 CDN（失败回退首字母色块），股票/其它用首字母色块。
function logoHue(s: string): number {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) % 360;
  return h;
}

function AssetLogo({ item }: { item: MetaItem }) {
  const base = item.symbol.replace(/(USDT|USD1)$/i, "").replace(/^US\./i, "").toUpperCase();
  const isCrypto = item.market === "crypto";
  const tv = TV_SLUG[base];
  const urls: string[] = [];
  if (isCrypto) urls.push(`/api/logo/${encodeURIComponent(base)}`);
  else urls.push(`/api/logo-stock/${encodeURIComponent(base)}`);
  if (tv) urls.push(`/api/logo-tv/${tv}`);
  const [idx, setIdx] = useState(0);
  if (idx < urls.length) {
    return <img className="wl-logo" src={urls[idx]} alt="" loading="lazy" draggable={false} onError={() => setIdx((i) => i + 1)} />;
  }
  return (
    <span className="wl-logo wl-logo-fallback" style={{ background: `hsl(${logoHue(base)} 45% 36%)` }}>
      {base.slice(0, 2)}
    </span>
  );
}

const WatchRow = memo(function WatchRowImpl({ k, item, pinned, selected, selectMode, removable, dragEnabled, isFav, inWatch, note, onToggleFav, onEditNote, onToggleSelect, onOpen, onRemove, onDragStart, onDrop, onDragEnd }: {
  k: string; item: MetaItem;
  pinned: boolean; selected: boolean; selectMode: boolean; removable: boolean; dragEnabled: boolean;
  isFav: boolean; inWatch: boolean; note?: string;
  onToggleFav: (k: string) => void; onEditNote: (k: string, text: string) => void;
  onToggleSelect: (k: string) => void; onOpen: (k: string) => void; onRemove: (k: string) => void;
  onDragStart: () => void; onDrop: () => void; onDragEnd: () => void;
}) {
  useRenderCount("WatchRow");
  const tick = useWatchTick(k);
  const fiveMinute = useFiveMinute(k);
  const connected = useApp((s) => s.connected);
  const sourceConnected = useSourceConnected(k);
  const priceRef = useRef<HTMLSpanElement | null>(null);
  const prevPrice = useRef<number | null>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [starred, setStarred] = useState(isFav);
  useEffect(() => setStarred(isFav), [isFav]);
  const dataStatus = tick?.data_status;
  const offline = !connected
    || !tick
    || tick.price == null
    || dataStatus === "source_offline"
    || dataStatus === "no_data"
    || (!dataStatus && (!!tick.stale || !sourceConnected));
  const pct = tick?.change_pct;
  const tier = tierFor(pct, item.market);
  const info = infoFor(item.symbol);
  const brief = note || info?.brief;

  useEffect(() => {
    const next = tick?.price == null ? null : Number(tick.price);
    if (offline) {
      prevPrice.current = next;
      return;
    }
    const prev = prevPrice.current;
    prevPrice.current = next;
    if (next == null || prev == null || next === prev) return;
    const el = priceRef.current;
    if (!el) return;
    const cls = next > prev ? "flash-up" : "flash-down";
    el.classList.remove("flash-up", "flash-down");
    void el.offsetWidth;
    el.classList.add(cls);
    const timer = window.setTimeout(() => el.classList.remove(cls), 520);
    return () => window.clearTimeout(timer);
  }, [tick?.price, offline]);

  return (
    <div
      className={`wl-row ${selected ? "selected" : ""} ${pinned ? "pinned" : ""} ${offline ? "offline" : ""} ${tier ? `tier-${tier} ${pct != null && pct >= 0 ? "tier-up" : "tier-down"}` : ""}`}
      draggable={dragEnabled && !selectMode}
      onClick={() => (selectMode ? onToggleSelect(k) : onOpen(k))}
      onDragStart={() => { if (dragEnabled && !selectMode) onDragStart(); }}
      onDragOver={(e) => { if (dragEnabled) e.preventDefault(); }}
      onDrop={(e) => {
        if (!dragEnabled) return;
        e.preventDefault();
        onDrop();
      }}
      onDragEnd={onDragEnd}
    >
      {selectMode && <span className="wl-check">{selected ? "✓" : ""}</span>}
      <button
        className={`wl-star ${starred ? "on" : ""} ${inWatch ? "" : "add"}`}
        title={starred ? "取消收藏" : "设为收藏"}
        onClick={(e) => {
          e.stopPropagation();
          setStarred((v) => !v);
          onToggleFav(k);
        }}
      >
        <Star size={11} fill={starred ? "currentColor" : "none"} />
      </button>
      <AssetLogo item={item} />
      <div className="quote-symbol">
        <span className="wl-sym" title={item.label}>{displaySymbol(item)}</span>
        {editing ? <input className="wl-brief-input" autoFocus value={draft} aria-label="编辑备注"
          onClick={e => e.stopPropagation()} onChange={e => setDraft(e.target.value)}
          onBlur={() => { onEditNote(k, draft); setEditing(false); }}
          onKeyDown={e => {
            if (e.key === "Escape") setEditing(false);
            if (e.key === "Enter") e.currentTarget.blur();
          }} /> :
          <button className="quote-note" title={brief || "编辑备注"} onClick={e => { e.stopPropagation(); setDraft(note || ""); setEditing(true); }}>{note || item.label}</button>}
      </div>
      <span ref={priceRef} className="wl-price">{fmtPrice(tick?.price)}
        {(!connected || dataStatus === "source_offline" || dataStatus === "delayed") && <small className="quote-warning">
          {!connected || dataStatus === "source_offline" ? "离线" : `延迟 ${tick?.stale_secs ?? Math.round((tick?.age_ms ?? 0) / 1000)} 秒`}
        </small>}
      </span>
      <span className={`wl-pct ${fiveMinute == null ? "" : fiveMinute >= 0 ? "up" : "down"}`}>{fmtPct(fiveMinute)}</span>
      <span className={`wl-pct ${pct != null && pct >= 0 ? "up" : pct != null ? "down" : ""} ${tier ? `tier-${tier}` : ""}`}>{fmtPct(pct)}</span>
      {removable && inWatch && !selectMode && (
        <button className="wl-remove" title="移除" onClick={(e) => { e.stopPropagation(); onRemove(k); }}>
          <X size={11} />
        </button>
      )}
    </div>
  );
}, (a, b) =>
  a.k === b.k
  && a.item.label === b.item.label
  && a.item.symbol === b.item.symbol
  && a.pinned === b.pinned
  && a.selected === b.selected
  && a.selectMode === b.selectMode
  && a.removable === b.removable
  && a.dragEnabled === b.dragEnabled
  && a.isFav === b.isFav
  && a.inWatch === b.inWatch
  && a.note === b.note);

// 文档式列表视图：分组内以「合约 | 标的 | 价格 | 涨跌」的紧凑行展示，
// 而不是卡片块（对应 ai-watchlist.md 的表格形态）。
type VirtualListRow =
  | { kind: "section"; section: WatchSection; count: number; pins: number }
  | { kind: "sub"; sub: WatchSubsection; pins: number }
  | { kind: "row"; key: string; sectionId: string };

function GroupedList({ sections, pinned, selected, selectMode, watchSet, favSet, notes, scrollRef, hideSectionHeaders = false, onToggleSelect, onToggleCollapse, onOpen, onRemove, onReorder, onToggleFav, onEditNote, removable = true, dragEnabled = true }: {
  sections: WatchSection[];
  pinned: Set<string>; selected: Set<string>; selectMode: boolean;
  watchSet: Set<string>;
  favSet: Set<string>;
  notes: Record<string, string>;
  scrollRef: React.RefObject<HTMLDivElement | null>;
  hideSectionHeaders?: boolean;
  onToggleSelect: (key: string) => void; onToggleCollapse: (id: string) => void;
  onOpen: (key: string) => void; onRemove: (key: string) => void; onReorder: (from: string, to: string) => void;
  onToggleFav: (key: string) => void;
  onEditNote: (key: string, text: string) => void;
  removable?: boolean; dragEnabled?: boolean;
}) {
  useRenderCount("GroupedList");
  const meta = useApp((s) => s.meta);
  const quoteClock = useApp((s) => s.quoteClock);
  const setSortFrozen = useApp((s) => s.setSortFrozen);
  const drag = useRef<string | null>(null);
  const selectedKey = useApp((s) => s.selectedKey);
  const [sort, setSort] = useState<{ field: "5m" | "24h" | "price"; direction: number } | null>(null);
  const [frozen, setFrozen] = useState<Map<string, number> | null>(null);
  const tickMap = useApp.getState().ticks;
  const fiveMinute = useApp.getState().fiveMinute;
  void quoteClock;
  const value = (key: string) => sort?.field === "5m" ? fiveMinute[key] : sort?.field === "price" ? tickMap[key]?.price : tickMap[key]?.change_pct;
  const ordered = useCallback((keys: string[]) => [...keys].sort((a, b) => {
    if (frozen && sort) return (frozen.get(a) ?? Infinity) - (frozen.get(b) ?? Infinity);
    const pin = Number(pinned.has(b)) - Number(pinned.has(a));
    if (pin || !sort) return pin;
    const x = value(a), y = value(b);
    if (x == null || y == null) return Number(x == null) - Number(y == null);
    return (x - y) * sort.direction;
  }), [frozen, sort, pinned, tickMap, fiveMinute]);

  const visible = useMemo(() => sections.filter((s) => s.keys.length).map((section) => ({
    ...section,
    subsections: section.subsections?.filter((sub) => sub.keys.length),
  })), [sections]);

  const flatItems = useMemo<VirtualListRow[]>(() => {
    const out: VirtualListRow[] = [];
    for (const section of visible) {
      const pins = section.keys.filter((k) => pinned.has(k)).length;
      const total = section.subsections?.length
        ? section.subsections.reduce((n, sub) => n + sub.keys.length, 0)
        : section.keys.length;
      if (!hideSectionHeaders) out.push({ kind: "section", section, count: total, pins });
      if (section.collapsed) continue;
      if (section.subsections?.length) {
        for (const sub of section.subsections) {
          out.push({ kind: "sub", sub, pins: sub.keys.filter((k) => pinned.has(k)).length });
          if (!sub.collapsed) for (const key of ordered(sub.keys)) out.push({ kind: "row", key, sectionId: sub.id });
        }
      } else {
        for (const key of ordered(section.keys)) out.push({ kind: "row", key, sectionId: section.id });
      }
    }
    return out;
  }, [visible, hideSectionHeaders, ordered, pinned]);

  const virtualizer = useVirtualizer({
    count: flatItems.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: (index) => {
      const item = flatItems[index];
      return item?.kind === "row" ? 34 : item?.kind === "sub" ? 21 : 24;
    },
    overscan: 12,
    getItemKey: (index) => {
      const item = flatItems[index];
      if (!item) return index;
      if (item.kind === "row") return `r:${item.sectionId}:${item.key}`;
      if (item.kind === "sub") return `s:${item.sub.id}`;
      return `g:${item.section.id}`;
    },
  });

  const freeze = () => {
    setSortFrozen(true);
    if (sort && !frozen) {
      setFrozen(new Map(visible.flatMap((section) => section.keys.map((k, i) => [k, i] as const))));
    }
  };

  if (!meta) return <div className="empty">等待元数据…</div>;
  const renderRow = (k: string) => {
    const item = meta.items[k];
    if (!item) return null;
    return (
      <WatchRow
        key={k}
        k={k}
        item={item}
        pinned={pinned.has(k)}
        selected={selectMode ? selected.has(k) : selectedKey === k}
        selectMode={selectMode}
        removable={removable}
        dragEnabled={dragEnabled && !selectMode && !sort}
        isFav={favSet.has(k)}
        inWatch={watchSet.has(k)}
        note={notes[k]}
        onToggleFav={onToggleFav}
        onEditNote={onEditNote}
        onToggleSelect={onToggleSelect}
        onOpen={onOpen}
        onRemove={onRemove}
        onDragStart={() => { drag.current = k; }}
        onDrop={() => {
          if (drag.current && drag.current !== k) onReorder(drag.current, k);
          drag.current = null;
        }}
        onDragEnd={() => { drag.current = null; }}
      />
    );
  };

  return (
    <div className={`watch-groups watch-list quote-list ${selectMode ? "selecting" : ""}`} onMouseLeave={() => { setFrozen(null); setSortFrozen(false); }}>
      <div className="wl-cols">
        <span className="quote-caption">币对</span>
        {([["price", "最新价"], ["5m", "5m"], ["24h", "24h"]] as const).map(([field, label]) => (
          <button key={field} className={sort?.field === field ? "sorted" : ""} title={field === "5m" ? "最近五分钟涨跌幅，积累足够行情后显示" : label}
            onClick={() => { setFrozen(null); setSort(sort?.field !== field ? { field, direction: -1 } : sort.direction === -1 ? { field, direction: 1 } : null); }}>
            {label}{sort?.field === field ? sort.direction < 0 ? " ↓" : " ↑" : ""}
          </button>
        ))}
      </div>
      <div className="virtual-list" style={{ height: virtualizer.getTotalSize() }}>
        {virtualizer.getVirtualItems().map((virtual) => {
          const item = flatItems[virtual.index];
          if (!item) return null;
          return (
            <div
              key={virtual.key}
              className={`virtual-row ${item.kind}`}
              style={{ height: virtual.size, transform: `translateY(${virtual.start}px)` }}
              onMouseEnter={item.kind === "row" ? freeze : undefined}
            >
              {item.kind === "section" && (
                <button className="watch-group-head" onClick={() => onToggleCollapse(item.section.id)}>
                  {item.section.collapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
                  <b>{item.section.name}</b>
                  <span>{item.count}</span>
                  {item.pins > 0 && <em><Pin size={9} /> {item.pins}</em>}
                </button>
              )}
              {item.kind === "sub" && (
                <button className="watch-group-head watch-subgroup-head" onClick={() => onToggleCollapse(item.sub.id)}>
                  {item.sub.collapsed ? <ChevronRight size={11} /> : <ChevronDown size={11} />}
                  <b>{item.sub.name}</b>
                  <span>{item.sub.keys.length}</span>
                  {item.pins > 0 && <em><Pin size={9} /> {item.pins}</em>}
                </button>
              )}
              {item.kind === "row" && renderRow(item.key)}
            </div>
          );
        })}
      </div>
      {flatItems.length === 0 && <div className="empty">没有匹配的标的</div>}
    </div>
  );
}

const TradFiRow = memo(function TradFiRowImpl({ k, item, name, brief, selected, inWatch, isFav, premiumPct, note, onToggleFav, onOpen, onEditNote }: {
  k: string; item: MetaItem; name: string; brief: string;
  selected: boolean;
  inWatch: boolean; isFav: boolean;
  premiumPct: number | null;
  note?: string;
  onToggleFav: (k: string) => void;
  onOpen: (k: string) => void; onEditNote: (k: string, text: string) => void;
}) {
  useRenderCount("TradFiRow");
  const tick = useWatchTick(k);
  const connected = useApp((s) => s.connected);
  const sourceConnected = useSourceConnected(k);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [starred, setStarred] = useState(isFav);
  useEffect(() => setStarred(isFav), [isFav]);
  const dataStatus = tick?.data_status;
  const offline = !connected
    || !tick
    || tick.price == null
    || dataStatus === "source_offline"
    || dataStatus === "no_data"
    || (!dataStatus && (!!tick.stale || !sourceConnected));
  const text = note || brief;
  const tier = tierFor(premiumPct, item.market);
  const url = `https://www.binance.com/zh-CN/futures/${item.symbol}`;
  return (
    <div className={`tf-row ${selected ? "selected" : ""} ${offline ? "offline" : ""} ${tier ? `tier-${tier} ${premiumPct != null && premiumPct >= 0 ? "tier-up" : "tier-down"}` : ""}`} onClick={() => onOpen(k)}>
      <div className="tf-main">
        <button
          className={`wl-star ${starred ? "on" : ""} ${inWatch ? "" : "add"}`}
          title={starred ? "取消收藏" : "设为收藏"}
          onClick={(e) => {
            e.stopPropagation();
            setStarred((v) => !v);
            onToggleFav(k);
          }}
        >
          <Star size={11} fill={starred ? "currentColor" : "none"} />
        </button>
        <AssetLogo item={item} />
        <span className="wl-sym">{item.symbol}</span>
        <span className="wl-name" title={name}>{name}</span>
        <span className="wl-price">{fmtPrice(tick?.price)}</span>
        <span className={`wl-pct ${premiumPct != null && premiumPct >= 0 ? "up" : premiumPct != null ? "down" : ""} ${tier ? `tier-${tier}` : ""}`} title={premiumPct == null ? "正股溢价不可用" : "相对正股溢价/折价"}>{premiumPct == null ? "—" : fmtPct(premiumPct)}</span>
        <a
          className="wl-link"
          href={url}
          target="_blank"
          rel="noreferrer"
          title="打开币安合约交易页面"
          onClick={(e) => e.stopPropagation()}
        >
          <ExternalLink size={11} />
        </a>
      </div>
      {editing ? (
        <input
          className="tf-brief-input"
          autoFocus
          value={draft}
          placeholder="备注（回车保存，Esc 取消）"
          onClick={(e) => e.stopPropagation()}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={() => { onEditNote(k, draft); setEditing(false); }}
          onKeyDown={(e) => {
            e.stopPropagation();
            if (e.key === "Enter") { onEditNote(k, draft); setEditing(false); }
            if (e.key === "Escape") { setEditing(false); }
          }}
        />
      ) : (
        <div
          className="tf-brief"
          title={text ? `${text}（双击编辑）` : "双击添加备注"}
          onClick={(e) => e.stopPropagation()}
          onDoubleClick={(e) => { e.stopPropagation(); setDraft(note || ""); setEditing(true); }}
        >
          {text}
        </div>
      )}
    </div>
  );
}, (a, b) =>
  a.k === b.k
  && a.item.symbol === b.item.symbol
  && a.name === b.name
  && a.brief === b.brief
  && a.selected === b.selected
  && a.inWatch === b.inWatch
  && a.isFav === b.isFav
  && a.premiumPct === b.premiumPct
  && a.note === b.note);

// TradFi 目录：按 MD 板块分组，显示名称/简介/实时价格，并提供币安合约页直达。
function TradFiList({ sections, notes, watchSet, favSet, scrollRef, onToggleFav, onToggleCollapse, onOpen, onEditNote }: {
  sections: WatchSection[];
  notes: Record<string, string>;
  watchSet: Set<string>;
  favSet: Set<string>;
  scrollRef: React.RefObject<HTMLDivElement | null>;
  onToggleFav: (key: string) => void;
  onToggleCollapse: (id: string) => void;
  onOpen: (key: string) => void;
  onEditNote: (key: string, text: string) => void;
}) {
  const meta = useApp((s) => s.meta);
  const selectedKey = useApp((s) => s.selectedKey);
  const [premiums, setPremiums] = useState<Record<string, number | null>>({});
  const signature = sections.flatMap((s) => s.keys).join(",");
  useEffect(() => {
    if (!signature) { setPremiums({}); return; }
    let alive = true;
    let timer = 0;
    const keys = signature.split(",");
    const load = async () => {
      let hasData = false;
      try {
        const response = await fetch("/api/premium-batch", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ keys }),
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        const next: Record<string, number | null> = {};
        for (const [key, row] of Object.entries(data.items || {})) {
          const pct = (row as { premium_pct?: number }).premium_pct;
          if (typeof pct === "number") next[key] = pct;
        }
        if (alive) {
          setPremiums(next);
          hasData = Object.keys(next).length > 0;
        }
      } catch { /* keep previous values */ }
      if (alive) timer = window.setTimeout(load, hasData ? 15000 : 4000);
    };
    void load();
    return () => { alive = false; window.clearTimeout(timer); };
  }, [signature]);

  const visible = useMemo(() => sections.filter((s) => s.keys.length > 0), [sections]);
  const total = visible.reduce((n, s) => n + s.keys.length, 0);
  const flat = useMemo(() => {
    const out: ({ kind: "section"; section: WatchSection } | { kind: "row"; key: string })[] = [];
    for (const section of visible) {
      out.push({ kind: "section", section });
      if (section.collapsed) continue;
      for (const key of section.keys) out.push({ kind: "row", key });
    }
    return out;
  }, [visible]);
  const virtualizer = useVirtualizer({
    count: flat.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: (index) => flat[index]?.kind === "row" ? 34 : 24,
    overscan: 12,
    getItemKey: (index) => {
      const item = flat[index];
      return item ? (item.kind === "row" ? `r:${item.key}` : `g:${item.section.id}`) : index;
    },
  });

  if (!meta) return <div className="empty">等待元数据…</div>;
  return (
    <div className="watch-groups watch-list">
      <div className="tf-hint">
        {total} 个合约 · 右侧为相对正股溢价/折价 · 点击加载 K 线 · <ExternalLink size={9} /> 直达币安
      </div>
      <div className="virtual-list" style={{ height: virtualizer.getTotalSize() }}>
        {virtualizer.getVirtualItems().map((virtual) => {
          const item = flat[virtual.index];
          if (!item) return null;
          if (item.kind === "section") {
            return (
              <div key={virtual.key} className="virtual-row section" style={{ height: virtual.size, transform: `translateY(${virtual.start}px)` }}>
                <button className="watch-group-head" onClick={() => onToggleCollapse(item.section.id)}>
                  {item.section.collapsed ? <ChevronRight size={12} /> : <ChevronDown size={12} />}
                  <b>{item.section.name}</b>
                  <span>{item.section.keys.length}</span>
                </button>
              </div>
            );
          }
          const key = item.key;
          const metaItem = meta.items[key];
          if (!metaItem) return null;
          const catalog = tradfiItemFor(key);
          return (
            <div key={virtual.key} className="virtual-row row" style={{ height: virtual.size, transform: `translateY(${virtual.start}px)` }}>
              <TradFiRow
                k={key}
                item={metaItem}
                name={catalog?.name || metaItem.label}
                brief={catalog?.brief || ""}
                selected={selectedKey === key}
                inWatch={watchSet.has(key)}
                isFav={favSet.has(key)}
                premiumPct={premiums[key] ?? null}
                note={notes[key]}
                onToggleFav={onToggleFav}
                onOpen={onOpen}
                onEditNote={onEditNote}
              />
            </div>
          );
        })}
      </div>
      {flat.length === 0 && <div className="empty">没有匹配的标的</div>}
    </div>
  );
}

function GroupManager({ open, onClose, config, keys, setConfig }: {
  open: boolean; onClose: () => void; config: GroupConfig; keys: string[]; setConfig: (next: GroupConfig) => void;
}) {
  // Electron 不支持 window.prompt（调用直接返回 null），新建/重命名分组必须用
  // 应用内输入框，否则点了"没反应"。
  const [adding, setAdding] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<{ id: string; name: string } | null>(null);
  if (!open) return null;
  const countFor = (id: string) => keys.filter((key) => id === DEFAULT_GROUP
    ? !config.assignments[key] || config.assignments[key] === id
    : config.assignments[key] === id).length;
  const commitAdd = () => {
    const name = (adding ?? "").trim().slice(0, 20);
    if (name) setConfig({ ...config, groups: [...config.groups, { id: newGroupId(), name }] });
    setAdding(null);
  };
  const commitRename = () => {
    if (!renaming) return;
    const name = renaming.name.trim().slice(0, 20);
    if (name) setConfig({ ...config, groups: config.groups.map((g) => g.id === renaming.id ? { ...g, name } : g) });
    setRenaming(null);
  };
  const remove = (id: string, name: string) => {
    if (id === DEFAULT_GROUP) return;
    if (!window.confirm(`删除分组「${name}」？组内标的会回到收藏。`)) return;
    const assignments = { ...config.assignments };
    for (const [key, gid] of Object.entries(assignments)) if (gid === id) delete assignments[key];
    setConfig({
      ...config,
      groups: config.groups.filter((g) => g.id !== id),
      assignments,
      collapsed: config.collapsed.filter((gid) => gid !== id && gid !== `watch:${id}` && gid !== `all:g:${id}`),
    });
  };
  return (
    <div className="modal" onClick={onClose}>
      <div className="modal-panel group-manager" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head"><div><h3><Layers size={14} /> 标的分组</h3><span className="dim">{config.groups.length} 个分组</span></div><button className="icon-btn" onClick={onClose}><X size={14} /></button></div>
        <div className="group-manager-actions">
          <button className="mini" onClick={() => setAdding("")}>＋ 新建分组</button>
          <span className="dim">分组显示在「全部 → 我的分组」</span>
        </div>
        <div className="group-manager-note setting-note">
          「收藏」只显示未分组的手动收藏标的；新建分组后，到「全部 → 我的分组」或任意视图点「批量」勾选标的并移动过去。删除分组时组内标的回到「收藏」。
        </div>
        <div className="group-manager-list">
          {adding !== null && (
            <div className="group-manager-row">
              <input
                className="gm-input"
                autoFocus
                placeholder="新分组名称"
                value={adding}
                onChange={(e) => setAdding(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") commitAdd();
                  if (e.key === "Escape") setAdding(null);
                }}
              />
              <span className="gm-count" />
              <button className="mini" onClick={commitAdd}>确定</button>
              <button className="mini" onClick={() => setAdding(null)}>取消</button>
            </div>
          )}
          {config.groups.map((g) => (
            <div className="group-manager-row" key={g.id}>
              {renaming?.id === g.id ? (
                <input
                  className="gm-input"
                  autoFocus
                  value={renaming.name}
                  onChange={(e) => setRenaming((r) => (r ? { ...r, name: e.target.value } : r))}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") commitRename();
                    if (e.key === "Escape") setRenaming(null);
                  }}
                />
              ) : (
                <span className="gm-name">{g.name}</span>
              )}
              <span className="gm-count">{countFor(g.id)} 个</span>
              {renaming?.id === g.id ? (
                <>
                  <button className="mini" onClick={commitRename}>确定</button>
                  <button className="mini" onClick={() => setRenaming(null)}>取消</button>
                </>
              ) : (
                <>
                  <button className="mini" disabled={g.id === DEFAULT_GROUP} onClick={() => setRenaming({ id: g.id, name: g.name })}>重命名</button>
                  <button className="mini danger" disabled={g.id === DEFAULT_GROUP} onClick={() => remove(g.id, g.name)}>删除</button>
                </>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function SettingsModal({ cardSize, setCardSize, fontFamily, setFontFamily, fontScale, setFontScale }: {
  cardSize: CardSize; setCardSize: (size: CardSize) => void;
  fontFamily: FontFamily; setFontFamily: (font: FontFamily) => void;
  fontScale: FontScale; setFontScale: (scale: FontScale) => void;
}) {
  const open = useApp((s) => s.settingsOpen);
  const setOpen = useApp((s) => s.setSettingsOpen);
  const theme = useApp((s) => s.theme);
  const setTheme = useApp((s) => s.setTheme);
  const updown = useApp((s) => s.updown);
  const setUpdown = useApp((s) => s.setUpdown);
  if (!open) return null;
  return (
    <div className="modal" onClick={() => setOpen(false)}>
      <div className="modal-panel small" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head"><h3>设置</h3><button className="icon-btn" onClick={() => setOpen(false)}><X size={14} /></button></div>
        <div className="settings-body">
          <div className="setting-row"><span>主题</span><select className="theme-select" value={theme} onChange={(e) => setTheme(e.target.value as ThemeId)}>
            {THEMES.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select></div>
          <div className="setting-row"><span>涨跌颜色</span><div className="seg">
            {([["red-up", "红涨绿跌"], ["green-up", "绿涨红跌"]] as [Updown, string][]).map(([value, label]) => (
              <button key={value} className={updown === value ? "on" : ""} onClick={() => setUpdown(value)}>{label}</button>
            ))}
          </div></div>
          <div className="setting-row"><span>界面字体</span><div className="seg">
            {([["pro", "专业"], ["wenkai", "文楷"], ["system", "系统"], ["sans", "黑体"]] as [FontFamily, string][]).map(([v, label]) => (
              <button key={v} className={fontFamily === v ? "on" : ""} onClick={() => setFontFamily(v)}>{label}</button>
            ))}
          </div></div>
          <div className="setting-row"><span>字号</span><div className="seg">
            {([[0.9, "小"], [1, "标准"], [1.12, "大"], [1.25, "特大"]] as [FontScale, string][]).map(([v, label]) => (
              <button key={v} className={fontScale === v ? "on" : ""} onClick={() => setFontScale(v)}>{label}</button>
            ))}
          </div></div>
          <div className="setting-row"><span>自选卡片</span><div className="seg">
            {([["auto", "自动"], ["small", "小"], ["medium", "中"], ["large", "大"]] as [CardSize, string][]).map(([v, label]) => (
              <button key={v} className={cardSize === v ? "on" : ""} onClick={() => setCardSize(v)}>{label}</button>
            ))}
          </div></div>
          <div className="setting-row"><span>默认 K 线</span><b className="mono">3m · 无 MA</b></div>
          <div className="setting-note">默认 TradingView 主题；Hyperliquid 与 Light 均保留。涨跌颜色与连接/警告状态颜色相互独立。备注统一使用已打包的 LXGW WenKai。</div>
        </div>
      </div>
    </div>
  );
}

let alertAudio: AudioContext | null = null;
function playAlertSound() {
  try {
    const Ctor = window.AudioContext || (window as any).webkitAudioContext;
    if (!Ctor) return;
    alertAudio = alertAudio || new Ctor();
    if (alertAudio.state === "suspended") alertAudio.resume().catch(() => undefined);
    const t = alertAudio.currentTime;
    const osc = alertAudio.createOscillator();
    const gain = alertAudio.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(880, t);
    osc.frequency.exponentialRampToValueAtTime(660, t + 0.18);
    gain.gain.setValueAtTime(0.0001, t);
    gain.gain.exponentialRampToValueAtTime(0.18, t + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.28);
    osc.connect(gain);
    gain.connect(alertAudio.destination);
    osc.start(t);
    osc.stop(t + 0.3);
  } catch {
    /* audio unavailable */
  }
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
  useRenderCount("App");
  const init = useApp((s) => s.init);
  const meta = useApp((s) => s.meta);
  const quoteClock = useApp((s) => s.quoteClock);
  const theme = useApp((s) => s.theme);
  const updown = useApp((s) => s.updown);
  const tab = useApp((s) => s.tab);
  const setTab = useApp((s) => s.setTab);
  const selectKey = useApp((s) => s.selectKey);
  const manual = useApp((s) => s.manual);
  const alerts = useApp((s) => s.alerts);
  const setAlertOpen = useApp((s) => s.setAlertOpen);
  const setAlertDraft = useApp((s) => s.setAlertDraft);
  const alertEvent = useApp((s) => s.alertEvent);
  const setSettingsOpen = useApp((s) => s.setSettingsOpen);
  const watchKeys = useApp((s) => s.watchKeys);
  const tradfiKeys = useMemo(
    () => (meta ? TRADFI_KEYS.filter((k) => meta.items[k]) : TRADFI_KEYS),
    [meta],
  );
  const allSystemKeys = useMemo(() => {
    if (!meta) return [];
    const watched = new Set(watchKeys);
    const score = (key: string) => (watched.has(key) ? 4 : 0)
      + (key.endsWith(".PERP") ? 2 : key.endsWith(".WATCH") ? 1 : 0);
    const bySymbol = new Map<string, string>();
    for (const key of Object.keys(meta.items)) {
      const item = meta.items[key];
      if (!item || item.hidden || item.source === "futu") continue;
      const current = bySymbol.get(item.symbol);
      if (!current || score(key) > score(current)) bySymbol.set(item.symbol, key);
    }
    return [...bySymbol.values()];
  }, [meta, watchKeys]);
  const watchSet = useMemo(() => new Set(watchKeys), [watchKeys]);
  const [initialUi] = useState(readUiPrefs);
  const [initialWorkspace] = useState(readWorkspace);
  const [mode, setMode] = useState<WorkspaceMode>(initialWorkspace.mode);
  const [sidebarWidth, setSidebarWidth] = useState(initialWorkspace.sidebarWidth);
  const [newsHeight, setNewsHeight] = useState(initialWorkspace.newsHeight);
  const [query, setQuery] = useState("");
  const [chartKeys, setChartKeys] = useState<string[]>(initialUi.chartKeys);
  const [chartInterval, setChartInterval] = useState(initialUi.chartInterval);
  const [activeChart, setActiveChart] = useState(initialUi.activeChart);
  const [syncPeriods, setSyncPeriods] = useState(initialUi.syncPeriods);
  const [slotPeriods, setSlotPeriods] = useState(initialUi.slotPeriods);
  const [singleChart, setSingleChart] = useState(false);
  const [focusMode, setFocusMode] = useState(false);
  const [cardSize, setCardSize] = useState<CardSize>(initialUi.cardSize);
  const [fontFamily, setFontFamily] = useState<FontFamily>(initialUi.fontFamily);
  const [fontScale, setFontScale] = useState<FontScale>(initialUi.fontScale);
  const [groups, setGroups] = useState<GroupConfig>(() => {
    const cfg = readGroups();
    try {
      if (!localStorage.getItem("tboard_sub_default_collapsed_v1")) {
        localStorage.setItem("tboard_sub_default_collapsed_v1", "1");
        const collapsed = new Set(cfg.collapsed);
        for (const primary of PRIMARY_ORDER) {
          for (const sub of primary.subs) collapsed.add(`all:sub:${primary.name}:${sub}`);
        }
        return { ...cfg, collapsed: [...collapsed] };
      }
    } catch { /* ignore */ }
    return cfg;
  });
  const [allView, setAllView] = useState<"industry" | "concept" | "market" | "custom">(() => {
    try {
      const saved = localStorage.getItem("tboard_all_view_v1");
      if (saved === "concept" || saved === "market" || saved === "custom") return saved;
    } catch { /* ignore */ }
    return "industry";
  });
  useEffect(() => {
    try { localStorage.setItem("tboard_all_view_v1", allView); } catch { /* ignore */ }
  }, [allView]);
  // 「收藏」= 手动收藏（未归入自定义分组）；「全部」= 全市场 + 我的分组 + 自动板块。
  const favKeys = useMemo(
    () => watchKeys.filter((k) => (groups.assignments[k] || DEFAULT_GROUP) === DEFAULT_GROUP && meta?.items[k]?.source !== "futu"),
    [watchKeys, groups.assignments, meta],
  );
  const favSet = useMemo(() => new Set(favKeys), [favKeys]);
  const [coinInfo, setCoinInfo] = useState<Record<string, { name?: string; mcap?: number; rank?: number; vol24?: number }>>({});
  const [notes, setNotes] = useState<Record<string, string>>(() => {
    try {
      return JSON.parse(localStorage.getItem("tboard_notes_v1") || "{}");
    } catch {
      return {};
    }
  });
  const [groupOpen, setGroupOpen] = useState(false);
  const [tradfiCollapsed, setTradfiCollapsed] = useState<Set<string>>(() => {
    try {
      const raw = JSON.parse(localStorage.getItem("tboard_tradfi_collapsed_v1") || "[]");
      return new Set(Array.isArray(raw) ? raw.filter((x) => typeof x === "string") : []);
    } catch {
      return new Set();
    }
  });
  const [deleting, setDeleting] = useState(false);
  const [deleteResult, setDeleteResult] = useState("");
  const [bulkMode, setBulkMode] = useState(false);
  const [selectedCards, setSelectedCards] = useState<Set<string>>(new Set());
  const [bulkGroup, setBulkGroup] = useState(DEFAULT_GROUP);
  const [toasts, setToasts] = useState<{ alert: Alert; value: number }[]>([]);
  const activeChartRef = useRef(activeChart);
  const watchScrollRef = useRef<HTMLDivElement | null>(null);
  const filterRef = useRef<HTMLInputElement | null>(null);
  useEffect(() => { activeChartRef.current = activeChart; }, [activeChart]);

  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  useEffect(() => { document.documentElement.dataset.updown = updown; }, [updown]);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      writeWorkspace({ version: 1, mode, sidebarWidth, newsHeight });
    }, 180);
    return () => window.clearTimeout(timer);
  }, [mode, sidebarWidth, newsHeight]);
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return;
      if (event.key === "/") {
        event.preventDefault();
        filterRef.current?.focus();
      } else if (["1", "2", "3", "4"].includes(event.key)) {
        setActiveChart(Number(event.key) - 1);
      } else if (event.key.toLowerCase() === "f") {
        setFocusMode((value) => !value);
      } else if (event.key === "Escape") {
        setQuery("");
        setFocusMode(false);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, []);
  const resize = (kind: "sidebar" | "news") => (event: React.PointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const startX = event.clientX;
    const startY = event.clientY;
    const startSidebar = sidebarWidth;
    const startNews = newsHeight;
    const move = (e: PointerEvent) => {
      if (kind === "sidebar") {
        setSidebarWidth(Math.max(320, Math.min(600, startSidebar - (e.clientX - startX))));
      } else {
        setNewsHeight(Math.max(140, Math.min(620, startNews - (e.clientY - startY))));
      }
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up, { once: true });
  };
  useEffect(() => init(), [init]);
  useEffect(() => {
    try {
      localStorage.setItem("tboard_notes_v1", JSON.stringify(notes));
    } catch {
      /* ignore */
    }
  }, [notes]);
  useEffect(() => {
    try {
      localStorage.setItem("tboard_tradfi_collapsed_v1", JSON.stringify([...tradfiCollapsed]));
    } catch {
      /* ignore */
    }
  }, [tradfiCollapsed]);
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const r = await fetch("/api/coin-info");
        if (!r.ok) return;
        const d = await r.json();
        if (alive && d && d.items) setCoinInfo(d.items);
      } catch {
        /* ignore */
      }
    };
    load();
    const timer = window.setInterval(load, 5 * 60_000);
    return () => { alive = false; window.clearInterval(timer); };
  }, []);
  useEffect(() => {
    writeUiPrefs({ chartKeys, chartInterval, syncPeriods, slotPeriods, activeChart, tab, cardSize, fontFamily, fontScale });
  }, [chartKeys, chartInterval, syncPeriods, slotPeriods, activeChart, tab, cardSize, fontFamily, fontScale]);
  useEffect(() => {
    document.documentElement.dataset.font = fontFamily;
    document.documentElement.style.setProperty("--font-scale", String(fontScale));
    window.dispatchEvent(new Event("tboard-font"));
  }, [fontFamily, fontScale]);
  useEffect(() => { writeGroups(groups); }, [groups]);
  useEffect(() => {
    if (!bulkMode) setSelectedCards(new Set());
  }, [bulkMode]);
  useEffect(() => {
    setSelectedCards(new Set());
    useApp.getState().setSortFrozen(false);
  }, [tab]);

  useEffect(() => {
    if (!meta) return;
    setChartKeys((prev) => {
      let changed = false;
      const next = prev.map((k, i) => {
        if (k && meta.items[k] && meta.items[k].source !== "futu") return k;
        changed = true;
        const fallback = DEFAULT_CHART_KEYS[i];
        return fallback && meta.items[fallback] ? fallback : (allSystemKeys[i] || k || "");
      });
      return changed ? next : prev;
    });
    if (activeChart >= 4) setActiveChart(0);
  }, [meta, allSystemKeys, activeChart]);

  useEffect(() => {
    const key = chartKeys[activeChart];
    const item = key && meta ? meta.items[key] : undefined;
    if (item) selectKey(item.key);
  }, [chartKeys, activeChart, meta, selectKey]);

  useEffect(() => {
    if (!alertEvent) return;
    const { alert, event } = alertEvent;
    const value = Number(event.value);
    setToasts((list) => [{ alert, value }, ...list.filter((t) => t.alert.id !== alert.id)].slice(0, 4));
    playAlertSound();
    try {
      if ("Notification" in window && Notification.permission === "granted") {
        new Notification(`FinPulse 提醒 · ${alert.symbol}`, {
          body: alert.kind === "price"
            ? `${alert.dir === "above" ? "≥" : "≤"} ${fmtPrice(alert.threshold)}，现价 ${fmtPrice(value)}`
            : `${alert.windowMin} 分钟${alert.dir === "above" ? "涨幅 ≥" : "跌幅 ≤"} ${alert.threshold}%，当前 ${fmtPct(value)}`,
        });
      }
    } catch { /* ignore */ }
  }, [alertEvent]);

  const chartItems = chartKeys.map((k) => (k && meta ? meta.items[k] : undefined));
  const sourceKeys = tab === "watch" ? sortedWatchKeys(useApp.getState()).filter((k) => favKeys.includes(k))
    : tab === "all" ? allSystemKeys
    : tradfiKeys;
  const filtered = useMemo(() => {
    let keys = sourceKeys;
    if (query.trim()) {
      const q = query.trim().toLowerCase();
      keys = keys.filter((k) => {
        const it = meta?.items[k];
        return it && (it.symbol.toLowerCase().includes(q) || it.label.toLowerCase().includes(q));
      });
    }
    if (tab === "watch" && !manual) {
      const tickMap = useApp.getState().ticks;
      const rank = new Map(WATCH_GROUP_ORDER.map((g, i) => [g, i]));
      keys = [...keys].sort((a, b) => {
        const ia = meta?.items[a], ib = meta?.items[b];
        if (!ia || !ib) return 0;
        const ga = rank.get(groupFor(ia)) ?? 99, gb = rank.get(groupFor(ib)) ?? 99;
        if (ga !== gb) return ga - gb;
        return Number(tickMap[b]?.extra?.turnover ?? -1) - Number(tickMap[a]?.extra?.turnover ?? -1);
      });
    }
    return keys;
  }, [sourceKeys, query, tab, manual, meta, quoteClock]);

  const fillWatch = tab === "watch" && !query.trim() && !groups.groupView;
  const cardMax = fillWatch ? Number.POSITIVE_INFINITY : CARD_MAX[cardSize];
  const pinned = useMemo(() => new Set(groups.pinned), [groups.pinned]);
  const collapsed = useMemo(() => new Set(groups.collapsed), [groups.collapsed]);
  const sections = useMemo<WatchSection[]>(() => {
    if (tab === "watch") {
      return [{ id: "fav", name: "收藏", keys: filtered, collapsed: false }];
    }
    if (tab !== "all" || !meta) return [];
    const tickMap = useApp.getState().ticks;
    const sortByTurnover = (keys: string[]) => [...keys].sort(
      (a, b) => Number(tickMap[b]?.extra?.turnover ?? -1) - Number(tickMap[a]?.extra?.turnover ?? -1),
    );
    const itemFor = (key: string) => meta.items[key];
    const validGroups = groups.groups.filter((g) => g.id !== DEFAULT_GROUP);
    if (allView === "custom") {
      return validGroups.map((g) => {
        const id = `all:g:${g.id}`;
        return {
          id,
          name: g.name,
          keys: sortByTurnover(filtered.filter((k) => groups.assignments[k] === g.id)),
          collapsed: collapsed.has(id),
        };
      }).filter((s) => s.keys.length > 0);
    }
    if (allView === "concept") {
      return CONCEPT_ORDER.map((tag) => {
        const id = `all:concept:${tag}`;
        const keys = filtered.filter((k) => {
          const item = itemFor(k);
          return item ? tagsOf(item.symbol).includes(tag) : false;
        });
        return { id, name: tag, keys: sortByTurnover(keys), collapsed: collapsed.has(id) };
      }).filter((s) => s.keys.length > 0);
    }
    if (allView === "market") {
      const ipoKeys = filtered.filter((k) => {
        const item = itemFor(k);
        return item ? listingStatusOf(item.symbol) === "pre_ipo" : false;
      });
      const ipoId = "all:market:pre_ipo";
      const ipoSection = ipoKeys.length
        ? [{ id: ipoId, name: "IPO前合约", keys: sortByTurnover(ipoKeys), collapsed: collapsed.has(ipoId) }]
        : [];
      const ipoSet = new Set(ipoKeys);
      const marketSections = MARKET_ORDER.map((market) => {
        const id = `all:market:${market}`;
        const keys = filtered.filter((k) => {
          if (ipoSet.has(k)) return false;
          const item = itemFor(k);
          return item ? marketOf(item.symbol) === market : false;
        });
        return { id, name: marketLabel(market), keys: sortByTurnover(keys), collapsed: collapsed.has(id) };
      }).filter((s) => s.keys.length > 0);
      return [...ipoSection, ...marketSections];
    }
    // 产业分类：一级分组 + 默认折叠的二级赛道。
    return PRIMARY_ORDER.map((primary) => {
      const id = `all:primary:${primary.name}`;
      const keys = filtered.filter((k) => {
        const item = itemFor(k);
        return item ? primaryOf(item.symbol) === primary.name : false;
      });
      const subsections = primary.subs.map((sub) => {
        const subId = `all:sub:${primary.name}:${sub}`;
        return {
          id: subId,
          name: sub,
          keys: sortByTurnover(keys.filter((k) => {
            const item = itemFor(k);
            return item ? subOf(item.symbol) === sub : false;
          })),
          collapsed: collapsed.has(subId),
        };
      }).filter((sub) => sub.keys.length > 0);
      return {
        id,
        name: primary.name,
        keys: sortByTurnover(keys),
        collapsed: collapsed.has(id),
        subsections,
      };
    }).filter((s) => s.keys.length > 0);
  }, [tab, filtered, meta, quoteClock, collapsed, groups, allView]);
  const flatKeys = useMemo(() => {
    if (tab !== "watch") return filtered;
    return [...filtered].sort((a, b) => Number(pinned.has(b)) - Number(pinned.has(a)));
  }, [filtered, pinned, tab]);
  const tradfiSections = useMemo<WatchSection[]>(() => {
    if (tab !== "tradfi") return [];
    const allowed = new Set(filtered);
    return TRADFI_GROUPS.map((g) => {
      const id = `tradfi:${g.id}`;
      return {
        id,
        name: g.title,
        keys: g.items.map((it) => `${it.symbol}.PERP`).filter((k) => allowed.has(k)),
        collapsed: tradfiCollapsed.has(id),
      };
    });
  }, [tab, filtered, tradfiCollapsed]);

  // K 线头部统计行里的「市值」：来自币安资产接口（后端缓存）。
  const marketCapFor = useCallback((key: string | null | undefined): number | undefined => {
    if (!key) return undefined;
    const it = meta?.items[key];
    if (!it) return undefined;
    const base = it.symbol.replace(/USDT$/i, "").replace(/^US\./i, "").toUpperCase();
    return coinInfo[base]?.mcap;
  }, [meta, coinInfo]);

  // 自定义简介（双击列表里的简介编辑，存 localStorage）
  const editNote = useCallback((key: string, text: string) => {
    setNotes((prev) => {
      const next = { ...prev };
      const v = text.trim().slice(0, 60);
      if (v) next[key] = v;
      else delete next[key];
      return next;
    });
  }, []);

  // 星标 = 是否在「收藏」中。取消收藏后标的仍在自选，并回到其天然分组，显示在「全部」页。
  const toggleFav = useCallback(async (key: string) => {
    const state = useApp.getState();
    if (!state.watchKeys.includes(key)) {
      // 从「全部」加入收藏：先加入自选，再放入默认「收藏」组。
      setGroups((prev) => {
        const assignments = { ...prev.assignments };
        delete assignments[key];
        return { ...prev, assignments };
      });
      useApp.setState((prev) => ({
        watchKeys: prev.watchKeys.includes(key) ? prev.watchKeys : [...prev.watchKeys, key],
        order: prev.order.includes(key) ? prev.order : [...prev.order, key],
      }));
      try {
        await addWatchRef(key);
        await state.reloadWatchlist();
      } catch {
        useApp.setState((prev) => ({
          watchKeys: prev.watchKeys.filter((k) => k !== key),
          order: prev.order.filter((k) => k !== key),
        }));
      }
      return;
    }
    setGroups((prev) => {
      const assignments = { ...prev.assignments };
      const cur = assignments[key] || DEFAULT_GROUP;
      if (cur !== DEFAULT_GROUP) {
        // 分组内点星：回到「收藏」。
        delete assignments[key];
      } else {
        // 收藏内取消星：移到天然分组，仍保留在自选和行情订阅里。
        const item = meta?.items[key];
        const nat = item ? naturalGroupId(key, item.symbol, item.market) : null;
        if (nat) assignments[key] = nat;
      }
      return { ...prev, assignments };
    });
  }, [meta]);

  const toggleSelect = useCallback((key: string) => {
    setSelectedCards((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }, []);
  const moveSelected = async () => {
    if (!selectedCards.size) return;
    const state = useApp.getState();
    const missing = [...selectedCards].filter((key) => !state.watchKeys.includes(key));
    const added = new Set<string>();
    for (const key of missing) {
      try {
        await addWatchRef(key);
        added.add(key);
      } catch {
        // 未成功加入自选的标的不移动，避免分组里出现无行情订阅的项。
      }
    }
    if (added.size) await state.reloadWatchlist();
    const assignments = { ...groups.assignments };
    for (const key of selectedCards) {
      if (missing.includes(key) && !added.has(key)) continue;
      if (bulkGroup === DEFAULT_GROUP) delete assignments[key];
      else assignments[key] = bulkGroup;
    }
    setGroups({ ...groups, assignments });
    setSelectedCards(new Set());
  };
  const pinSelected = (on: boolean) => {
    if (!selectedCards.size) return;
    const pins = new Set(groups.pinned);
    for (const key of selectedCards) {
      if (on) pins.add(key);
      else pins.delete(key);
    }
    setGroups({ ...groups, pinned: [...pins] });
  };
  const deleteSelected = async () => {
    if (!selectedCards.size) return;
    if (!window.confirm(`删除选中的 ${selectedCards.size} 个自选？`)) return;
    if (deleting) return;
    setDeleting(true);
    setDeleteResult("");
    const failed = new Set<string>();
    try {
      for (const key of selectedCards) {
        try { await removeWatchlist(key); } catch { failed.add(key); }
      }
      await useApp.getState().reloadWatchlist();
      setSelectedCards(failed);
      setBulkMode(failed.size > 0);
      setDeleteResult(`已删除 ${selectedCards.size - failed.size} 个自选${failed.size ? `，${failed.size} 个失败，已保留选中，可再次删除` : ""}`);
    } finally {
      setDeleting(false);
    }
  };
  const toggleCollapse = (id: string) => {
    const next = new Set(groups.collapsed);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setGroups({ ...groups, collapsed: [...next] });
  };
  const toggleTradfiCollapse = useCallback((id: string) => {
    setTradfiCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  const remove = useCallback(async (key: string) => {
    if (!window.confirm("从自选移除 " + key + "？")) return;
    await removeWatchlist(key);
    await useApp.getState().reloadWatchlist();
    if (useApp.getState().selectedKey === key) selectKey(null);
  }, [selectKey]);

  const quickAlert = (key: string, price: number) => {
    const current = useApp.getState().ticks[key]?.price;
    const dir = current == null || price >= Number(current) ? "above" : "below";
    const abs = Math.abs(price);
    const digits = abs >= 100 ? 2 : abs >= 1 ? 3 : abs >= 0.01 ? 5 : 8;
    selectKey(key);
    setAlertDraft({ key, threshold: Number(price.toFixed(digits)), dir });
    setAlertOpen(true);
  };

  const reorder = useCallback(async (from: string, to: string) => {
    const state = useApp.getState();
    const sourceKeys = state.tab === "watch" ? sortedWatchKeys(state) : state.watchKeys;
    const base = [...(state.manual ? state.order : sourceKeys)];
    const fi = base.indexOf(from), ti = base.indexOf(to);
    if (fi < 0 || ti < 0) return;
    const next = [...base];
    const [moved] = next.splice(fi, 1);
    next.splice(ti, 0, moved);
    state.setManualOrder(next);
    try { await saveWatchOrder(next); } catch { /* keep local */ }
  }, []);

  const openCard = useCallback((key: string) => {
    selectKey(key);
    setChartKeys((prev) => prev.map((k, i) => (i === activeChartRef.current ? key : k)));
  }, [selectKey]);

  const currentPeriod = syncPeriods ? chartInterval : slotPeriods[activeChart];
  const changeInterval = (value: string) => {
    if (syncPeriods) setChartInterval(value);
    else setSlotPeriods(prev => prev.map((v, i) => i === activeChart ? value : v));
  };

  return (
    <div className={`app ${focusMode ? "focus-mode" : ""}`}>
      <Header />
      <div className="page">
        <div className="toolbar">
          <div className="chart-controls">
            <div className="workspace-mode seg">
              <button className={mode === "monitor" ? "on" : ""} onClick={() => setMode("monitor")}>监控</button>
              <button className={mode === "analysis" ? "on" : ""} onClick={() => setMode("analysis")}>分析</button>
            </div>
            <select aria-label="图表布局" value={singleChart ? "one" : "four"} onChange={e => setSingleChart(e.target.value === "one")}>
              <option value="four">四图</option><option value="one">单图</option>
            </select>
            <button aria-pressed={syncPeriods} onClick={() => {
              if (syncPeriods) setSlotPeriods(Array(4).fill(chartInterval));
              else setChartInterval(currentPeriod);
              setSyncPeriods(!syncPeriods);
            }}>{syncPeriods ? "周期联动" : "独立周期"}</button>
            <select aria-label={syncPeriods ? "四图周期" : "当前图周期"} value={currentPeriod} onChange={e => changeInterval(e.target.value)}>
              {INTERVALS.map(iv => <option key={iv} value={iv}>{INTERVAL_LABEL[iv] || iv}</option>)}
            </select>
            <button aria-pressed={focusMode} onClick={() => setFocusMode(!focusMode)}>{focusMode ? "退出专注" : "专注"}</button>
          </div>
          <SpotTicker />
          <div className="toolbar-right">
            <input ref={filterRef} type="search" aria-label="过滤当前列表" className={query ? "filter-input has-query" : "filter-input"} placeholder="过滤当前列表" value={query} onChange={(e) => setQuery(e.target.value)} />
            <SearchBox onPick={() => setQuery("")} />
            <button className="icon-btn" title="设置" onClick={() => setSettingsOpen(true)}><Settings size={14} /></button>
          </div>
        </div>

        <div className="terminal-layout">
          <div className={`chart-grid ${singleChart ? "single-chart" : ""} ${mode === "analysis" ? "analysis" : ""}`}>
            {chartKeys.map((key, idx) => {
              const item = chartItems[idx];
              return (
                <div
                  key={idx}
                  className={`chart-slot ${activeChart === idx ? "active" : ""}`}
                  onClick={() => {
                    setActiveChart(idx);
                    if (key) selectKey(key);
                  }}
                >
                  {item ? (
                    <ChartPanel
                      onZoom={() => { setActiveChart(idx); setSingleChart(v => !v); }}
                      item={item}
                      alerts={alerts}
                      interval={syncPeriods ? chartInterval : slotPeriods[idx]}
                      mcap={marketCapFor(item.key)}
                      note={notes[item.key]}
                      onEditNote={editNote}
                      onQuickAlert={(p) => quickAlert(item.key, p)}
                      onAlert={(k) => { selectKey(k); setAlertDraft(null); setAlertOpen(true); }}
                    />
                  ) : <div className="slot-empty">选择标的</div>}
                </div>
              );
            })}
          </div>
          <div className="side-resizer" onPointerDown={resize("sidebar")} title="拖动调整侧栏宽度" />

          <aside className="watch-side" style={{ "--watch-width": `${sidebarWidth}px`, "--news-height": `${newsHeight}px` } as React.CSSProperties}>
            <div className="watch-head">
              <div className="watch-tabs">
                {PRIMARY_TABS.map(([id, label]) => (
                  <button key={id} className={tab === id ? "on" : ""} onClick={() => setTab(id)}>{label}</button>
                ))}
              </div>
              <div className="slot-switch">
                <b>{filtered.length}</b>
                <span>加载到</span>
                {[0, 1, 2, 3].map((idx) => (
                  <button key={idx} className={activeChart === idx ? "on" : ""} onClick={() => setActiveChart(idx)}>{idx + 1}</button>
                ))}
              </div>
            </div>
            {tab === "watch" && (
              <div className="watch-tools">
                <button className={groups.groupView ? "on" : ""} onClick={() => setGroups({ ...groups, groupView: !groups.groupView })} title={groups.groupView ? "切换为平铺卡片" : "切换为列表"}><Layers size={11} /> {groups.groupView ? "列表" : "卡片"}</button>
                <button className={bulkMode ? "on" : ""} onClick={() => setBulkMode((v) => !v)}>批量</button>
                <span className="dim">{favKeys.length} 个收藏 · 星标取消收藏</span>
              </div>
            )}
            {tab === "all" && (
              <div className="watch-tools">
                <button className={allView === "industry" ? "on" : ""} onClick={() => setAllView("industry")} title="按 11 个一级产业和二级赛道分组">产业</button>
                <button className={allView === "concept" ? "on" : ""} onClick={() => setAllView("concept")} title="按跨板块概念标签分组">概念</button>
                <button className={allView === "market" ? "on" : ""} onClick={() => setAllView("market")} title="按底层资产市场分组">市场</button>
                <button className={allView === "custom" ? "on" : ""} onClick={() => setAllView("custom")} title="查看手动创建的分组">我的分组</button>
                <button onClick={() => setGroups({ ...groups, collapsed: [...new Set([...groups.collapsed, ...sections.map((s) => s.id)])] })}>折叠</button>
                <button onClick={() => setGroups({ ...groups, collapsed: groups.collapsed.filter((id) => !id.startsWith("all:")) })}>展开</button>
                <button onClick={() => setGroupOpen(true)} title="新建、重命名或删除标的分组">管理分组</button>
                <button className={bulkMode ? "on" : ""} onClick={() => setBulkMode((v) => !v)}>批量</button>
                <span className="dim">{allSystemKeys.length} 个标的</span>
              </div>
            )}
            {tab === "tradfi" && (
              <div className="watch-tools">
                <button onClick={() => setTradfiCollapsed(new Set(TRADFI_GROUPS.map((g) => `tradfi:${g.id}`)))}>全部折叠</button>
                <button onClick={() => setTradfiCollapsed(new Set())}>全部展开</button>
                <span className="dim">{TRADFI_GROUPS.length} 个板块 · 双击简介可编辑</span>
              </div>
            )}
            {(tab === "watch" || tab === "all") && bulkMode && (
              <div className="bulk-bar">
                <b>{selectedCards.size} 已选</b>
                <select value={bulkGroup} onChange={(e) => setBulkGroup(e.target.value)}>
                  <option value={DEFAULT_GROUP}>收藏（不分组）</option>
                  {groups.groups.filter((g) => g.id !== DEFAULT_GROUP).map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
                </select>
                <button className="mini" disabled={!selectedCards.size} onClick={() => { void moveSelected(); }}>移动到分组</button>
                {tab === "watch" && (
                  <>
                    <button className="mini" disabled={!selectedCards.size} onClick={() => pinSelected(true)}>置顶</button>
                    <button className="mini" disabled={!selectedCards.size} onClick={() => pinSelected(false)}>取消置顶</button>
                    <button className="mini danger" disabled={deleting || !selectedCards.size} onClick={deleteSelected}>{deleting ? "删除中…" : "删除"}</button>
                  </>
                )}
                <button className="mini" disabled={!selectedCards.size} onClick={() => setSelectedCards(new Set())}>清空</button>
              </div>
            )}
            {tab === "watch" && deleteResult && <div className="bulk-result" role="status">{deleteResult}<button className="mini" onClick={() => setDeleteResult("")}>关闭</button></div>}
            <div className="watch-scroll" ref={watchScrollRef}>
              {tab === "watch" ? (
                  groups.groupView ? (
                    <GroupedList
                      sections={sections}
                      pinned={pinned}
                      scrollRef={watchScrollRef}
                      selected={selectedCards}
                      selectMode={bulkMode}
                      watchSet={watchSet}
                      favSet={favSet}
                      notes={notes}
                      hideSectionHeaders
                      onToggleFav={toggleFav}
                      onEditNote={editNote}
                      onToggleSelect={toggleSelect}
                      onToggleCollapse={toggleCollapse}
                      onOpen={openCard}
                      onRemove={remove}
                      onReorder={reorder}
                    />
                  ) : (
                    <GroupedGrid
                      sections={[{ id: "all", name: "全部", keys: flatKeys, collapsed: false }]}
                      showHeaders={false}
                      maxSize={cardMax}
                      pinned={pinned}
                      selected={selectedCards}
                      selectMode={bulkMode}
                      onToggleSelect={toggleSelect}
                      onToggleCollapse={toggleCollapse}
                      onOpen={openCard}
                      onRemove={remove}
                      onReorder={reorder}
                    />
                  )
                ) : tab === "all" ? (
                  <GroupedList
                    sections={sections}
                    pinned={pinned}
                    scrollRef={watchScrollRef}
                    selected={selectedCards}
                    selectMode={bulkMode}
                    watchSet={watchSet}
                    favSet={favSet}
                    notes={notes}
                    onToggleFav={toggleFav}
                    onEditNote={editNote}
                    onToggleSelect={toggleSelect}
                    onToggleCollapse={toggleCollapse}
                    onOpen={openCard}
                    onRemove={remove}
                    onReorder={reorder}
                    dragEnabled={false}
                  />
                ) : (
                  <TradFiList
                    sections={tradfiSections}
                    scrollRef={watchScrollRef}
                    notes={notes}
                    watchSet={watchSet}
                    favSet={favSet}
                    onToggleFav={toggleFav}
                    onToggleCollapse={toggleTradfiCollapse}
                    onOpen={openCard}
                    onEditNote={editNote}
                  />
                )}
            </div>
            <div className="news-resizer" onPointerDown={resize("news")} title="拖动调整资讯高度" />
            <LiveNews />
          </aside>
        </div>
      </div>

      <AlertModal />
      <AlertManager />
      <GroupManager open={groupOpen} onClose={() => setGroupOpen(false)} config={groups} keys={watchKeys} setConfig={setGroups} />
      <SettingsModal cardSize={cardSize} setCardSize={setCardSize} fontFamily={fontFamily} setFontFamily={setFontFamily} fontScale={fontScale} setFontScale={setFontScale} />
      <div className="toasts">{toasts.map((t, i) => <Toast key={t.alert.id + i} alert={t.alert} value={t.value} onClose={() => setToasts((list) => list.filter((_, j) => j !== i))} />)}</div>
    </div>
  );
}
