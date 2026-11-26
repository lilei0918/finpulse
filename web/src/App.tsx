import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Bell, ChevronDown, ChevronRight, GripVertical, Layers, Moon, Pin, Search, Settings, Sun, X } from "lucide-react";
import { addWatchlist, removeWatchlist, saveWatchOrder, searchSymbols } from "./api";
import { AlertManager, AlertModal } from "./AlertModal";
import { ChartPanel } from "./Chart";
import { DEFAULT_GROUP, newGroupId, readGroups, writeGroups, type GroupConfig } from "./groups";
import { LiveNews } from "./LiveNews";
import { readUiPrefs, writeUiPrefs, type CardSize, type ChartSlot, type FontFamily, type FontScale } from "./prefs";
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

function CardImpl({ item, tick, size, connected, sourceConnected, pinned = false, selected = false, selectMode = false, onToggleSelect, onOpen, onRemove, onDragStart, onDrop, onDragEnd, removable = true, dragEnabled = true }: {
  item: MetaItem; tick?: Tick; size: number; connected: boolean; sourceConnected: boolean;
  pinned?: boolean; selected?: boolean; selectMode?: boolean; onToggleSelect?: (key: string) => void;
  onOpen: (key: string) => void; onRemove: (key: string) => void;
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
  const dataStatus = tick?.data_status;
  const offline = !connected
    || !tick
    || tick.price == null
    || dataStatus === "source_offline"
    || dataStatus === "no_data"
    || (!dataStatus && (!!tick.stale || !sourceConnected));
  const delayed = !offline && (dataStatus === "delayed" || !!tick?.stale);
  const closed = !offline && dataStatus === "closed";
  const statusText = !connected
    ? "界面离线"
    : dataStatus === "source_offline"
      ? "数据源断线"
      : dataStatus === "no_data"
        ? "无数据"
        : delayed
          ? tick?.stale_secs ? `延迟 ${Math.round(tick.stale_secs)}s` : "延迟"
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

const Card = memo(CardImpl, (a, b) => {
  const ta = a.tick;
  const tb = b.tick;
  return a.item.key === b.item.key
    && a.item.label === b.item.label
    && a.item.tag === b.item.tag
    && a.size === b.size
    && a.connected === b.connected
    && a.sourceConnected === b.sourceConnected
    && a.pinned === b.pinned
    && a.selected === b.selected
    && a.selectMode === b.selectMode
    && a.removable === b.removable
    && a.dragEnabled === b.dragEnabled
    && ta?.price === tb?.price
    && ta?.change_pct === tb?.change_pct
    && ta?.stale === tb?.stale
    && ta?.data_status === tb?.data_status
    && ta?.stale_secs === tb?.stale_secs
    && ta?.ts_recv === tb?.ts_recv
    && ta?.session === tb?.session
    && ta?.extra?.turnover === tb?.extra?.turnover
    && ta?.extra?.funding_rate === tb?.extra?.funding_rate;
});

function CardGrid({ keys, maxSize, onOpen, onRemove, onReorder, removable = true, dragEnabled = true }: {
  keys: string[]; maxSize: number; onOpen: (k: string) => void; onRemove: (k: string) => void; onReorder: (from: string, to: string) => void;
  removable?: boolean; dragEnabled?: boolean;
}) {
  const meta = useApp((s) => s.meta);
  const ticks = useApp((s) => s.ticks);
  const connected = useApp((s) => s.connected);
  const sources = useApp((s) => s.sources);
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
            tick={ticks[k]}
            size={size}
            connected={connected}
            sourceConnected={ticks[k]?.source ? sources[ticks[k].source]?.connected !== false : true}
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

interface WatchSection {
  id: string;
  name: string;
  keys: string[];
  collapsed: boolean;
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
  const ticks = useApp((s) => s.ticks);
  const connected = useApp((s) => s.connected);
  const sources = useApp((s) => s.sources);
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
    const tick = ticks[k];
    return (
      <Card
        key={k}
        item={item}
        tick={tick}
        size={size}
        connected={connected}
        sourceConnected={tick?.source ? sources[tick.source]?.connected !== false : true}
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

function GroupManager({ open, onClose, config, keys, setConfig }: {
  open: boolean; onClose: () => void; config: GroupConfig; keys: string[]; setConfig: (next: GroupConfig) => void;
}) {
  if (!open) return null;
  const countFor = (id: string) => keys.filter((key) => id === DEFAULT_GROUP
    ? !config.assignments[key] || config.assignments[key] === id
    : config.assignments[key] === id).length;
  const add = () => {
    const name = window.prompt("新分组名称");
    if (!name?.trim()) return;
    setConfig({ ...config, groups: [...config.groups, { id: newGroupId(), name: name.trim().slice(0, 20) }] });
  };
  const rename = (id: string, old: string) => {
    const name = window.prompt("重命名分组", old);
    if (!name?.trim()) return;
    setConfig({ ...config, groups: config.groups.map((g) => g.id === id ? { ...g, name: name.trim().slice(0, 20) } : g) });
  };
  const remove = (id: string, name: string) => {
    if (id === DEFAULT_GROUP) return;
    if (!window.confirm(`删除分组「${name}」？组内标的会回到默认分组。`)) return;
    const assignments = { ...config.assignments };
    for (const [key, gid] of Object.entries(assignments)) if (gid === id) delete assignments[key];
    setConfig({
      ...config,
      groups: config.groups.filter((g) => g.id !== id),
      assignments,
      collapsed: config.collapsed.filter((gid) => gid !== id),
    });
  };
  return (
    <div className="modal" onClick={onClose}>
      <div className="modal-panel group-manager" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head"><div><h3><Layers size={14} /> 自选分组</h3><span className="dim">{config.groups.length} 个分组</span></div><button className="icon-btn" onClick={onClose}><X size={14} /></button></div>
        <div className="group-manager-actions">
          <button className="mini" onClick={add}>＋ 新建分组</button>
          <button className={`mini ${config.groupView ? "on" : ""}`} onClick={() => setConfig({ ...config, groupView: !config.groupView })}>{config.groupView ? "分组视图：开" : "分组视图：关"}</button>
          <span className="dim">批量模式下可移动标的、置顶或删除</span>
        </div>
        <div className="group-manager-list">
          {config.groups.map((g) => (
            <div className="group-manager-row" key={g.id}>
              <span className="gm-name">{g.name}</span>
              <span className="gm-count">{countFor(g.id)} 个</span>
              <button className="mini" onClick={() => rename(g.id, g.name)}>重命名</button>
              <button className="mini danger" disabled={g.id === DEFAULT_GROUP} onClick={() => remove(g.id, g.name)}>删除</button>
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
  if (!open) return null;
  return (
    <div className="modal" onClick={() => setOpen(false)}>
      <div className="modal-panel small" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head"><h3>设置</h3><button className="icon-btn" onClick={() => setOpen(false)}><X size={14} /></button></div>
        <div className="settings-body">
          <div className="setting-row"><span>主题</span><div className="seg"><button className={theme === "dark" ? "on" : ""} onClick={() => setTheme("dark")}>深色</button><button className={theme === "light" ? "on" : ""} onClick={() => setTheme("light")}>浅色</button></div></div>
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
          <div className="setting-note">默认「专业」使用 Inter + Noto Sans CJK，接近 TradingView 的界面风格；文楷需系统安装 LXGW WenKai Screen。主自选「全部」视图会自动占满，卡片尺寸上限用于分类/分组/富途等细分视图。</div>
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
  const init = useApp((s) => s.init);
  const meta = useApp((s) => s.meta);
  const ticks = useApp((s) => s.ticks);
  const theme = useApp((s) => s.theme);
  const tab = useApp((s) => s.tab);
  const setTab = useApp((s) => s.setTab);
  const category = useApp((s) => s.category);
  const setCategory = useApp((s) => s.setCategory);
  const selectKey = useApp((s) => s.selectKey);
  const manual = useApp((s) => s.manual);
  const alerts = useApp((s) => s.alerts);
  const setAlertOpen = useApp((s) => s.setAlertOpen);
  const setAlertDraft = useApp((s) => s.setAlertDraft);
  const alertEvent = useApp((s) => s.alertEvent);
  const setSettingsOpen = useApp((s) => s.setSettingsOpen);
  const watchKeys = useApp((s) => s.watchKeys);
  const futuKeys = useApp((s) => s.futuKeys);
  const [initialUi] = useState(readUiPrefs);
  const [query, setQuery] = useState("");
  const [chartTop, setChartTop] = useState<string | null>(initialUi.chartTop);
  const [chartBottom, setChartBottom] = useState<string | null>(initialUi.chartBottom);
  const [intervalTop, setIntervalTop] = useState(initialUi.intervalTop);
  const [intervalBottom, setIntervalBottom] = useState(initialUi.intervalTop);
  const [activeSlot, setActiveSlot] = useState<ChartSlot>(initialUi.activeSlot);
  const [cardSize, setCardSize] = useState<CardSize>(initialUi.cardSize);
  const [fontFamily, setFontFamily] = useState<FontFamily>(initialUi.fontFamily);
  const [fontScale, setFontScale] = useState<FontScale>(initialUi.fontScale);
  const [groups, setGroups] = useState<GroupConfig>(readGroups);
  const [groupOpen, setGroupOpen] = useState(false);
  const [bulkMode, setBulkMode] = useState(false);
  const [selectedCards, setSelectedCards] = useState<Set<string>>(new Set());
  const [bulkGroup, setBulkGroup] = useState(DEFAULT_GROUP);
  const [toasts, setToasts] = useState<{ alert: Alert; value: number }[]>([]);
  const activeSlotRef = useRef(activeSlot);
  useEffect(() => { activeSlotRef.current = activeSlot; }, [activeSlot]);

  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  useEffect(() => init(), [init]);
  useEffect(() => {
    writeUiPrefs({ chartTop, chartBottom, intervalTop, intervalBottom, activeSlot, tab, category, cardSize, fontFamily, fontScale });
  }, [chartTop, chartBottom, intervalTop, intervalBottom, activeSlot, tab, category, cardSize, fontFamily, fontScale]);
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
    if (!alertEvent) return;
    const { alert, event } = alertEvent;
    const value = Number(event.value);
    setToasts((list) => [{ alert, value }, ...list.filter((t) => t.alert.id !== alert.id)].slice(0, 4));
    playAlertSound();
    try {
      if ("Notification" in window && Notification.permission === "granted") {
        new Notification(`Tboard 提醒 · ${alert.symbol}`, {
          body: alert.kind === "price"
            ? `${alert.dir === "above" ? "≥" : "≤"} ${fmtPrice(alert.threshold)}，现价 ${fmtPrice(value)}`
            : `${alert.windowMin} 分钟${alert.dir === "above" ? "涨幅 ≥" : "跌幅 ≤"} ${alert.threshold}%，当前 ${fmtPct(value)}`,
        });
      }
    } catch { /* ignore */ }
  }, [alertEvent]);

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

  const fillWatch = tab === "watch" && category === "全部" && !query.trim() && !groups.groupView;
  const cardMax = fillWatch ? Number.POSITIVE_INFINITY : CARD_MAX[cardSize];
  const pinned = useMemo(() => new Set(groups.pinned), [groups.pinned]);
  const collapsed = useMemo(() => new Set(groups.collapsed), [groups.collapsed]);
  const sections = useMemo<WatchSection[]>(() => {
    if (tab !== "watch") return [];
    return groups.groups.map((g) => ({
      id: g.id,
      name: g.name,
      keys: filtered.filter((k) => (groups.assignments[k] || DEFAULT_GROUP) === g.id),
      collapsed: collapsed.has(g.id),
    }));
  }, [groups.groups, groups.assignments, filtered, tab, collapsed]);
  const flatKeys = useMemo(() => {
    if (tab !== "watch") return filtered;
    return [...filtered].sort((a, b) => Number(pinned.has(b)) - Number(pinned.has(a)));
  }, [filtered, pinned, tab]);

  const toggleSelect = useCallback((key: string) => {
    setSelectedCards((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }, []);
  const moveSelected = () => {
    if (!selectedCards.size) return;
    const assignments = { ...groups.assignments };
    for (const key of selectedCards) {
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
    for (const key of selectedCards) {
      try { await removeWatchlist(key); } catch { /* continue with remaining */ }
    }
    setSelectedCards(new Set());
    setBulkMode(false);
    await useApp.getState().reloadWatchlist();
  };
  const toggleCollapse = (id: string) => {
    const next = new Set(groups.collapsed);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setGroups({ ...groups, collapsed: [...next] });
  };

  const remove = useCallback(async (key: string) => {
    if (!window.confirm("从自选移除 " + key + "？")) return;
    await removeWatchlist(key);
    await useApp.getState().reloadWatchlist();
    if (useApp.getState().selectedKey === key) selectKey(null);
  }, [selectKey]);

  const quickAlert = (key: string, price: number) => {
    const current = ticks[key]?.price;
    const dir = current == null || price >= Number(current) ? "above" : "below";
    const abs = Math.abs(price);
    const digits = abs >= 100 ? 2 : abs >= 1 ? 3 : abs >= 0.01 ? 5 : 8;
    selectKey(key);
    setAlertDraft({ key, threshold: Number(price.toFixed(digits)), dir });
    setAlertOpen(true);
  };

  const reorder = useCallback(async (from: string, to: string) => {
    const state = useApp.getState();
    const sourceKeys = state.tab === "watch" ? sortedWatchKeys(state) : state.futuKeys;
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
    if (activeSlotRef.current === "top") setChartTop(key);
    else setChartBottom(key);
  }, [selectKey]);

  const changeInterval = useCallback((value: string) => {
    setIntervalTop(value);
    setIntervalBottom(value);
  }, []);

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
              <div className="slot-head"><span>上方 K 线</span><em>右键 K 线设提醒 · 点击卡片加载到上方</em></div>
              {topItem ? (
                <ChartPanel item={topItem} alerts={alerts} interval={intervalTop} onIntervalChange={changeInterval} onQuickAlert={(p) => quickAlert(topItem.key, p)} onAlert={(k) => { selectKey(k); setAlertDraft(null); setAlertOpen(true); }} />
              ) : <div className="slot-empty">选择上方标的</div>}
            </div>
            <div
              className={`chart-slot ${activeSlot === "bottom" ? "active" : ""}`}
              onClick={() => { setActiveSlot("bottom"); if (chartBottom) selectKey(chartBottom); }}
            >
              <div className="slot-head"><span>下方 K 线</span><em>右键 K 线设提醒 · 点击卡片加载到下方</em></div>
              {bottomItem ? (
                <ChartPanel item={bottomItem} alerts={alerts} interval={intervalBottom} onIntervalChange={changeInterval} onQuickAlert={(p) => quickAlert(bottomItem.key, p)} onAlert={(k) => { selectKey(k); setAlertDraft(null); setAlertOpen(true); }} />
              ) : <div className="slot-empty">选择下方标的</div>}
            </div>
          </div>

          <aside className="watch-side">
            <div className="watch-head">
              <div className="watch-title">{tab === "watch" ? "自选" : "富途美股"} <span>{filtered.length}</span></div>
              <div className="slot-switch">
                <span>卡片加载到</span>
                <button className={activeSlot === "top" ? "on" : ""} onClick={() => setActiveSlot("top")}>上方</button>
                <button className={activeSlot === "bottom" ? "on" : ""} onClick={() => setActiveSlot("bottom")}>下方</button>
              </div>
            </div>
            {tab === "watch" && (
              <div className="watch-tools">
                <button className={groups.groupView ? "on" : ""} onClick={() => setGroups({ ...groups, groupView: !groups.groupView })}><Layers size={11} /> 分组视图</button>
                <button onClick={() => setGroupOpen(true)}>管理分组</button>
                <button className={bulkMode ? "on" : ""} onClick={() => setBulkMode((v) => !v)}>批量</button>
                <span className="dim">{groups.groupView ? `${groups.groups.length} 个分组` : "平铺 · 置顶优先"}</span>
              </div>
            )}
            {tab === "watch" && bulkMode && (
              <div className="bulk-bar">
                <b>{selectedCards.size} 已选</b>
                <select value={bulkGroup} onChange={(e) => setBulkGroup(e.target.value)}>
                  {groups.groups.map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
                </select>
                <button className="mini" disabled={!selectedCards.size} onClick={moveSelected}>移动</button>
                <button className="mini" disabled={!selectedCards.size} onClick={() => pinSelected(true)}>置顶</button>
                <button className="mini" disabled={!selectedCards.size} onClick={() => pinSelected(false)}>取消置顶</button>
                <button className="mini danger" disabled={!selectedCards.size} onClick={deleteSelected}>删除</button>
                <button className="mini" disabled={!selectedCards.size} onClick={() => setSelectedCards(new Set())}>清空</button>
              </div>
            )}
            <div className="watch-body">
              <div className="watch-scroll">
                {tab === "watch" ? (
                  <GroupedGrid
                    sections={groups.groupView ? sections : [{ id: "all", name: "全部", keys: flatKeys, collapsed: false }]}
                    showHeaders={groups.groupView}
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
                ) : (
                  <CardGrid
                    keys={filtered}
                    maxSize={cardMax}
                    onOpen={openCard}
                    onRemove={remove}
                    onReorder={reorder}
                    removable={false}
                    dragEnabled={false}
                  />
                )}
              </div>
              <LiveNews />
            </div>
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
