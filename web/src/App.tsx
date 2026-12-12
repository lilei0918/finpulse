import { lazy, memo, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { CalendarDays, Check, Crosshair, Flag, FolderPlus, ListChecks, Minus, Newspaper, Pencil, Plus, Table2, Trash2, ChartNoAxesCombined, Command, Focus, LayoutGrid, ListFilter, PanelsTopLeft, ChevronDown, ChevronRight, ChevronsDownUp, ChevronsUpDown, ExternalLink, GripVertical, Layers, Pin, Radar, Search, Settings, Star, X } from "lucide-react";
import { addWatchRef, addWatchlist, fetchUiGroups, removeWatchlist, saveUiGroups, saveWatchOrder, searchSymbols } from "./api";
import { clampActiveIndex, resolveCardTarget, sameInstrument } from "./chartLinkage";
import { AlertManager, AlertModal } from "./AlertModal";
import { KlineHealthModal } from "./components/KlineHealthModal";
import { ChartPanel, INTERVAL_LABEL, QUICK_INTERVALS } from "./Chart";
import {
  CONCEPT_ORDER, MARKET_ORDER, PRIMARY_ORDER,
  listingStatusOf, marketLabel, marketOf, primaryOf, subOf, tagsOf,
} from "./classification";
import { DEFAULT_GROUP, newGroupId, normalizeGroups, readGroups, writeGroups, type GroupConfig } from "./groups";
import { LiveNews } from "./LiveNews";
import { NewsVoice } from "./components/NewsVoice";
import { DEFAULT_CHART_KEYS, readUiPrefs, writeUiPrefs, type CardSize, type FontFamily, type FontScale, type RowDensity } from "./prefs";
import { THEMES, readLastDark, themeLabel, type ThemeId, type Updown } from "./theme";
import { tierFor } from "./thresholds";
import { CHART_LAYOUTS, DOCK_MAX, DOCK_MIN, LAYOUT_SLOTS, readWorkspace, writeWorkspace,
  type ChartLayout, type WorkspaceMode } from "./workspace";
import { useRenderCount } from "./perf";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { Button } from "./ui/Button";
import { Dialog } from "./ui/Dialog";
import { Select } from "./ui/Select";
import { Segmented } from "./ui/Tabs";
import { Menu } from "./ui/Menu";
import { EmptyState } from "./components/EmptyState";
import { IndexFuturesPills } from "./components/IndexFuturesPills";
import { extendedLabel, extendedOf, extendedOfWatch } from "./extended";
import { hideSymbol, pruneHidden, revealSymbol, useHiddenSymbols } from "./hidden";
import { mergeUsExtra, type ExtendedResponse, type PremiumResponse, type UsExtra, type UsExtraKeySpec } from "./usExtra";
const RESEARCH_LAYOUT_KEY = "finpulse_research_layout_v1";
const DEFAULT_RESEARCH_LAYOUT = { infoRatio: 3 / 8, height: 343 };
function readResearchLayout(): { infoRatio: number; height: number } {
  const raw = readJson<Record<string, unknown>>(RESEARCH_LAYOUT_KEY, {});
  const infoRatio = Math.max(0.24, Math.min(0.64, Number(raw.infoRatio) || DEFAULT_RESEARCH_LAYOUT.infoRatio));
  const height = Math.max(240, Math.min(620, Number(raw.height) || DEFAULT_RESEARCH_LAYOUT.height));
  return { infoRatio, height };
}

const ScannerModal = lazy(() => import("./components/ScannerModal").then((m) => ({ default: m.ScannerModal })));
const HeatmapSidebar = lazy(() => import("./components/HeatmapSidebar").then((m) => ({ default: m.HeatmapSidebar })));
const CalendarPanel = lazy(() => import("./components/CalendarPanel").then((m) => ({ default: m.CalendarPanel })));
import { HealthDashboard } from "./components/HealthDashboard";
import { TradeNotices } from "./components/TradeNotices";
import { startTradeNotifications } from "./tradeNotify";
import { TradingDock } from "./components/TradingDock";
import { OmsTradingDock } from "./components/OmsTradingDock";
import { useTradingAccount } from "./tradingAccount";
import type { PaletteActionId } from "./components/CommandPalette";
import { setChartPrefs, useChartPrefs } from "./chartPrefs";
import { FLAG_COLORS, useFlags, type FlagId } from "./flags";
import { FlagButton } from "./components/FlagButton";
import { SymbolDetails } from "./components/SymbolDetails";
import { PinnedSparkline } from "./components/PinnedSparkline";
import { InstrumentDetails } from "./components/InstrumentDetails";
import { StockNewsPanel } from "./components/StockNewsPanel";
import { setPinnedKeys } from "./sparklineStore";
const CommandPalette = lazy(() => import("./components/CommandPalette").then((m) => ({ default: m.CommandPalette })));
const DataStudio = lazy(() => import("./components/DataStudio").then((m) => ({ default: m.DataStudio })));
import { bucketLabel, bucketOf, type MarketBucket, type MarketFocus, type RibbonMarket } from "./marketBuckets";
import { pushRecentKey, readMarketFocusPrefs, writeMarketFocusPrefs } from "./uxPrefs";
import { STORAGE_KEYS, readFlag, readJson, readText, writeFlag, writeJson, writeText } from "./storage";
import { Header } from "./components/Header";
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
import { SPOT_ASSETS, type SpotAsset } from "./spotAssets";
import "./styles.css";
import "./ui/ui.css";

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

function SpotPill({ asset, onOpen, motion = true }: { asset: SpotAsset; onOpen: (key: string) => void; motion?: boolean }) {
  // 每个现货只订阅自己的 key，避免任意一个 tick 都重渲染整组。
  const tick = useApp((s) => s.ticks[asset.key]);
  const price = tick?.price;
  const pct = tick?.change_pct;
  const loading = tick == null;
  const stale = !loading && (tick.stale || price == null);
  const prevPrice = useRef<number | null>(null);
  const priceRef = useRef<HTMLSpanElement | null>(null);

  useEffect(() => {
    const next = price == null ? null : Number(price);
    const prev = prevPrice.current;
    prevPrice.current = next;
    const el = priceRef.current;
    if (!el) return;
    if (!motion) {
      el.classList.remove("flash-up", "flash-down");
      return;
    }
    if (stale) {
      el.classList.remove("flash-up", "flash-down");
      return;
    }
    if (next == null || prev == null || next === prev) return;
    const cls = next > prev ? "flash-up" : "flash-down";
    el.classList.remove("flash-up", "flash-down");
    void el.offsetWidth;
    el.classList.add(cls);
    const timer = window.setTimeout(() => el.classList.remove(cls), 220);
    return () => {
      window.clearTimeout(timer);
      el.classList.remove(cls);
    };
  }, [price, stale, motion]);

  const title = `${asset.label} 现货\n价格：${spotPrice(asset, price)}\n24h：${fmtPct(pct)}\n点击加载到当前图`;

  return (
    <span
      className={`spot-pill ${stale ? "offline" : ""} ${loading ? "skeleton" : ""}`}
      title={title}
      onClick={() => !loading && onOpen(asset.key)}
      role="button"
      tabIndex={loading ? -1 : 0}
      aria-label={title.replace(/\n/g, "，")}
      onKeyDown={(e) => {
        if (loading) return;
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onOpen(asset.key);
        }
      }}
    >
      <SpotIcon asset={asset} />
      {loading ? (
        <>
          <span className="spot-skeleton-text" aria-hidden="true" />
          <span className="spot-skeleton-pct" aria-hidden="true" />
        </>
      ) : (
        <>
          <span
            ref={priceRef}
            className={`spot-price ${pct != null ? (pct >= 0 ? "up" : "down") : ""}`}
          >
            {spotPrice(asset, price)}
          </span>
          <span className={`spot-pct ${pct != null ? (pct >= 0 ? "up" : "down") : ""}`}>{fmtPct(pct)}</span>
        </>
      )}
    </span>
  );
}

const SpotPillMemo = memo(SpotPill, (a, b) => a.asset.id === b.asset.id && a.onOpen === b.onOpen && a.motion === b.motion);

function SpotTicker({ onOpen, motion }: { onOpen: (key: string) => void; motion?: boolean }) {
  return (
    <div className="spot-ticker">
      {SPOT_ASSETS.map((asset) => <SpotPillMemo asset={asset} key={asset.id} onOpen={onOpen} motion={motion} />)}
      <IndexFuturesPills />
    </div>
  );
}

function SearchBox({ onPick }: { onPick: () => void }) {
  const [q, setQ] = useState("");
  const [items, setItems] = useState<SearchItem[]>([]);
  const [errors, setErrors] = useState<string[]>([]);
  // 降级说明（如"币安目录被地区限制，仅腾讯通道可用"）。与 errors 分开：
  // errors 是"全挂了"，notes 是"少了一个源但还能用"。
  const [notes, setNotes] = useState<string[]>([]);
  const [open, setOpen] = useState(false);
  const [adding, setAdding] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    const dismiss = (event: PointerEvent) => {
      if (!wrap.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", dismiss);
    return () => document.removeEventListener("pointerdown", dismiss);
  }, [open]);

  useEffect(() => {
    const query = q.trim();
    if (!query || !open) return;
    const controller = new AbortController();
    setLoading(true);
    setItems([]);
    setErrors([]);
    const timer = window.setTimeout(async () => {
      try {
        const data = await searchSymbols(query, controller.signal);
        if (controller.signal.aborted) return;
        setItems((data.items || []).filter((it) => it.source !== "futu"));
        setErrors(data.errors || []);
        setNotes(data.notes || []);
      } catch (error) {
        if (!controller.signal.aborted) setErrors([String(error)]);
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }, 280);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [q, open]);

  const add = async (it: SearchItem) => {
    const pendingKey = it.key || `${it.source}:${it.symbol}`;
    setAdding(pendingKey);
    try {
      const payload: Record<string, unknown> = {
        source: it.source, name: it.name, label: it.label,
        tag: it.tag || "", sec_type: it.sec_type || "",
      };
      if (it.source === "binance") {
        payload.ticker = it.ticker;
      } else if (it.source === "stock") {
        payload.source = it.provider;
        payload.symbol = it.symbol;
        payload.key = it.key;
        payload.market = it.market;
        payload.exchange = it.exchange;
      } else {
        payload.code = it.code;
      }
      await addWatchlist(payload);
      revealSymbol(it.symbol);
      await useApp.getState().reloadWatchlist();
      setQ("");
      setOpen(false);
      onPick();
    } catch (e) {
      setErrors([String(e)]);
    } finally {
      setAdding(null);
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
    <div className="search-wrap" ref={wrap}
      onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false); }}
      onKeyDown={(event) => {
        if (event.key === "Escape" && open) {
          event.stopPropagation();
          input.current?.focus();
          setOpen(false);
        }
      }}>
      <Search size={14} className="search-icon" />
      <input ref={input} className="search" aria-label="搜索标的并加入自选" title="可搜索币安及腾讯美股/港股/A股" placeholder="搜索代码或名称，加自选"
        value={q} onChange={(event) => { setQ(event.target.value); setOpen(Boolean(event.target.value.trim())); }}
        onFocus={() => { if (q.trim()) setOpen(true); }} onClick={() => { if (q.trim()) setOpen(true); }} />
      {q && <button className="search-clear" aria-label="清空标的搜索" onClick={() => { input.current?.focus(); setQ(""); setOpen(false); }}><X size={13} /></button>}
      {open && (
        <div className="search-pop" aria-label="标的搜索结果">
          {loading && <div className="pop-empty" role="status">正在搜索…</div>}
          {!loading && items.length === 0 && (
            <EmptyState
              compact
              title={errors.length ? "搜索源暂时不可用" : "没有找到结果"}
              hint={
                errors.length
                  ? errors.join("，")
                  : notes.length
                    ? notes.join("；")
                    : `币安 + 腾讯里没有匹配「${q}」的合约/正股`
              }
            />
          )}
          {/* 有结果但某个源降级：给一行说明，避免用户以为"币安没有这个标的" */}
          {!loading && items.length > 0 && notes.length > 0 && (
            <div className="pop-note" role="status">{notes.join("；")}</div>
          )}
          {items.map((it) => (
            <div className="pop-item" key={`${it.source}:${it.symbol}`}>
              <span className="pop-sym">{it.symbol}</span>
              <span className="pop-name">{it.label}{it.name && it.name !== it.label ? ` · ${it.name}` : ""}</span>
              <span className="pop-tag">{it.tag || it.sec_type || "合约"}</span>
              {it.in_watchlist ? (
                <button className="mini danger" onClick={() => remove(it.key!)}><Minus size={12} />移除</button>
              ) : (
                <button className="mini" disabled={adding === (it.key || `${it.source}:${it.symbol}`)} onClick={() => add(it)}>
                  {adding === (it.key || `${it.source}:${it.symbol}`) ? "加入中…" : <><Plus size={12} />自选</>}
                </button>
              )}
            </div>
          ))}
          {items.length > 0 && errors.length > 0 && <div className="pop-empty" role="status">部分源不可用：{errors.join("，")}</div>}
        </div>
      )}
    </div>
  );
}

function CardImpl({ item, size, pinned = false, selected = false, selectMode = false, extra = null, onToggleSelect, onOpen, onRemove, onDragStart, onDrop, onDragEnd, removable = true, dragEnabled = true, motion = true }: {
  item: MetaItem; size: number;
  pinned?: boolean; selected?: boolean; selectMode?: boolean;
  extra?: UsExtra | null;
  onToggleSelect?: (key: string) => void;
  onOpen: (key: string) => void; onRemove: (key: string) => void;
  onDragStart: () => void; onDrop: () => void; onDragEnd: () => void;
  removable?: boolean; dragEnabled?: boolean; motion?: boolean;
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
  // 只有美股正股展示扩展时段；合约只展示相对正股涨跌幅，其它标的不渲染这一行。
  const isUsStock = item.source === "global_stock" && item.market === "us";
  const isContract = item.source === "binance_tradifi";
  // 批次接口未返回时退回 tick 自带的扩展行情，避免首屏空一帧。
  const extQuote = isUsStock ? (extra?.kind === "stock" ? extra.extended : null) ?? extendedOf(tick) : null;
  const contractPct = isContract && extra?.kind === "contract" ? extra.premium : null;
  // 休市兜底的「最近一次扩展时段」行情：须带日期并弱化，不能看起来像实时。
  const extStale = !!(extQuote && extra?.stale);
  const extDate = extStale ? (extra?.quoteDate || "") : "";
  const extraTitle = extStale && extQuote
    ? `最近一次扩展时段行情（${extDate ? `${extDate} ` : ""}${extendedLabel(extQuote.session)}），非实时`
    : [
      extQuote ? "盘前/盘后 = 正股扩展时段相对常规收盘" : "",
      contractPct != null ? "合约相对标的价格的溢折价" : "",
    ].filter(Boolean).join("；");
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
    const prev = prevPrice.current;
    prevPrice.current = next;
    const el = priceRef.current;
    if (!el) return;
    if (!motion) {
      el.classList.remove("flash-up", "flash-down");
      return;
    }
    if (offline) {
      el.classList.remove("flash-up", "flash-down");
      return;
    }
    if (next == null || prev == null || next === prev) return;
    const cls = next > prev ? "flash-up" : "flash-down";
    el.classList.remove("flash-up", "flash-down");
    void el.offsetWidth;
    el.classList.add(cls);
    const timer = window.setTimeout(() => el.classList.remove(cls), 220);
    return () => {
      window.clearTimeout(timer);
      el.classList.remove(cls);
    };
  }, [price, offline, motion]);

  return (
    <div className={`card ${compact ? "compact" : ""} ${tiny ? "tiny" : ""} ${pinned ? "pinned" : ""} ${selected ? "selected" : ""} ${pct != null && pct >= 0 ? "up" : pct != null ? "down" : ""} ${offline ? "offline" : ""} ${delayed ? "delayed" : ""} ${closed ? "closed" : ""}`} data-group={group} data-offline={offline ? "1" : "0"} title={`${displaySymbol(item)} · ${item.label}${statusText ? ` · ${statusText}` : ""}${pinned ? " · 已置顶" : ""}`} role="button" tabIndex={0} aria-label={`${displaySymbol(item)} ${item.label}`} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); selectMode ? onToggleSelect?.(item.key) : onOpen(item.key); } }} draggable={dragEnabled} onDragStart={(e) => { if (!dragEnabled) return; e.dataTransfer.effectAllowed = "move"; onDragStart(); }} onDragOver={(e) => { if (dragEnabled) e.preventDefault(); }} onDrop={(e) => { if (dragEnabled) { e.preventDefault(); onDrop(); } }} onDragEnd={onDragEnd} onClick={() => selectMode ? onToggleSelect?.(item.key) : onOpen(item.key)} data-key={item.key}>
      <div className="card-head">
        <span className="sym">{displaySymbol(item)}</span>
        <span className="tag" data-tag={tag}>{tag}</span>
        <FlagButton itemKey={item.key} />
        {statusText && <span className={`state-dot ${offline ? "offline" : delayed ? "delayed" : "closed"}`} title={statusText} />}
        {dragEnabled && <span className="drag" data-tip="拖动排序"><GripVertical size={12} /></span>}
        {removable && <button className="remove" data-tip="移除" onClick={(e) => { e.stopPropagation(); onRemove(item.key); }}><X size={11} /></button>}
        {selected && <span className="select-mark">✓</span>}
      </div>
      <div className="name" title={item.label}>{item.label}</div>
      <div className="quote">
        <span ref={priceRef} className="price">{fmtPrice(price)}</span>
        <span className="quote-right">
          <span className="pct">{fmtPct(pct)}</span>
          {(extQuote || contractPct != null) && (
            <span className={extStale ? "ext-chip ext-stale" : "ext-chip"} title={extraTitle}>
              {extQuote && (
                <>
                  <i className="ext-tag">{extendedLabel(extQuote.session)}</i>
                  <span className="ext-price">{fmtPrice(extQuote.price)}</span>
                  <span className={extQuote.change_pct >= 0 ? "up" : "down"}>{fmtPct(extQuote.change_pct)}</span>
                  {extStale && extDate ? <span className="ext-date">· {extDate}</span> : null}
                </>
              )}
              {contractPct != null && (
                <>
                  <i className="ext-tag">{contractPct > 0 ? "溢价" : contractPct < 0 ? "折价" : "平价"}</i>
                  <span className={contractPct >= 0 ? "up" : "down"}>{fmtPct(contractPct)}</span>
                </>
              )}
            </span>
          )}
        </span>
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
    && a.dragEnabled === b.dragEnabled
    && a.motion === b.motion
    && (a.extra?.kind ?? "") === (b.extra?.kind ?? "")
    && (a.extra?.premium ?? null) === (b.extra?.premium ?? null)
    && (a.extra?.extended?.session ?? "") === (b.extra?.extended?.session ?? "")
    && (a.extra?.extended?.change_pct ?? null) === (b.extra?.extended?.change_pct ?? null)
    && (a.extra?.extended?.price ?? null) === (b.extra?.extended?.price ?? null)
    && (a.extra?.stale ?? false) === (b.extra?.stale ?? false)
    && (a.extra?.quoteDate ?? "") === (b.extra?.quoteDate ?? ""),
);

function CardGrid({ keys, maxSize, usExtra, onOpen, onRemove, onReorder, removable = true, dragEnabled = true, motion = true }: {
  keys: string[]; maxSize: number; usExtra?: Record<string, UsExtra>;
  onOpen: (k: string) => void; onRemove: (k: string) => void; onReorder: (from: string, to: string) => void;
  removable?: boolean; dragEnabled?: boolean; motion?: boolean;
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
            extra={usExtra?.[k] ?? null}
            onOpen={onOpen}
            onRemove={onRemove}
            onDragStart={() => { drag.current = k; }}
            onDrop={() => { if (drag.current && drag.current !== k) onReorder(drag.current, k); drag.current = null; }}
            onDragEnd={() => { drag.current = null; }}
            removable={removable}
            dragEnabled={dragEnabled}
            motion={motion}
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
  /** 分组头的补充说明（data-tip）。 */
  tip?: string;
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

function GroupedGrid({ sections, showHeaders, maxSize, usExtra, pinned, selected, selectMode, onToggleSelect, onToggleCollapse, onOpen, onRemove, onReorder, removable = true, dragEnabled = true, motion = true }: {
  sections: WatchSection[]; showHeaders: boolean; maxSize: number; usExtra?: Record<string, UsExtra>;
  pinned: Set<string>; selected: Set<string>; selectMode: boolean;
  onToggleSelect: (key: string) => void; onToggleCollapse: (id: string) => void;
  onOpen: (key: string) => void; onRemove: (key: string) => void; onReorder: (from: string, to: string) => void;
  removable?: boolean; dragEnabled?: boolean; motion?: boolean;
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
        extra={usExtra?.[k] ?? null}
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
        motion={motion}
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
            <button className="watch-group-head" data-tip={section.tip} onClick={() => onToggleCollapse(section.id)}>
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

/**
 * 市场过滤 chip：显示当前「仅 X」过滤并提供一键清除。
 *
 * Esc 只清过滤词、不清市场过滤，所以这个 chip 是市场过滤的唯一出口。
 */
function MarketFocusChip({ focus, onClear }: { focus: MarketFocus; onClear: () => void }) {
  return (
    <button
      className="market-focus-chip"
      data-tip="清除市场过滤，显示全部市场"
      onClick={onClear}
    >
      仅 {bucketLabel(focus.market)} · 显示全部市场
    </button>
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

const WatchRow = memo(function WatchRowImpl({ k, item, pinned, selected, selectMode, removable, showRemove = false, dragEnabled, isFav, inWatch, note, extra = null, onToggleFav, onEditNote, onToggleSelect, onOpen, onRemove, onDragStart, onDrop, onDragEnd, motion = true }: {
  k: string; item: MetaItem;
  pinned: boolean; selected: boolean; selectMode: boolean; removable: boolean; showRemove?: boolean; dragEnabled: boolean;
  isFav: boolean; inWatch: boolean; note?: string;
  extra?: UsExtra | null;
  onToggleFav: (k: string) => void; onEditNote: (k: string, text: string) => void;
  onToggleSelect: (k: string) => void; onOpen: (k: string) => void; onRemove: (k: string) => void;
  onDragStart: () => void; onDrop: () => void; onDragEnd: () => void; motion?: boolean;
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
  const warning = !connected || dataStatus === "source_offline" ? "离线"
    : dataStatus === "delayed" ? `延迟 ${tick?.stale_secs ?? Math.round((tick?.age_ms ?? 0) / 1000)} 秒` : "";
  const pct = tick?.change_pct;
  // 与卡片一致：正股显示扩展时段（标签 + 价格 + 涨跌幅），合约只显示相对正股涨跌幅。
  const isUsStock = item.source === "global_stock" && item.market === "us";
  const isContract = item.source === "binance_tradifi";
  const extQuote = isUsStock ? (extra?.kind === "stock" ? extra.extended : null) ?? extendedOfWatch(tick) : null;
  const contractPct = isContract && extra?.kind === "contract" ? extra.premium : null;
  // 与卡片一致：休市兜底的历史行情带日期并弱化，不能看起来像实时。
  const extStale = !!(extQuote && extra?.stale);
  const extDate = extStale ? (extra?.quoteDate || "") : "";
  const extTitle = extStale && extQuote
    ? `最近一次扩展时段行情（${extDate ? `${extDate} ` : ""}${extendedLabel(extQuote.session)}），非实时`
    : [
      extQuote ? "盘前/盘后 = 正股扩展时段相对常规收盘" : "",
      contractPct != null ? "合约相对标的价格的溢折价" : "",
    ].filter(Boolean).join("；");
  const tier = tierFor(pct, item.market);
  const info = infoFor(item.symbol);
  const brief = note || info?.brief;

  useEffect(() => {
    const next = tick?.price == null ? null : Number(tick.price);
    const prev = prevPrice.current;
    prevPrice.current = next;
    const el = priceRef.current;
    if (!el) return;
    if (!motion) {
      el.classList.remove("flash-up", "flash-down");
      return;
    }
    if (offline) {
      el.classList.remove("flash-up", "flash-down");
      return;
    }
    if (next == null || prev == null || next === prev) return;
    const cls = next > prev ? "flash-up" : "flash-down";
    el.classList.remove("flash-up", "flash-down");
    void el.offsetWidth;
    el.classList.add(cls);
    const timer = window.setTimeout(() => el.classList.remove(cls), 220);
    return () => {
      window.clearTimeout(timer);
      el.classList.remove(cls);
    };
  }, [tick?.price, offline, motion]);

  return (
    <div
      className={`wl-row ${selected ? "selected" : ""} ${pinned ? "pinned" : ""} ${offline ? "offline" : ""} ${tier ? `tier-${tier} ${pct != null && pct >= 0 ? "tier-up" : "tier-down"}` : ""}`}
      role="button"
      tabIndex={0}
      aria-label={`${displaySymbol(item)} ${item.label}`}
      onKeyDown={(e) => {
        // 行内备注按钮/输入框有自己的键盘语义：Enter/空格不能冒泡成整行开图，
        // 否则备注编辑器打不开，编辑时输入空格也会被行级快捷操作吞掉。
        const target = e.target as HTMLElement;
        if (target !== e.currentTarget && target.closest("button, input, textarea, select, a, [contenteditable='true']")) return;
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          selectMode ? onToggleSelect(k) : onOpen(k);
        }
      }}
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
      <FlagButton itemKey={k} />
      <button
        className={`wl-star ${starred ? "on" : ""} ${inWatch ? "" : "add"}`}
        data-tip={starred ? "取消收藏" : "设为收藏"}
        onClick={(e) => {
          e.stopPropagation();
          setStarred((v) => !v);
          onToggleFav(k);
        }}
      >
        <Star size={11} fill={starred ? "currentColor" : "none"} />
      </button>
      {/* 删除按钮放在数值列之前：最右侧必须是 price/5m/24h 三个数值列，右边缘对齐。
          槽位始终参与 grid 占位，按钮不渲染时也不会让后续列整体左移。 */}
      {!selectMode && (
        <span className="wl-remove-slot">
          {removable && (inWatch || showRemove) && (
            <button
              className={`wl-remove ${showRemove ? "always" : ""}`}
              aria-label={showRemove ? "删除" : "从自选移除"}
              data-tip={showRemove ? "删除" : "从自选移除"}
              onClick={(e) => { e.stopPropagation(); onRemove(k); }}
            >
              <X size={11} />
            </button>
          )}
        </span>
      )}
      <AssetLogo item={item} />
      <div className="quote-symbol">
        <span className="wl-sym" title={item.label}>{displaySymbol(item)}</span>
        {/* 第二行只放备注/迷你走势：唯一弹性列，长文本在这里吸收。 */}
        <span className="quote-sub">
          {warning && <small className="quote-warning" title={warning}>{warning}</small>}
          {pinned ? (
            <span className="quote-spark-line"><PinnedSparkline symbolKey={k} /></span>
          ) : editing ? <input className="wl-brief-input" autoFocus value={draft} aria-label="编辑备注"
            onClick={e => e.stopPropagation()} onChange={e => setDraft(e.target.value)}
            onBlur={() => { onEditNote(k, draft); setEditing(false); }}
            onKeyDown={e => {
              if (e.key === "Escape") setEditing(false);
              if (e.key === "Enter") e.currentTarget.blur();
            }} /> :
            <button className="quote-note" data-tip={brief || "编辑备注"} aria-label="编辑备注" onClick={e => { e.stopPropagation(); setDraft(note || ""); setEditing(true); }}><Pencil size={10} className="quote-note-pencil" /><span>{note || item.label}</span></button>}
        </span>
      </div>
      <span ref={priceRef} className="wl-price">{fmtPrice(tick?.price)}
      </span>
      <span className={`wl-pct wl-pct-5m ${fiveMinute == null ? "" : fiveMinute >= 0 ? "up" : "down"}`}>{fmtPct(fiveMinute)}</span>
      <div
        className={`wl-pct wl-pct-24h ${pct != null && pct >= 0 ? "up" : pct != null ? "down" : ""} ${tier ? `tier-${tier}` : ""}`}
      >
        <span className="wl-pct-value">{fmtPct(pct)}</span>
        {(extQuote || contractPct != null) && (
          <span className={extStale ? "ext-chip ext-stale" : "ext-chip"} title={extTitle}>
            {extQuote && (<>
              <i className="ext-tag">{extendedLabel(extQuote.session)}</i>
              <span className="ext-last">
                {extStale && <span className="ext-date">{extDate || "历史"}</span>}
                <span className="ext-price">{fmtPrice(extQuote.price)}</span>
              </span>
              <span className={extQuote.change_pct >= 0 ? "up" : "down"}>{fmtPct(extQuote.change_pct)}</span>
            </>)}
            {contractPct != null && (
              <>
                <i className="ext-tag">{contractPct > 0 ? "溢价" : contractPct < 0 ? "折价" : "平价"}</i>
                <span className={contractPct >= 0 ? "up" : "down"}>{fmtPct(contractPct)}</span>
              </>
            )}
          </span>
        )}
      </div>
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
  && a.showRemove === b.showRemove
  && a.dragEnabled === b.dragEnabled
  && a.isFav === b.isFav
  && a.inWatch === b.inWatch
  && a.note === b.note
  && (a.extra?.kind ?? "") === (b.extra?.kind ?? "")
  && (a.extra?.premium ?? null) === (b.extra?.premium ?? null)
  && (a.extra?.extended?.session ?? "") === (b.extra?.extended?.session ?? "")
  && (a.extra?.extended?.change_pct ?? null) === (b.extra?.extended?.change_pct ?? null)
  && (a.extra?.extended?.price ?? null) === (b.extra?.extended?.price ?? null)
  && (a.extra?.stale ?? false) === (b.extra?.stale ?? false)
  && (a.extra?.quoteDate ?? "") === (b.extra?.quoteDate ?? ""));

// 文档式列表视图：分组内以「合约 | 标的 | 价格 | 涨跌」的紧凑行展示，
// 而不是卡片块（对应 ai-watchlist.md 的表格形态）。
type VirtualListRow =
  | { kind: "section"; section: WatchSection; count: number; pins: number }
  | { kind: "sub"; sub: WatchSubsection; pins: number }
  | { kind: "row"; key: string; sectionId: string };

function GroupedList({ sections, pinned, selected, selectMode, watchSet, favSet, notes, usExtra, scrollRef, scrollToBucket = null, hideSectionHeaders = false, onToggleSelect, onToggleCollapse, onOpen, onRemove, onReorder, onToggleFav, onEditNote, removable = true, showRemove = false, dragEnabled = true, motion = true }: {
  sections: WatchSection[];
  pinned: Set<string>; selected: Set<string>; selectMode: boolean;
  watchSet: Set<string>;
  favSet: Set<string>;
  notes: Record<string, string>;
  usExtra?: Record<string, UsExtra>;
  scrollRef: React.RefObject<HTMLDivElement | null>;
  /** 市场胶囊的定位请求（`nonce` 变化即触发一次滚动，不改用户的分组视图）。 */
  scrollToBucket?: { bucket: MarketBucket; nonce: number } | null;
  hideSectionHeaders?: boolean;
  onToggleSelect: (key: string) => void; onToggleCollapse: (id: string) => void;
  onOpen: (key: string) => void; onRemove: (key: string) => void; onReorder: (from: string, to: string) => void;
  onToggleFav: (key: string) => void;
  onEditNote: (key: string, text: string) => void;
  removable?: boolean; showRemove?: boolean; dragEnabled?: boolean; motion?: boolean;
}) {
  useRenderCount("GroupedList");
  const meta = useApp((s) => s.meta);
  const quoteClock = useApp((s) => s.quoteClock);
  const setSortFrozen = useApp((s) => s.setSortFrozen);
  const drag = useRef<string | null>(null);
  const selectedKey = useApp((s) => s.selectedKey);
  const [sort, setSort] = useState<{ field: "5m" | "24h" | "price"; direction: number } | null>(null);
  const [frozen, setFrozen] = useState<Map<string, number> | null>(null);
  // 分组内排序：只在 quoteClock（默认 4s）或用户切换排序时重算，避免每个 tick 都重建 flatItems。
  const ordered = useCallback((keys: string[]) => {
    const state = useApp.getState();
    const tickMap = state.ticks;
    const fiveMinute = state.fiveMinute;
    const value = (key: string) => {
      if (!sort) return null;
      return sort.field === "5m" ? fiveMinute[key]
        : sort.field === "price" ? tickMap[key]?.price
        : tickMap[key]?.change_pct;
    };
    return [...keys].sort((a, b) => {
      if (frozen && sort) return (frozen.get(a) ?? Infinity) - (frozen.get(b) ?? Infinity);
      const pin = Number(pinned.has(b)) - Number(pinned.has(a));
      if (pin || !sort) return pin;
      const x = value(a), y = value(b);
      if (x == null || y == null) return Number(x == null) - Number(y == null);
      return (x - y) * sort.direction;
    });
  }, [frozen, sort, pinned, quoteClock]);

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

  // 市场胶囊定位：用谓词找第一条属于该市场的行，滚到它。
  // 找不到（分组被折叠 / 过滤后没有该市场标的）就不滚，也不抛错；
  // 不展开用户折叠过的分组，也不改写 `allView`。
  useEffect(() => {
    if (!scrollToBucket || !meta) return;
    const index = flatItems.findIndex((row) => {
      if (row.kind !== "row") return false;
      const item = meta.items[row.key];
      return item ? bucketOf(item) === scrollToBucket.bucket : false;
    });
    if (index >= 0) virtualizer.scrollToIndex(index, { align: "start" });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在 nonce 变化时滚一次
  }, [scrollToBucket?.nonce]);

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
        selected={selectMode ? selected.has(k) : sameInstrument(selectedKey, k)}
        selectMode={selectMode}
        removable={removable}
        showRemove={showRemove}
        dragEnabled={dragEnabled && !selectMode && !sort}
        isFav={favSet.has(k)}
        inWatch={watchSet.has(k)}
        note={notes[k]}
        extra={usExtra?.[k] ?? null}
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
        motion={motion}
      />
    );
  };

  return (
    <div className={`watch-groups watch-list quote-list ${selectMode ? "selecting" : ""}`} onMouseLeave={() => { setFrozen(null); setSortFrozen(false); }}>
      <div className="wl-cols">
        <span className="quote-caption">标的</span>
        {([["price", "最新价"], ["5m", "5m"], ["24h", "24h"]] as const).map(([field, label]) => (
          <button key={field} className={sort?.field === field ? "sorted" : ""} data-tip={field === "5m" ? "最近五分钟涨跌幅，积累足够行情后显示" : label}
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
                <button className="watch-group-head" data-tip={item.section.tip} onClick={() => onToggleCollapse(item.section.id)}>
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

const TradFiRow = memo(function TradFiRowImpl({ k, item, name, brief, selected, inWatch, isFav, premiumPct, note, removable, onToggleFav, onOpen, onEditNote, onRemove }: {
  k: string; item: MetaItem; name: string; brief: string;
  selected: boolean;
  inWatch: boolean; isFav: boolean;
  premiumPct: number | null;
  note?: string;
  removable?: boolean;
  onToggleFav: (k: string) => void;
  onOpen: (k: string) => void; onEditNote: (k: string, text: string) => void; onRemove: (k: string) => void;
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
    <div className={`tf-row ${selected ? "selected" : ""} ${offline ? "offline" : ""} ${tier ? `tier-${tier} ${premiumPct != null && premiumPct >= 0 ? "tier-up" : "tier-down"}` : ""}`} role="button" tabIndex={0} aria-label={`${displaySymbol(item)} ${item.label}`} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpen(k); } }} onClick={() => onOpen(k)}>
      <div className="tf-main">
        <FlagButton itemKey={k} />
        <button
          className={`wl-star ${starred ? "on" : ""} ${inWatch ? "" : "add"}`}
          data-tip={starred ? "取消收藏" : "设为收藏"}
          onClick={(e) => {
            e.stopPropagation();
            setStarred((v) => !v);
            onToggleFav(k);
          }}
        >
          <Star size={11} fill={starred ? "currentColor" : "none"} />
        </button>
        {removable && inWatch && (
          <button className="wl-remove" data-tip="从自选移除" onClick={(e) => { e.stopPropagation(); onRemove(k); }}>
            <X size={11} />
          </button>
        )}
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
          data-tip="打开币安合约交易页面"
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
          data-tip={text ? `${text}（双击编辑）` : "双击添加备注"}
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
  && a.removable === b.removable
  && a.premiumPct === b.premiumPct
  && a.note === b.note);

// TradFi 目录：按 MD 板块分组，显示名称/简介/实时价格，并提供币安合约页直达。
function TradFiList({ sections, notes, watchSet, favSet, scrollRef, onToggleFav, onToggleCollapse, onOpen, onEditNote, onRemove }: {
  sections: WatchSection[];
  notes: Record<string, string>;
  watchSet: Set<string>;
  favSet: Set<string>;
  scrollRef: React.RefObject<HTMLDivElement | null>;
  onToggleFav: (key: string) => void;
  onToggleCollapse: (id: string) => void;
  onOpen: (key: string) => void;
  onEditNote: (key: string, text: string) => void;
  onRemove: (key: string) => void;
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
                <button className="watch-group-head" data-tip={item.section.tip} onClick={() => onToggleCollapse(item.section.id)}>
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
                selected={sameInstrument(selectedKey, key)}
                inWatch={watchSet.has(key)}
                isFav={favSet.has(key)}
                premiumPct={premiums[key] ?? null}
                note={notes[key]}
                removable
                onToggleFav={onToggleFav}
                onOpen={onOpen}
                onEditNote={onEditNote}
                onRemove={onRemove}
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
  const countFor = (id: string) => id === DEFAULT_GROUP
    ? (config.favorites ?? []).filter((key) => keys.includes(key)).length
    : keys.filter((key) => config.assignments[key] === id).length;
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
    if (!window.confirm(`删除分组「${name}」？组内标的仍保留在「全部」，不会被删除。`)) return;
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
        <div className="modal-head"><div><h3><Layers size={14} /> 标的分组</h3><span className="dim">{config.groups.length} 个分组</span></div><button className="icon-btn" aria-label="关闭分组管理" title="关闭" onClick={onClose}><X size={14} /></button></div>
        <div className="group-manager-actions">
          <button className="mini" onClick={() => setAdding("")}><FolderPlus size={14} />新建分组</button>
          <span className="dim">分组显示在「全部 → 我的分组」</span>
        </div>
        <div className="group-manager-note setting-note">
          收藏 = 星标集合，与自选、分组互不影响：在「全部」里点星标加入收藏，取消星标只移出收藏，不会移出自选。分组只在「全部」页的「我的分组」视图归档，删除分组不会删除任何标的。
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
              <button className="mini" onClick={commitAdd}><Check size={13} />确定</button>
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
                  <button className="mini" onClick={commitRename}><Check size={13} />确定</button>
                  <button className="mini" onClick={() => setRenaming(null)}>取消</button>
                </>
              ) : (
                <>
                  <button className="mini" disabled={g.id === DEFAULT_GROUP} onClick={() => setRenaming({ id: g.id, name: g.name })}><Pencil size={12} />重命名</button>
                  <button className="mini danger" disabled={g.id === DEFAULT_GROUP} onClick={() => remove(g.id, g.name)}><Trash2 size={12} />删除</button>
                </>
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

const TTS_VOICES = [
  ["zh-CN-YunyangNeural", "云扬 · 新闻男声"],
  ["zh-CN-XiaoxiaoNeural", "晓晓 · 自然女声"],
  ["zh-CN-YunxiNeural", "云希 · 自然男声"],
  ["zh-CN-YunjianNeural", "云健 · 沉稳男声"],
  ["zh-CN-XiaoyiNeural", "晓伊 · 活泼女声"],
] as const;

function SettingsModal({ cardSize, setCardSize, rowDensity, setRowDensity, fontFamily, setFontFamily, fontScale, setFontScale, motion, setMotion, voiceNews, setVoiceNews, ttsVoice, setTtsVoice, ttsRate, setTtsRate, onOpenHealth }: {
  cardSize: CardSize; setCardSize: (size: CardSize) => void;
  rowDensity: RowDensity; setRowDensity: (density: RowDensity) => void;
  fontFamily: FontFamily; setFontFamily: (font: FontFamily) => void;
  fontScale: FontScale; setFontScale: (scale: FontScale) => void;
  motion: boolean; setMotion: (on: boolean) => void;
  voiceNews: boolean; setVoiceNews: (on: boolean) => void;
  ttsVoice: string; setTtsVoice: (voice: string) => void;
  ttsRate: string; setTtsRate: (rate: string) => void;
  onOpenHealth: () => void;
}) {
  const open = useApp((s) => s.settingsOpen);
  const setOpen = useApp((s) => s.setSettingsOpen);
  const theme = useApp((s) => s.theme);
  const setTheme = useApp((s) => s.setTheme);
  const updown = useApp((s) => s.updown);
  const setUpdown = useApp((s) => s.setUpdown);
  const chartPrefs = useChartPrefs();
  return (
    <Dialog open={open} onOpenChange={setOpen} title="设置" size="lg"
      footer={<Button variant="secondary" onClick={onOpenHealth}>打开数据健康中心</Button>}>
      <div className="fp-settings">
        <div className="fp-setting-row"><span>主题</span>
          <Select aria-label="主题" value={theme} onValueChange={(value) => setTheme(value as ThemeId)}
            options={THEMES.map(([value, label]) => ({ value, label }))} />
        </div>
        <div className="fp-setting-row"><span>涨跌颜色</span>
          <Segmented aria-label="涨跌颜色" value={updown} onValueChange={(value) => setUpdown(value as Updown)}
            items={[{ value: "red-up", label: "红涨绿跌" }, { value: "green-up", label: "绿涨红跌" }]} />
        </div>
        <div className="fp-setting-row"><span>界面字体</span>
          <Segmented aria-label="界面字体" value={fontFamily} onValueChange={(value) => setFontFamily(value as FontFamily)}
            items={[{ value: "pro", label: "专业" }, { value: "wenkai", label: "文楷" }, { value: "system", label: "系统" }, { value: "sans", label: "黑体" }]} />
        </div>
        <div className="fp-setting-row"><span>字号</span>
          <Segmented aria-label="字号" value={String(fontScale) as "0.9" | "1" | "1.12" | "1.25"}
            onValueChange={(value) => setFontScale(Number(value) as FontScale)}
            items={[{ value: "0.9", label: "小" }, { value: "1", label: "标准" }, { value: "1.12", label: "大" }, { value: "1.25", label: "特大" }]} />
        </div>
        <div className="fp-setting-row"><span>自选卡片</span>
          <Segmented aria-label="自选卡片" value={cardSize} onValueChange={(value) => setCardSize(value as CardSize)}
            items={[{ value: "auto", label: "自动" }, { value: "small", label: "小" }, { value: "medium", label: "中" }, { value: "large", label: "大" }]} />
        </div>
        <div className="fp-setting-row"><span>自选行密度</span>
          <Segmented aria-label="自选行密度" value={rowDensity} onValueChange={(value) => setRowDensity(value as RowDensity)}
            items={[{ value: "cozy", label: "舒适" }, { value: "compact", label: "紧凑" }]} />
        </div>
        <div className="fp-setting-row"><span>价格动效</span>
          <Segmented aria-label="价格动效" value={motion ? "on" : "off"} onValueChange={(value) => setMotion(value === "on")}
            items={[{ value: "on", label: "闪烁" }, { value: "off", label: "关闭" }]} />
        </div>
        <div className="fp-setting-row"><span>资讯语音播报</span>
          <Segmented aria-label="资讯语音播报" value={voiceNews ? "on" : "off"} onValueChange={(value) => setVoiceNews(value === "on")}
            items={[{ value: "on", label: "开启" }, { value: "off", label: "关闭" }]} />
        </div>
        <div className="fp-setting-row"><span>播报音色</span>
          <Select aria-label="语音播报音色" value={ttsVoice} onValueChange={setTtsVoice}
            options={TTS_VOICES.map(([value, label]) => ({ value, label }))} />
        </div>
        <div className="fp-setting-row"><span>播报语速</span>
          <Segmented aria-label="播报语速" value={ttsRate} onValueChange={setTtsRate}
            items={["+0%", "+15%", "+30%"].map((value) => ({ value, label: value }))} />
        </div>
        <div className="fp-setting-row"><span>图上指标图例</span>
          <Segmented aria-label="图上指标图例" value={chartPrefs.legend ? "on" : "off"} onValueChange={(value) => setChartPrefs({ legend: value === "on" })}
            items={[{ value: "on", label: "显示" }, { value: "off", label: "隐藏" }]} />
        </div>
        <div className="fp-setting-row"><span>K 线收盘倒计时</span>
          <Segmented aria-label="K 线收盘倒计时" value={chartPrefs.countdown ? "on" : "off"} onValueChange={(value) => setChartPrefs({ countdown: value === "on" })}
            items={[{ value: "on", label: "显示" }, { value: "off", label: "隐藏" }]} />
        </div>
        <div className="fp-setting-row"><span>区间预设条</span>
          <Segmented aria-label="区间预设条" value={chartPrefs.rangePresets ? "on" : "off"} onValueChange={(value) => setChartPrefs({ rangePresets: value === "on" })}
            items={[{ value: "on", label: "显示" }, { value: "off", label: "隐藏" }]} />
        </div>
        <div className="fp-setting-row"><span>区间高低点</span>
          <Segmented aria-label="区间高低点" value={chartPrefs.highLow ? "on" : "off"} onValueChange={(value) => setChartPrefs({ highLow: value === "on" })}
            items={[{ value: "on", label: "显示" }, { value: "off", label: "隐藏" }]} />
        </div>
        <div className="fp-setting-row"><span>日期格式</span>
          <Segmented aria-label="日期格式" value={chartPrefs.dateFormat} onValueChange={(value) => setChartPrefs({ dateFormat: value as "MM-DD" | "MM/DD" })}
            items={[{ value: "MM-DD", label: "09-29" }, { value: "MM/DD", label: "09/29" }]} />
        </div>
        <div className="fp-setting-row"><span>默认 K 线</span><b className="mono">15m · 无 MA</b></div>
        <div className="fp-setting-note">默认 TradingView 主题；涨跌颜色与连接/警告状态颜色相互独立。备注统一使用已打包的 LXGW WenKai。</div>
      </div>
    </Dialog>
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
    <div className="toast" role="status" aria-live="polite">
      <div className="toast-title">🔔 {alert.symbol} · {alert.label}</div>
      <div className="toast-body">
        {alert.kind === "price" ? `价格 ${alert.dir === "above" ? "≥" : "≤"} ${fmtPrice(alert.threshold)}，现价 ${fmtPrice(value)}` : `${alert.windowMin} 分钟${alert.dir === "above" ? "涨幅 ≥" : "跌幅 ≤"} ${alert.threshold}% ，当前 ${fmtPct(value)}`}
      </div>
      <div className="toast-actions"><button onClick={() => { useApp.getState().selectKey(alert.key); onClose(); }}>查看</button><button onClick={onClose}>关闭</button></div>
    </div>
  );
}

/**
 * 主区容器：OMS 打开时把图表区域交给交易工作区，放到「持仓/委托」下方；
 * 未打开时图表区域保持原样直接铺在主区。
 */
function TradingAreaWrap({ oms, onClose, favoritesPanel, onPickWatchKey,
  onSelectChartSymbol, chartSymbol, children }: {
  oms: boolean;
  onClose: () => void;
  favoritesPanel?: (onSelect: (key: string, symbol: string) => void) => React.ReactNode;
  onPickWatchKey: (key: string) => void;
  onSelectChartSymbol?: (symbol: string) => void;
  chartSymbol?: string;
  children: React.ReactNode;
}) {
  if (!oms) return <>{children}</>;
  return (
    <div className="oms-workspace">
      <OmsTradingDock onClose={onClose} favoritesPanel={favoritesPanel}
        onPickWatchKey={onPickWatchKey} onSelectChartSymbol={onSelectChartSymbol}
        chartSymbol={chartSymbol}>
        {children}
      </OmsTradingDock>
    </div>
  );
}

export default function App() {
  useRenderCount("App");
  const init = useApp((s) => s.init);
  const meta = useApp((s) => s.meta);
  const turnover = useApp((s) => s.turnover);
  const theme = useApp((s) => s.theme);
  const updown = useApp((s) => s.updown);
  const tradingDockOpen = useApp((s) => s.tradingDockOpen);
  const tradingVenue = useApp((s) => s.tradingVenue);
  const setTradingDockOpen = useApp((s) => s.setTradingDockOpen);
  const omsActive = tradingDockOpen && tradingVenue === "oms";
  // 交易坞打开时，K 线只画当前交易账户的持仓/委托线，避免别的账户（如纸交易）
  // 的挂单变成图上"没有对应订单"的幽灵线。
  const tradingAccount = useTradingAccount();
  const omsAccountId = omsActive ? tradingAccount : undefined;
  const openTradingDock = useApp((s) => s.openTradingDock);
  const tab = useApp((s) => s.tab);
  const setTab = useApp((s) => s.setTab);
  const selectKey = useApp((s) => s.selectKey);
  // 供根节点 data-selected 用（端到端探针断言"列表高亮是否跟随图表焦点"）
  const selectedKey = useApp((s) => s.selectedKey);
  const manual = useApp((s) => s.manual);
  const alerts = useApp((s) => s.alerts);
  const setAlertOpen = useApp((s) => s.setAlertOpen);
  const setAlertDraft = useApp((s) => s.setAlertDraft);
  const alertEvent = useApp((s) => s.alertEvent);
  const setSettingsOpen = useApp((s) => s.setSettingsOpen);
  const [healthOpen, setHealthOpen] = useState(false);
  const watchKeys = useApp((s) => s.watchKeys);
  const hiddenSymbols = useHiddenSymbols();
  // 动态标的删除后，清掉浏览器里残留的旧删除标记。
  useEffect(() => {
    if (!meta) return;
    pruneHidden(new Set(Object.values(meta.items).map((item) => item.symbol)));
  }, [meta]);
  const tradfiKeys = useMemo(
    () => (meta ? TRADFI_KEYS.filter((k) => meta.items[k] && !hiddenSymbols.has(meta.items[k].symbol)) : TRADFI_KEYS),
    [meta, hiddenSymbols],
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
  const visibleAllSystemKeys = useMemo(() => {
    if (!meta) return allSystemKeys;
    return allSystemKeys.filter((k) => !hiddenSymbols.has(meta.items[k]?.symbol || ""));
  }, [allSystemKeys, hiddenSymbols, meta]);
  const watchSet = useMemo(() => new Set(watchKeys), [watchKeys]);
  const [initialUi] = useState(readUiPrefs);
  const [initialWorkspace] = useState(readWorkspace);
  const [mode, setMode] = useState<WorkspaceMode>(initialWorkspace.mode);
  const [sidebarWidth, setSidebarWidth] = useState(initialWorkspace.sidebarWidth);
  const [newsHeight, setNewsHeight] = useState(initialWorkspace.newsHeight);
  const [newsOpen, setNewsOpen] = useState(false);
  const [dockHeight, setDockHeight] = useState(initialWorkspace.dockHeight);
  const [heatWidth, setHeatWidth] = useState(initialWorkspace.heatWidth);
  const [heatShowAllToken, setHeatShowAllToken] = useState(0);
  const [researchLayout, setResearchLayout] = useState(readResearchLayout);
  const [newsLocate, setNewsLocate] = useState<{ ts: number; token: number } | null>(null);
  const [query, setQuery] = useState("");
  /** 市场胶囊的过滤焦点；`solo` 为 true 时持久化（Alt+点击）。 */
  const [marketFocus, setMarketFocus] = useState<MarketFocus | null>(() => readMarketFocusPrefs().focus);
  const [flagFilter, setFlagFilter] = useState<FlagId | null>(null);
  const flags = useFlags();
  /** 胶囊定位请求：`nonce` 自增即触发 `GroupedList` 滚到该市场第一行。 */
  const [scrollReq, setScrollReq] = useState<{ bucket: MarketBucket; nonce: number } | null>(null);
  const scrollNonceRef = useRef(0);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [chartKeys, setChartKeys] = useState<string[]>(initialUi.chartKeys);
  const [activeChart, setActiveChart] = useState(initialUi.activeChart);
  const [slotPeriods, setSlotPeriods] = useState(initialUi.slotPeriods);
  // 加载时纠偏：`singleChart` 只是"分析模式强制单图"的临时位。
  // 旧版本切换模式时没复位，会把 true 持久化进 workspace，导致
  // chartLayout="4" 却只挂一张图（另外三张等于空白）。
  const [singleChart, setSingleChart] = useState(
    initialWorkspace.singleChart && initialWorkspace.chartLayout === "1",
  );
  // 这两个是"派生状态"，被多处 effect/回调依赖，必须早于它们声明。
  const analysisMode = mode === "analysis";
  const singleLayout = singleChart || analysisMode;
  const [chartLayout, setChartLayout] = useState<ChartLayout>(initialWorkspace.chartLayout);
  const [crosshairLink, setCrosshairLink] = useState(initialWorkspace.crosshairLink);
  const [focusMode, setFocusMode] = useState(initialWorkspace.focusMode);
  const [cardSize, setCardSize] = useState<CardSize>(initialUi.cardSize);
  const [rowDensity, setRowDensity] = useState<RowDensity>(initialUi.rowDensity);
  const [fontFamily, setFontFamily] = useState<FontFamily>(initialUi.fontFamily);
  const [fontScale, setFontScale] = useState<FontScale>(initialUi.fontScale);
  const [motion, setMotion] = useState<boolean>(initialUi.motion);
  const [voiceNews, setVoiceNews] = useState<boolean>(initialUi.voiceNews);
  const [ttsVoice, setTtsVoice] = useState<string>(initialUi.ttsVoice);
  const [ttsRate, setTtsRate] = useState<string>(initialUi.ttsRate);
  const [groups, setGroups] = useState<GroupConfig>(() => {
    const cfg = readGroups();
    try {
      if (!readFlag(STORAGE_KEYS.subCollapsedMigrated)) {
        writeFlag(STORAGE_KEYS.subCollapsedMigrated);
        const collapsed = new Set(cfg.collapsed);
        for (const primary of PRIMARY_ORDER) {
          for (const sub of primary.subs) collapsed.add(`all:sub:${primary.name}:${sub}`);
        }
        return { ...cfg, collapsed: [...collapsed] };
      }
    } catch { /* ignore */ }
    return cfg;
  });
  const [groupsSynced, setGroupsSynced] = useState(false);
  useEffect(() => {
    let alive = true;
    fetchUiGroups()
      .then(({ config }) => {
        if (!alive) return;
        if (config) setGroups(normalizeGroups(config));
        else void saveUiGroups(groups).catch(() => {});
        setGroupsSynced(true);
      })
      .catch(() => { if (alive) setGroupsSynced(true); });
    return () => { alive = false; };
    // 只在首次挂载时同步；后续由 groups 变更写回。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [allView, setAllView] = useState<"industry" | "concept" | "market" | "custom">(() => {
    const saved = readText(STORAGE_KEYS.allView, "");
    if (saved === "concept" || saved === "market" || saved === "custom") return saved;
    // 旧版本存过 "sector"（主流）；视图已移除，回落到产业，避免老用户白屏。
    return "industry";
  });
  useEffect(() => { writeText(STORAGE_KEYS.allView, allView); }, [allView]);
  // 「收藏」= 星标集合（groups.favorites），与自选 / 分组解耦：
  // 取消星标只从收藏移除，不再连带移出自选或清空分组归属。
  // 排序沿用自选顺序（watchKeys 里靠前的优先），收藏里有但自选里暂缺的追加到末尾。
  const favKeys = useMemo(() => {
    const favorites = groups.favorites;
    if (!favorites || !meta) return [];
    const favLocal = new Set(favorites);
    const ordered = watchKeys.filter((k) => favLocal.has(k) && meta.items[k]);
    const seen = new Set(ordered);
    for (const k of favorites) {
      if (seen.has(k)) continue;
      if (!meta.items[k]) continue;
      seen.add(k);
      ordered.push(k);
    }
    return ordered;
  }, [groups.favorites, watchKeys, meta]);
  const favSet = useMemo(() => new Set(favKeys), [favKeys]);

  // 交易工作区里的「收藏」面板：数据固定取 favKeys，列表沿用侧栏收藏的同一套
  // GroupedList / WatchRow，所以两处长得完全一样。
  const [omsFavQuery, setOmsFavQuery] = useState("");
  const omsFavScrollRef = useRef<HTMLDivElement | null>(null);
  const omsFavKeys = useMemo(() => {
    const q = omsFavQuery.trim().toLowerCase();
    if (!q) return favKeys;
    return favKeys.filter((k) => {
      const item = meta?.items[k];
      return item ? item.symbol.toLowerCase().includes(q) || item.label.toLowerCase().includes(q) : false;
    });
  }, [favKeys, omsFavQuery, meta]);
  const omsFavSections = useMemo<WatchSection[]>(
    () => [{ id: "oms:fav", name: "收藏", keys: omsFavKeys, collapsed: false }],
    [omsFavKeys],
  );

  // 一次性迁移：旧配置没有 favorites 字段时，用「当时未分组（或归默认组）且非 futu」的
  // 自选标的初始化收藏。写回后 favorites 变为数组，不再触发；ref 防止本轮重复执行。
  const favMigratedRef = useRef(false);
  useEffect(() => {
    if (favMigratedRef.current || !meta || !groupsSynced) return;
    if (groups.favorites !== undefined) {
      favMigratedRef.current = true;
      return;
    }
    const seen = new Set<string>();
    const migrated: string[] = [];
    for (const key of watchKeys) {
      const item = meta.items[key];
      if (!item || item.source === "futu") continue;
      const gid = groups.assignments[key];
      if (gid && gid !== DEFAULT_GROUP) continue;
      if (seen.has(key)) continue;
      seen.add(key);
      migrated.push(key);
    }
    favMigratedRef.current = true;
    setGroups((prev) => (prev.favorites === undefined ? { ...prev, favorites: migrated } : prev));
  }, [meta, groupsSynced, groups, watchKeys]);
  const [coinInfo, setCoinInfo] = useState<Record<string, { name?: string; mcap?: number; rank?: number; vol24?: number }>>({});
  const [notes, setNotes] = useState<Record<string, string>>(
    () => readJson<Record<string, string>>(STORAGE_KEYS.notes, {}),
  );
  const [groupOpen, setGroupOpen] = useState(false);
  const [scannerOpen, setScannerOpen] = useState(false);
  const [calendarOpen, setCalendarOpen] = useState(false);
  const [dataStudioOpen, setDataStudioOpen] = useState(false);
  const [tradfiCollapsed, setTradfiCollapsed] = useState<Set<string>>(() => {
    const raw = readJson<unknown>(STORAGE_KEYS.tradfiCollapsed, []);
    return new Set(Array.isArray(raw) ? raw.filter((x): x is string => typeof x === "string") : []);
  });
  const [deleting, setDeleting] = useState(false);
  const [deleteResult, setDeleteResult] = useState("");
  const [bulkMode, setBulkMode] = useState(false);
  const [selectedCards, setSelectedCards] = useState<Set<string>>(new Set());
  const [bulkGroup, setBulkGroup] = useState(DEFAULT_GROUP);
  /** 收藏页附加行情（合约溢价 + 正股盘前/盘后），只在收藏页轮询。 */
  const [usExtra, setUsExtra] = useState<Record<string, UsExtra>>({});
  const [toasts, setToasts] = useState<{ alert: Alert; value: number }[]>([]);
  const activeChartRef = useRef(activeChart);
  const paletteOpenRef = useRef(paletteOpen);
  const watchScrollRef = useRef<HTMLDivElement | null>(null);
  const filterRef = useRef<HTMLInputElement | null>(null);
  useEffect(() => { activeChartRef.current = activeChart; }, [activeChart]);
  useEffect(() => { paletteOpenRef.current = paletteOpen; }, [paletteOpen]);

  // 命令面板打开即冻结行情（applySnapshot 只留最新一帧），关闭时补上最新一帧。
  // 冻结/恢复都放在这里而不是面板内部：面板异常卸载也不会忘记恢复。
  useEffect(() => {
    useApp.getState().setSnapshotPaused(paletteOpen);
    return () => {
      if (paletteOpen) useApp.getState().setSnapshotPaused(false);
    };
  }, [paletteOpen]);

  // 交易通知：应用启动即订阅，交易面板关着也要能收到成交/撤单/被拒。
  useEffect(() => startTradeNotifications(), []);

  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  useEffect(() => { document.documentElement.dataset.updown = updown; }, [updown]);
  useEffect(() => {
    const timer = window.setTimeout(() => {
      writeWorkspace({ version: 1, mode, sidebarWidth, newsHeight, dockHeight, heatWidth,
        singleChart, chartLayout, crosshairLink, focusMode });
    }, 180);
    return () => window.clearTimeout(timer);
  }, [mode, sidebarWidth, newsHeight, dockHeight, heatWidth, singleChart, chartLayout,
      crosshairLink, focusMode]);
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      // ⌘K / Ctrl+K 必须在 INPUT 早退分支之前处理，否则在过滤框里按不出来。
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen((open) => !open);
        return;
      }
      // 面板打开时其余快捷键交给面板自己处理（↑↓ / ↵ / ⇧↵ / ⇥ / Esc）。
      if (paletteOpenRef.current) return;
      if (event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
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
        // Esc 只清过滤词，不清 marketFocus——市场过滤的清除入口是 chip。
        setQuery("");
        setFocusMode(false);
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, []);
  const resize = (kind: "sidebar" | "news" | "dock") => (event: React.PointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const startX = event.clientX;
    const startY = event.clientY;
    const startSidebar = sidebarWidth;
    const startNews = newsHeight;
    const startDock = dockHeight;
    const move = (e: PointerEvent) => {
      if (kind === "sidebar") {
        // 侧栏现在在右侧：向左拖（dx<0）变宽，所以符号取反。
        setSidebarWidth(Math.max(320, Math.min(600, startSidebar - (e.clientX - startX))));
      } else if (kind === "news") {
        setNewsHeight(Math.max(140, Math.min(620, startNews - (e.clientY - startY))));
      } else {
        setDockHeight(Math.max(DOCK_MIN, Math.min(DOCK_MAX, startDock - (e.clientY - startY))));
      }
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up, { once: true });
  };
  const resizeHeat = (event: React.PointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const startX = event.clientX;
    const start = heatWidth;
    const move = (e: PointerEvent) => setHeatWidth(Math.max(200, Math.min(600, start + (e.clientX - startX))));
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up, { once: true });
  };
  useEffect(() => init(), [init]);
  useEffect(() => { writeJson(STORAGE_KEYS.notes, notes); }, [notes]);
  useEffect(() => { writeJson(STORAGE_KEYS.tradfiCollapsed, [...tradfiCollapsed]); }, [tradfiCollapsed]);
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
    writeUiPrefs({ chartKeys, slotPeriods, activeChart, tab, cardSize, rowDensity, fontFamily, fontScale, motion, voiceNews, ttsVoice, ttsRate });
  }, [chartKeys, slotPeriods, activeChart, tab, cardSize, rowDensity, fontFamily, fontScale, motion, voiceNews, ttsVoice, ttsRate]);
  useEffect(() => {
    document.documentElement.dataset.font = fontFamily;
    document.documentElement.style.setProperty("--font-scale", String(fontScale));
    window.dispatchEvent(new Event("tboard-font"));
  }, [fontFamily, fontScale]);
  useEffect(() => {
    document.documentElement.dataset.motion = motion ? "on" : "off";
  }, [motion]);
  useEffect(() => {
    writeGroups(groups);
    if (!groupsSynced) return;
    const timer = window.setTimeout(() => { void saveUiGroups(groups).catch(() => {}); }, 350);
    return () => window.clearTimeout(timer);
  }, [groups, groupsSynced]);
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

  // 布局变窄（四图→双图/单图、进 OMS）时，焦点可能落在**已隐藏**的槽位上：
  // 用户会看到"两张可见图都不是激活态"，列表高亮也指向看不见的图。
  useEffect(() => {
    const visible = omsActive ? 1 : LAYOUT_SLOTS[chartLayout];
    const next = clampActiveIndex(activeChart, visible, singleLayout);
    if (next !== null) setActiveChart(next);
  }, [chartLayout, singleLayout, omsActive, activeChart]);

  useEffect(() => {
    if (!alertEvent) return;
    const { alert, event } = alertEvent;
    const value = Number(event.value);
    setToasts((list) => [{ alert, value }, ...list.filter((t) => t.alert.id !== alert.id)].slice(0, 4));
    playAlertSound();
    try {
      if ("Notification" in window && Notification.permission === "granted") {
        new Notification(`FINPULSE 提醒 · ${alert.symbol}`, {
          body: alert.kind === "price"
            ? `${alert.dir === "above" ? "≥" : "≤"} ${fmtPrice(alert.threshold)}，现价 ${fmtPrice(value)}`
            : `${alert.windowMin} 分钟${alert.dir === "above" ? "涨幅 ≥" : "跌幅 ≤"} ${alert.threshold}%，当前 ${fmtPct(value)}`,
        });
      }
    } catch { /* ignore */ }
  }, [alertEvent]);

  const chartItems = chartKeys.map((k) => (k && meta ? meta.items[k] : undefined));
  useEffect(() => { setNewsLocate(null); }, [chartItems[activeChart]?.key]);
  // 收藏页只展示星标集合（favKeys）：手动排序时沿用自选顺序，默认按自选先后排列。
  const sourceKeys = tab === "watch"
    ? (manual ? sortedWatchKeys(useApp.getState()).filter((k) => favSet.has(k)) : favKeys)
    : tab === "all" ? visibleAllSystemKeys
    : tradfiKeys;
  const filtered = useMemo(() => {
    let keys = sourceKeys;
    // 先按市场过滤，再按过滤词——两个条件叠加生效，chip 是市场过滤的唯一清除入口。
    if (marketFocus && meta) {
      const bucket = marketFocus.market;
      keys = keys.filter((k) => {
        const it = meta.items[k];
        return it ? bucketOf(it) === bucket : false;
      });
    }
    if (flagFilter && tab === "watch") {
      keys = keys.filter((k) => flags[k] === flagFilter);
    }
    if (query.trim()) {
      const q = query.trim().toLowerCase();
      keys = keys.filter((k) => {
        const it = meta?.items[k];
        return it && (it.symbol.toLowerCase().includes(q) || it.label.toLowerCase().includes(q));
      });
    }
    return keys;
  }, [sourceKeys, query, tab, manual, meta, turnover, marketFocus, flagFilter, flags]);

  const fillWatch = tab === "watch" && !query.trim() && !groups.groupView;
  const cardMax = fillWatch ? Number.POSITIVE_INFINITY : CARD_MAX[cardSize];
  // 收藏页里需要附加行情的标的：tradifi 合约（相对正股涨跌幅）+ 美股正股（扩展时段）。
  // 交易工作区右下的收藏面板也走同一份附加行情，否则同一只合约在两处的 chip 会不一致。
  const watchUsKeys = useMemo(() => {
    const specs: UsExtraKeySpec[] = [];
    const favVisible = tab === "watch" || omsActive;
    const favSource = omsActive ? omsFavKeys : filtered;
    if (favVisible && meta) {
      for (const key of favSource) {
        const item = meta.items[key];
        if (!item) continue;
        if (item.source === "binance_tradifi") specs.push({ key, kind: "contract" });
        else if (item.source === "global_stock" && item.market === "us") specs.push({ key, kind: "stock" });
      }
    }
    specs.sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
    const all = specs.map((spec) => spec.key);
    const premiumKeys = specs.filter((spec) => spec.kind === "contract").map((spec) => spec.key);
    return {
      specs, all, premiumKeys,
      signature: all.join(","),
      premiumSignature: premiumKeys.join(","),
    };
  }, [tab, omsActive, omsFavKeys, filtered, meta]);
  useEffect(() => {
    if (!(tab === "watch" || omsActive) || !watchUsKeys.signature) return;
    let alive = true;
    let timer = 0;
    const controller = new AbortController();
    const keys = watchUsKeys.all;
    const specs = watchUsKeys.specs;
    const premiumKeys = watchUsKeys.premiumKeys;
    const post = async <T,>(url: string, body: unknown): Promise<T | null> => {
      try {
        const response = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
          signal: controller.signal,
        });
        if (!response.ok) return null;
        return (await response.json()) as T;
      } catch {
        return null;
      }
    };
    const load = async () => {
      const [premiumData, extendedData] = await Promise.all([
        premiumKeys.length ? post<PremiumResponse>("/api/premium-batch", { keys: premiumKeys }) : Promise.resolve(null),
        post<ExtendedResponse>("/api/extended-batch", { keys }),
      ]);
      if (!alive) return;
      setUsExtra((prev) => mergeUsExtra(prev, {
        keys: specs,
        premiumData,
        extendedData,
        // 后端把「最近一次扩展时段」放在同一响应里；休市时用它兜底。
        lastData: extendedData,
        now: Date.now(),
      }));
      if (alive) timer = window.setTimeout(load, 15000);
    };
    void load();
    return () => {
      alive = false;
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [tab, omsActive, watchUsKeys.signature, watchUsKeys.premiumSignature]);
  const pinned = useMemo(() => new Set(groups.pinned), [groups.pinned]);
  useEffect(() => { setPinnedKeys(pinned); }, [pinned]);
  const collapsed = useMemo(() => new Set(groups.collapsed), [groups.collapsed]);
  const sections = useMemo<WatchSection[]>(() => {
    if (tab === "watch") {
      // 收藏页平铺显示全部自选（不含 futu），自定义分组不在此拆段。
      return [{ id: "fav", name: "收藏", keys: filtered, collapsed: false }];
    }
    if (tab !== "all" || !meta) return [];
    // 同一市场内先正股、后合约/永续，再按成交额排序；避免正股和合约完全按成交额乱序混排。
    const typeRank = (key: string) => {
      const item = meta.items[key];
      if (!item) return 9;
      if (item.source === "global_stock" || item.source === "cn_stock") return 0;
      if (item.source === "binance_tradifi") return 1;
      return 2;
    };
    const sortByTurnover = (keys: string[]) => [...keys].sort(
      (a, b) => typeRank(a) - typeRank(b) || Number(turnover[b] ?? -1) - Number(turnover[a] ?? -1),
    );
    const itemFor = (key: string) => meta.items[key];
    // 动态搜索加入的股票可能不在分类表里，按 item.market 兜底，避免落入“欧洲及其他”。
    const marketBucket = (item: { symbol: string; source: string; market: string }) => {
      const classified = marketOf(item.symbol);
      if (classified !== "OTHER") return classified;
      if (item.source === "cn_stock" || item.market === "cn") return "CN";
      if (item.source === "global_stock") return item.market === "hk" ? "HK" : "US";
      if (item.market === "crypto") return "CRYPTO";
      return classified;
    };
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
      const conceptSections: WatchSection[] = CONCEPT_ORDER.map((tag) => {
        const id = `all:concept:${tag}`;
        const keys = filtered.filter((k) => {
          const item = itemFor(k);
          return item ? tagsOf(item.symbol).includes(tag) : false;
        });
        return { id, name: tag, keys: sortByTurnover(keys), collapsed: collapsed.has(id) };
      }).filter((s) => s.keys.length > 0);
      // 兜底：没有概念标签的标的原本会从视图里消失，集中放进「未归类」。
      const untaggedId = "all:concept:__untagged";
      const untaggedKeys = filtered.filter((k) => {
        const item = itemFor(k);
        return item ? tagsOf(item.symbol).length === 0 : false;
      });
      if (untaggedKeys.length > 0) {
        conceptSections.push({
          id: untaggedId,
          name: "未归类",
          keys: sortByTurnover(untaggedKeys),
          collapsed: collapsed.has(untaggedId),
          tip: "没有概念标签的标的集中在这里",
        });
      }
      return conceptSections;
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
        const keys = sortByTurnover(filtered.filter((k) => {
          if (ipoSet.has(k)) return false;
          const item = itemFor(k);
          return item ? marketBucket(item) === market : false;
        }));
        // 同一市场内再分「正股 / 合约」两段，避免两类标的按成交额混排。
        const stockKeys = keys.filter((k) => typeRank(k) === 0);
        const contractKeys = keys.filter((k) => typeRank(k) !== 0);
        const subsections = stockKeys.length && contractKeys.length ? [
          { id: `${id}:stock`, name: "正股", keys: stockKeys, collapsed: false },
          { id: `${id}:contract`, name: "合约 / 永续", keys: contractKeys, collapsed: false },
        ] : undefined;
        return {
          id,
          name: marketLabel(market),
          keys,
          collapsed: collapsed.has(id),
          subsections,
        };
      }).filter((s) => s.keys.length > 0);
      return [...ipoSection, ...marketSections];
    }
    // 产业分类：一级分组 + 默认折叠的二级赛道。
    const primarySections: WatchSection[] = PRIMARY_ORDER.map((primary) => {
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
    // 兜底：primaryOf 未命中 PRIMARY_ORDER 的标的（如 EVAA / ZEC）不能凭空消失。
    const primaryNames = new Set(PRIMARY_ORDER.map((primary) => primary.name));
    const otherId = "all:primary:__other";
    const otherKeys = filtered.filter((k) => {
      const item = itemFor(k);
      return item ? !primaryNames.has(primaryOf(item.symbol)) : false;
    });
    if (otherKeys.length > 0) {
      primarySections.push({
        id: otherId,
        name: "未分类",
        keys: sortByTurnover(otherKeys),
        collapsed: collapsed.has(otherId),
        tip: "没有命中任何产业分类的标的集中在这里",
      });
    }
    return primarySections;
  }, [tab, filtered, meta, turnover, collapsed, groups, allView]);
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

  // 星标 = 是否在「收藏」（groups.favorites）中，与自选 / 分组解耦：
  // 加入时若标的还不在自选，先补进自选（动态标的必须有订阅才存在），再写入收藏；
  // 取消时只从收藏移除，不动自选、不动分组归属。
  const toggleFav = useCallback(async (key: string) => {
    const favorites = groups.favorites ?? [];
    if (!favorites.includes(key)) {
      const state = useApp.getState();
      if (!state.watchKeys.includes(key)) {
        try {
          await addWatchRef(key);
        } catch {
          return;
        }
        await state.reloadWatchlist();
      }
      setGroups((prev) => {
        const cur = prev.favorites ?? [];
        if (cur.includes(key)) return prev;
        return { ...prev, favorites: [...cur, key] };
      });
      return;
    }
    setGroups((prev) => ({
      ...prev,
      favorites: (prev.favorites ?? []).filter((k) => k !== key),
    }));
  }, [groups.favorites]);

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
    if (sameInstrument(useApp.getState().selectedKey, key)) selectKey(null);
  }, [selectKey]);

  const deleteFromAll = useCallback(async (key: string) => {
    const item = meta?.items[key];
    const symbol = item?.symbol || key;
    const label = item?.label || symbol;
    const watchKey = watchKeys.find((k) => meta?.items[k]?.symbol === symbol);
    if (!window.confirm(`删除「${label}」？将从自选和「全部」移除。`)) return;
    if (watchKey) {
      try {
        await removeWatchlist(watchKey);
      } catch {
        return;
      }
      await useApp.getState().reloadWatchlist();
      if (useApp.getState().selectedKey === watchKey) selectKey(null);
      // 清掉分组/置顶里的残留引用，避免删完后出现空分组或悬空 key。
      setGroups((prev) => {
        const assignments = { ...prev.assignments };
        delete assignments[key];
        if (watchKey !== key) delete assignments[watchKey];
        const favorites = prev.favorites
          ? prev.favorites.filter((k) => k !== key && k !== watchKey)
          : prev.favorites;
        return { ...prev, assignments, pinned: prev.pinned.filter((k) => k !== key && k !== watchKey), favorites };
      });
      // 动态股票/合约在后端已被真正删除；只有内置配置项仍需过滤。
      if (!useApp.getState().meta?.items[key]) return;
    }
    hideSymbol(symbol);
  }, [meta, watchKeys, selectKey]);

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
    // 决策逻辑抽到 chartLinkage.ts（纯函数 + 单测）：已有可见图则聚焦，
    // 否则替换焦点图。否则四图会出现两个一样的标的。
    const target = resolveCardTarget({
      chartKeys,
      activeIndex: activeChartRef.current,
      key,
      slotCount: omsActive ? 1 : LAYOUT_SLOTS[chartLayout],
      singleLayout,
    });
    selectKey(key);
    if (target.kind === "focus") {
      setActiveChart(target.index);
    } else {
      setChartKeys((prev) => prev.map((k, i) => (i === activeChartRef.current ? key : k)));
    }
    // 命令面板的「最近」分组：去重、最多 5 个。
    pushRecentKey(key);
  }, [selectKey, omsActive, chartLayout, singleLayout, chartKeys]);

  /**
   * 只切换主 K 线、不动下单品种（解除联动时用）。
   * 优先按标的代码在元数据里找 key，找不到就什么都不做——宁可不动，
   * 也不能把图表悄悄切到别的品种上。
   */
  const selectChartBySymbol = useCallback((symbol: string) => {
    if (!meta) return;
    const hit = Object.values(meta.items).find(
      (item) => item && item.symbol === symbol && !item.hidden,
    );
    if (hit) openCard(hit.key);
  }, [meta, openCard]);

  // 交易工作区只展示 1 号主图。进入 OMS 时把活动槽收回到 0，
  // 否则点收藏是「载入活动图」，会写进看不见的 2–4 号图，界面毫无反应。
  useEffect(() => {
    if (omsActive && activeChart > 0) setActiveChart(0);
  }, [omsActive, activeChart]);

  /**
   * 交易工作区右下角的「收藏」面板。
   *
   * 刻意复用侧栏收藏的同一条渲染链路（GroupedList / WatchRow + favKeys），
   * 因此卡片/行的样式、列宽、封板色、备注、星标操作与未打开交易时完全一致；
   * 差别只有：固定展示收藏（不带「全部/合约」页签），并多一个自身过滤框。
   */
  const renderFavoritesPanel = (onSelect: (key: string, symbol: string) => void) => (
    <aside className="watch-side om-fav-panel" aria-label="收藏面板">
      <div className="watch-head">
        <div className="watch-tabs" role="group" aria-label="收藏">
          <button className="on" aria-pressed="true">收藏</button>
        </div>
        <span className="om-fav-count">{omsFavKeys.length} 个收藏</span>
      </div>
      <div className="watch-filter">
        <ListFilter size={14} aria-hidden="true" />
        <input type="search" aria-label="过滤收藏" placeholder="过滤收藏" value={omsFavQuery}
          onChange={(event) => setOmsFavQuery(event.target.value)}
          onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); setOmsFavQuery(""); } }} />
        {omsFavQuery && <button aria-label="清除收藏过滤" onClick={() => setOmsFavQuery("")}><X size={13} /></button>}
      </div>
      <div className="watch-scroll favorites" ref={omsFavScrollRef}>
        {omsFavKeys.length === 0 ? (
          omsFavQuery.trim() ? (
            <EmptyState
              title="没有匹配的标的"
              hint={`收藏里没有包含「${omsFavQuery.trim()}」的代码或名称`}
              action={{ label: "清空过滤", onClick: () => setOmsFavQuery("") }}
            />
          ) : (
            <EmptyState
              title="还没有收藏"
              hint="在「全部」里点星标即可加入收藏；收藏与自选、分组互不影响"
            />
          )
        ) : (
          <GroupedList
            sections={omsFavSections}
            pinned={pinned}
            scrollRef={omsFavScrollRef}
            selected={selectedCards}
            selectMode={false}
            watchSet={watchSet}
            favSet={favSet}
            notes={notes}
            usExtra={usExtra}
            hideSectionHeaders
            onToggleFav={toggleFav}
            onEditNote={editNote}
            onToggleSelect={toggleSelect}
            onToggleCollapse={toggleCollapse}
            onOpen={(key) => {
              const item = meta?.items[key];
              if (item) onSelect(key, item.symbol);
            }}
            onRemove={remove}
            onReorder={reorder}
            motion={motion}
          />
        )}
      </div>
    </aside>
  );

  const persistResearchLayout = (next: { infoRatio: number; height: number }) => {
    setResearchLayout(next);
    writeJson(RESEARCH_LAYOUT_KEY, next);
  };
  const resizeResearchHeight = (event: React.PointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const startY = event.clientY;
    const startHeight = researchLayout.height;
    const parent = event.currentTarget.parentElement as HTMLElement | null;
    const maxHeight = Math.max(260, (parent?.clientHeight || 800) - 260);
    const move = (e: PointerEvent) => {
      const next = Math.max(240, Math.min(maxHeight, startHeight - (e.clientY - startY)));
      setResearchLayout((prev) => ({ ...prev, height: next }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setResearchLayout((prev) => {
        writeJson(RESEARCH_LAYOUT_KEY, prev);
        return prev;
      });
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up, { once: true });
  };
  const resizeResearchInfo = (event: React.PointerEvent<HTMLDivElement>) => {
    event.preventDefault();
    const parent = event.currentTarget.parentElement as HTMLElement | null;
    if (!parent) return;
    const rect = parent.getBoundingClientRect();
    const minInfo = 240;
    const minNews = 320;
    const move = (e: PointerEvent) => {
      const infoPx = Math.max(minInfo, Math.min(rect.width - minNews - 4, e.clientX - rect.left));
      setResearchLayout((prev) => ({
        ...prev,
        infoRatio: Math.max(0.12, Math.min(0.86, infoPx / Math.max(1, rect.width))),
      }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      setResearchLayout((prev) => {
        writeJson(RESEARCH_LAYOUT_KEY, prev);
        return prev;
      });
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up, { once: true });
  };
  const resetResearchLayout = useCallback(() => {
    persistResearchLayout(DEFAULT_RESEARCH_LAYOUT);
    setHeatWidth(initialWorkspace.heatWidth);
  }, [initialWorkspace.heatWidth]);

  const openHeatInstrument = useCallback((key: string) => {
    openCard(key);
    setSlotPeriods((prev) => prev.map((value, index) => index === activeChart ? "1d" : value));
    setHeatShowAllToken((value) => value + 1);
  }, [openCard, activeChart]);

  /**
   * 市场胶囊：普通点击 = 会话内过滤；Alt+点击 = 只保留该市场并持久化。
   *
   * - 点击会切到「全部」（否则过滤落在「收藏」里容易迷路），但**不改 `allView`**，
   *   定位靠 `GroupedList` 的谓词滚动；
   * - 再点同一个胶囊（同样的 solo 状态）= 取消过滤；
   * - `solo: false` 不落盘，`solo: true` 写 `uxPrefs`（下次启动仍只保留该市场）。
   */
  const handleMarketFocus = useCallback((market: RibbonMarket, solo: boolean) => {
    const same = marketFocus != null && marketFocus.market === market && marketFocus.solo === solo;
    const next: MarketFocus | null = same ? null : { market, solo };
    setMarketFocus(next);
    writeMarketFocusPrefs(next && next.solo ? next : null);
    if (next) {
      scrollNonceRef.current += 1;
      setScrollReq({ bucket: next.market, nonce: scrollNonceRef.current });
      setTab("all");
    }
  }, [marketFocus, setTab]);

  const clearMarketFocus = useCallback(() => {
    writeMarketFocusPrefs(null);
    setMarketFocus(null);
  }, []);

  /** 面板里 ↵ / 点击行：加载到当前激活槽位，`single` 时顺带切成单图。 */
  const pickFromPalette = useCallback((key: string, opts?: { single?: boolean }) => {
    openCard(key);
    if (opts?.single) setSingleChart(true);
    setPaletteOpen(false);
  }, [openCard]);

  const runPaletteAction = useCallback((id: PaletteActionId) => {
    setPaletteOpen(false);
    switch (id) {
      case "scanner":
        setScannerOpen(true);
        break;
      case "alerts":
        useApp.getState().setAlertsOpen(true);
        break;
      case "settings":
        setSettingsOpen(true);
        break;
      case "layout":
        setSingleChart(!(singleChart || mode === "analysis"));
        if (mode === "analysis") setMode("monitor");
        break;
      case "theme":
        useApp.getState().setTheme(useApp.getState().theme === "light" ? readLastDark() : "light");
        break;
      default:
        break;
    }
  }, [mode, singleChart, setSettingsOpen]);

  const cycleChartSlot = useCallback(() => {
    setActiveChart((index) => (index + 1) % 4);
  }, []);

  // 顶部周期 = 四图联动；图内周期条 = 只改当前图。两者互不干扰。
  const changeInterval = (value: string) => {
    setSlotPeriods(Array(4).fill(value));
  };
  const changeChartInterval = (index: number, value: string) => {
    setSlotPeriods(prev => prev.map((v, i) => i === index ? value : v));
  };

  // 「监控/分析」描述工作语境，「四图/单图/专注」描述布局。
  // 分析语境固定为单图并展示判读辅助条；切回四图时自动回到监控，避免两个控件语义冲突。
  // 顶部周期是四图联动：四图一致时高亮；图内单独改过则不高亮，点任一周期重新统一。
  const linkedPeriod = new Set(slotPeriods).size === 1 ? slotPeriods[0] : null;
  // 进分析前的布局：退出分析要还回去，否则"分析强制单图"会污染监控的布局。
  const layoutBeforeAnalysis = useRef<ChartLayout | null>(null);
  const changeMode = (next: WorkspaceMode) => {
    if (next === "analysis") {
      // 分析语境强制单图
      if (mode !== "analysis") layoutBeforeAnalysis.current = chartLayout;
      setSingleChart(true);
    } else if (next === "monitor" && mode === "analysis") {
      // 退出分析：恢复进分析前的布局（原来四图就回四图，原来单图就保持单图）。
      const prev = layoutBeforeAnalysis.current;
      if (prev && prev !== "1") {
        setChartLayout(prev);
        setSingleChart(false);
      } else {
        setSingleChart(false);
      }
      layoutBeforeAnalysis.current = null;
    } else if (next === "monitor" && chartLayout !== "1") {
      // 退出分析时必须把 singleChart 复位：它只是"分析期间强制单图"的临时位，
      // 不清就会带到监控里 —— 表现为点"监控"却只有一张图（网格是 layout-4，
      // 实际只挂一个槽位），另三张等于空白。
      setSingleChart(false);
    }
    setMode(next);
  };
  const changeLayout = (next: "four" | "one") => {
    if (next === "one") {
      setSingleChart(true);
      setChartLayout("1");
    } else {
      setSingleChart(false);
      setChartLayout("4");
      if (analysisMode) setMode("monitor");
    }
  };
  /** 选布局预设：单图同时置位 singleChart（分析模式仍强制单图）。 */
  const applyLayout = (next: ChartLayout) => {
    setChartLayout(next);
    setSingleChart(next === "1");
    if (next !== "1" && analysisMode) setMode("monitor");
  };
  /** 命名布局预设 + 自定义恢复。不删除用户当前的四图标的，只重置工作区尺寸。 */
  const resetWorkspace = useCallback(() => {
    setMode("monitor");
    setChartLayout("4");
    setSingleChart(false);
    setCrosshairLink(false);
    setFocusMode(false);
    setSidebarWidth(440);
    setNewsHeight(260);
    setDockHeight(480);
    setHeatWidth(240);
  }, []);

  // data-selected：当前选中标的。端到端探针用它断言"列表高亮是否跟随图表焦点"，
  // 不必去翻 React 内部状态。
  return (
    <div
      className={`app ${focusMode ? "focus-mode" : ""}`}
      data-selected={selectedKey ?? ""}
      data-density={rowDensity}
    >
      <Header onMarketFocus={handleMarketFocus} marketFocus={marketFocus}
        tools={<>
          <SearchBox onPick={() => setQuery("")} />
          <button className="command-launch" aria-label="打开命令面板" title="命令面板（Ctrl / ⌘ + K）" onClick={() => setPaletteOpen(true)}><Command size={14} /><span>命令</span></button>
          <Menu trigger={<Button size="xs">更多</Button>} entries={[
            { id: "scanner", label: "扫描器", icon: <Radar size={13} />, onSelect: () => setScannerOpen(true) },
            { id: "calendar", label: "Google 日历", icon: <CalendarDays size={13} />, onSelect: () => setCalendarOpen(true) },
            { id: "studio", label: "数据表", icon: <Table2 size={13} />, onSelect: () => setDataStudioOpen(true) },
            { type: "separator", id: "tools-sep" },
            { id: "settings", label: "设置", icon: <Settings size={13} />, onSelect: () => setSettingsOpen(true) },
          ]} />
        </>} />
      <div className="page">
        <div className="toolbar">
          <div className="chart-controls">
            <span data-tip="监控：自由选择四图/单图；分析：单图 + 判读辅助">
              <Segmented aria-label="工作模式" className="workspace-mode" value={mode}
                onValueChange={(value) => changeMode(value as WorkspaceMode)}
                items={[
                  { value: "monitor", label: <><PanelsTopLeft size={14} />监控</> },
                  { value: "analysis", label: <><ChartNoAxesCombined size={14} />分析</> },
                  { value: "heatmap", label: <><LayoutGrid size={14} />热力</> },
                ]} />
            </span>
            <span data-tip="布局预设：单图 / 左右双图 / 上下双图 / 三图 / 四图；少挂的图不取数">
              <Segmented aria-label="多图布局" className="layout-presets" value={omsActive ? null : chartLayout}
                onValueChange={(value) => applyLayout(value as ChartLayout)}
                items={CHART_LAYOUTS.map((value) => ({
                  value,
                  label: value === "1" ? "1" : value === "2h" ? "2∥" : value === "2v" ? "2=" : value,
                  title: value === "1" ? "单图" : value === "2h" ? "双图·左右"
                    : value === "2v" ? "双图·上下" : value === "3" ? "三图（左大右二）" : "四图",
                }))} />
            </span>
            <button
              className={crosshairLink ? "on" : ""}
              aria-pressed={crosshairLink}
              data-tip={crosshairLink
                ? "十字光标已跨图联动：在一张图移动光标，其他图同步同一时间/价位；点此关闭"
                : "十字光标跨图联动（可选）：打开后多图对齐同一时间点看盘"}
              onClick={() => setCrosshairLink((v) => !v)}
            ><Crosshair size={13} />联动</button>
            <span data-tip="四图联动：点一下四张图一起切；图内周期条只改当前图">
              <Segmented aria-label="四图联动周期" className="toolbar-periods" value={linkedPeriod}
                onValueChange={(value) => changeInterval(value)}
                items={QUICK_INTERVALS.map((iv) => ({ value: iv, label: INTERVAL_LABEL[iv] || iv }))} />
            </span>
            <Menu trigger={<Button size="xs">布局</Button>} entries={[
              { id: "monitor4", label: "四图监控", onSelect: () => { changeMode("monitor"); applyLayout("4"); } },
              { id: "single", label: "单图", onSelect: () => applyLayout("1") },
              { id: "analysis", label: "研究 / 分析", onSelect: () => changeMode("analysis") },
              { id: "heatmap", label: "热力总览", onSelect: () => changeMode("heatmap") },
              { type: "separator", id: "sep" },
              { id: "reset", label: "恢复默认布局", onSelect: resetWorkspace },
            ]} />
            <button aria-pressed={focusMode} onClick={() => setFocusMode(!focusMode)} data-tip="隐藏资讯/时钟/现货条，专注图表（快捷键 F）"><Focus size={14} />专注</button>
          </div>
          <SpotTicker onOpen={openCard} motion={motion} />
        </div>

        <div className={`terminal-layout ${omsActive ? "oms-mode" : ""}`}>
          <TradingAreaWrap oms={omsActive} onClose={() => setTradingDockOpen(false)}
            favoritesPanel={renderFavoritesPanel} onPickWatchKey={openCard}
            onSelectChartSymbol={selectChartBySymbol}
            chartSymbol={chartItems[omsActive ? 0 : activeChart]?.symbol}>
          {mode === "heatmap" ? (
            <div className="heatmap-workspace" style={{ "--heat-width": `${heatWidth}px` } as React.CSSProperties}>
              <Suspense fallback={<div className="heatmap-sidebar-loading">加载板块…</div>}>
                <HeatmapSidebar watchKeys={watchKeys} onPick={openHeatInstrument} onResetLayout={resetResearchLayout} />
              </Suspense>
              <div className="heatmap-side-resizer" onPointerDown={resizeHeat} title="拖动调整板块栏 / K 线宽度" />
              <div className="heatmap-workspace-chart">
                {chartItems[activeChart] ? (
                  <ErrorBoundary scope={chartItems[activeChart]!.symbol} compact>
                    <ChartPanel
                      onZoom={() => setActiveChart(activeChart)}
                      item={chartItems[activeChart]!}
                      alerts={alerts}
                      interval={slotPeriods[activeChart]}
                      onIntervalChange={(value) => changeChartInterval(activeChart, value)}
                      mcap={marketCapFor(chartItems[activeChart]!.key)}
                      note={notes[chartItems[activeChart]!.key]}
                      onEditNote={editNote}
                      onQuickAlert={(p) => quickAlert(chartItems[activeChart]!.key, p)}
                      onQuickTrade={(chartItems[activeChart]!.source === "binance_futures" || chartItems[activeChart]!.source === "binance_spot")
                        ? (side) => openTradingDock(chartItems[activeChart]!.symbol, side)
                        : undefined}
                      slot={activeChart}
                      mode="monitor"
                      omsAccountId={omsAccountId}
                      showAllToken={heatShowAllToken}
                      locateAtMs={newsLocate?.ts}
                      locateToken={newsLocate?.token ?? 0}
                    />
                  </ErrorBoundary>
                ) : <div className="chart-placeholder"><EmptyState icon={<ChartNoAxesCombined size={25} />} title="从左侧板块选择个股" /></div>}
                {chartItems[activeChart] && (
                  <>
                    <div className="research-height-resizer" onPointerDown={resizeResearchHeight} title="拖动调整 K 线与研究面板高度" />
                    <div
                      className="research-bottom"
                      style={{
                        height: `${researchLayout.height}px`,
                        "--info-ratio": researchLayout.infoRatio,
                      } as React.CSSProperties}
                    >
                      <InstrumentDetails item={chartItems[activeChart]!} />
                      <div className="research-info-resizer" onPointerDown={resizeResearchInfo} title="拖动调整个股信息/资讯宽度" />
                      <StockNewsPanel
                        item={chartItems[activeChart]!}
                        onLocate={(ts) => setNewsLocate({ ts, token: Date.now() })}
                      />
                    </div>
                  </>
                )}
              </div>
            </div>
          ) : (
            <div className={`chart-grid layout-${omsActive ? "1" : chartLayout} ${singleLayout ? "single-chart" : ""} ${analysisMode ? "analysis" : ""} ${omsActive ? "oms-two" : ""}`}>
            {chartKeys.map((key, idx) => {
              const item = chartItems[idx];
              // 交易工作区只保留一张主 K 线（第 2–4 张既不挂载也不取数），
              // 分析区全部给主图，便于短线/趋势看盘。
              // 交易模式固定 1 张；否则按布局预设决定挂载几张（多出的不取数）。
              const slotCount = omsActive ? 1 : LAYOUT_SLOTS[chartLayout];
              // 单图语境（singleLayout）或布局只给 1 格时，可见的就是**激活的那一格**。
              // 旧写法叠加了 `idx >= slotCount`：布局="1" 且 activeChart=1 时，
              // 激活格同时命中 is-hidden → 四格全 display:none → 整片空白。
              const slotHidden = omsActive
                ? idx > 0
                : singleLayout || slotCount === 1
                  ? idx !== activeChart
                  : idx >= slotCount;
              return (
                <div
                  key={idx}
                  className={`chart-slot ${activeChart === idx ? "active" : ""} ${slotHidden ? "is-hidden" : ""}`}
                  onClick={() => {
                    setActiveChart(idx);
                    if (key) selectKey(key);
                  }}
                >
                  {analysisMode && activeChart === idx && item && (
                    <div className="analysis-hint" onClick={(event) => event.stopPropagation()}>
                      <span className="analysis-hint-tag">判读</span>
                      <span>{item.label} · {INTERVAL_LABEL[slotPeriods[activeChart]] || slotPeriods[activeChart]} · {marketLabel(item.market)}</span>
                      <span className="dim">独立指标配置</span>
                      <button type="button" onClick={() => {
                        selectKey(item.key);
                        setAlertDraft(null);
                        setAlertOpen(true);
                      }} data-tip="为当前标的设置价格提醒">设提醒</button>
                    </div>
                  )}
                  {slotHidden ? null : item == null ? (
                    <div className="chart-placeholder">
                      <EmptyState icon={<ChartNoAxesCombined size={25} />} title={meta ? "选择图表标的" : "正在加载行情目录"}
                        hint={meta ? undefined : "目录就绪后可选择标的"}
                        action={meta ? { label: "选择标的", onClick: () => { setActiveChart(idx); setPaletteOpen(true); } } : undefined} />
                    </div>
                  ) : (
                    // 单图布局只挂载当前图：此前 3 张隐藏图仍在后台取 5000 根 K 线，
                    // 切一次周期会并发 4 份请求，既拖慢本次加载也占满后端。
                    <ErrorBoundary scope={item.symbol} compact>
                      <ChartPanel
                        onZoom={() => { setActiveChart(idx); changeLayout(singleLayout ? "four" : "one"); }}
                        item={item}
                        alerts={alerts}
                        interval={slotPeriods[idx]}
                        onIntervalChange={(value) => changeChartInterval(idx, value)}
                        mcap={marketCapFor(item.key)}
                        note={notes[item.key]}
                        onEditNote={editNote}
                        onQuickAlert={(p) => quickAlert(item.key, p)}
                        onQuickTrade={(item.source === "binance_futures" || item.source === "binance_spot")
                          ? (side) => openTradingDock(item.symbol, side)
                          : undefined}
                        slot={idx}
                        mode={mode}
                        omsAccountId={omsAccountId}
                        linkCrosshair={crosshairLink && slotCount > 1}
                      />
                    </ErrorBoundary>
                  )}
                </div>
              );
            })}
          </div>
          )}
          </TradingAreaWrap>
          {!omsActive && (
            <>
              <div className="side-resizer" onPointerDown={resize("sidebar")} title="拖动调整侧栏宽度" />

              <aside className="watch-side" style={{ "--watch-width": `${sidebarWidth}px`, "--news-height": `${newsHeight}px`, "--dock-height": `${dockHeight}px` } as React.CSSProperties}>
            <div className="watch-head">
              <div className="watch-tabs" role="group" aria-label="行情列表">
                {PRIMARY_TABS.map(([id, label]) => (
                  <button key={id} aria-pressed={tab === id} className={tab === id ? "on" : ""} onClick={() => setTab(id)}>{label}</button>
                ))}
              </div>
              <div className="slot-switch" role="group" aria-label="目标图表">
                <span>加载到</span>
                {[0, 1, 2, 3].map((idx) => (
                  <button key={idx} aria-label={`加载到图表 ${idx + 1}`} aria-pressed={activeChart === idx} className={activeChart === idx ? "on" : ""} onClick={() => setActiveChart(idx)}>{idx + 1}</button>
                ))}
              </div>
            </div>
            <div className="watch-filter">
              <ListFilter size={14} aria-hidden="true" />
              <input ref={filterRef} type="search" aria-label="过滤当前列表" placeholder="过滤当前列表" value={query}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); setQuery(""); } }} />
              <span className="filter-count">{filtered.length} 个标的</span>
              {query ? <button aria-label="清除列表过滤" onClick={() => { setQuery(""); filterRef.current?.focus(); }}><X size={13} /></button> : <kbd>/</kbd>}
            </div>
            {tab === "all" && (
              <div className="watch-view-actions">
                <button
                  aria-label="折叠全部分组"
                  data-tip="折叠全部分组"
                  onClick={() => setGroups({ ...groups, collapsed: [...new Set([...groups.collapsed, ...sections.map((s) => s.id)])] })}
                ><ChevronsDownUp size={13} /></button>
                <button
                  aria-label="展开全部分组"
                  data-tip="展开全部分组"
                  onClick={() => setGroups({ ...groups, collapsed: groups.collapsed.filter((id) => !id.startsWith("all:")) })}
                ><ChevronsUpDown size={13} /></button>
              </div>
            )}
            {tab === "watch" && (
              <div className="watch-tools">
                <button className={groups.groupView ? "on" : ""} onClick={() => setGroups({ ...groups, groupView: !groups.groupView })} data-tip={groups.groupView ? "切换为平铺卡片" : "切换为列表"}><Layers size={11} /> {groups.groupView ? "列表" : "卡片"}</button>
                <button className={bulkMode ? "on" : ""} onClick={() => setBulkMode((v) => !v)}><ListChecks size={13} />批量</button>
                <button
                  className={newsOpen && !focusMode ? "on" : ""}
                  data-tip={focusMode ? "退出专注并恢复资讯看板" : newsOpen ? "隐藏资讯看板" : "显示资讯看板"}
                  onClick={() => {
                    if (focusMode) setFocusMode(false);
                    setNewsOpen((value) => (focusMode ? true : !value));
                  }}
                ><Newspaper size={13} />{focusMode ? "显示资讯" : newsOpen ? "隐藏资讯" : "显示资讯"}</button>
                <span className="flag-filter" role="group" aria-label="按旗标过滤">
                  <button className={!flagFilter ? "on" : ""} onClick={() => setFlagFilter(null)}>全部</button>
                  {FLAG_COLORS.map((flag) => (
                    <button
                      key={flag.id}
                      className={flagFilter === flag.id ? "on" : ""}
                      style={{ color: flag.color }}
                      title={`只看${flag.label}色旗标`}
                      aria-pressed={flagFilter === flag.id} aria-label={`只看${flag.label}色旗标`}
                      onClick={() => setFlagFilter(flagFilter === flag.id ? null : flag.id)}
                    ><Flag size={12} fill={flagFilter === flag.id ? "currentColor" : "none"} /></button>
                  ))}
                </span>
                {marketFocus && <MarketFocusChip focus={marketFocus} onClear={clearMarketFocus} />}
                <span className="dim">{favKeys.length} 个收藏 · 星标取消收藏</span>
              </div>
            )}
            {tab === "all" && (
              <div className="watch-tools">
                <button className={allView === "custom" ? "on" : ""} onClick={() => setAllView("custom")} data-tip="手动创建的分组；与收藏相互独立，收藏页不拆组（只看「全部」页）">我的分组</button>
                <button className={allView === "industry" ? "on" : ""} onClick={() => setAllView("industry")} data-tip="按 11 个一级产业 + 二级赛道分组（只看「全部」页，不影响收藏）">产业</button>
                <button className={allView === "concept" ? "on" : ""} onClick={() => setAllView("concept")} data-tip="按跨板块概念标签分组，一只标的可属多个概念（只看「全部」页）">概念</button>
                <button className={allView === "market" ? "on" : ""} onClick={() => setAllView("market")} data-tip="按底层资产市场分组：美股 / 港股 / A股 / 加密（只看「全部」页）">市场</button>
                <button onClick={() => setGroupOpen(true)} data-tip="新建、重命名或删除标的分组">管理分组</button>
                <button className={bulkMode ? "on" : ""} onClick={() => setBulkMode((v) => !v)}><ListChecks size={13} />批量</button>
                <button
                  className={newsOpen && !focusMode ? "on" : ""}
                  data-tip={focusMode ? "退出专注并恢复资讯看板" : newsOpen ? "隐藏资讯看板" : "显示资讯看板"}
                  onClick={() => {
                    if (focusMode) setFocusMode(false);
                    setNewsOpen((value) => (focusMode ? true : !value));
                  }}
                ><Newspaper size={13} />{focusMode ? "显示资讯" : newsOpen ? "隐藏资讯" : "显示资讯"}</button>
                {marketFocus && <MarketFocusChip focus={marketFocus} onClear={clearMarketFocus} />}
                <span className="dim">分组只影响本页展示</span>
                <span className="dim">{visibleAllSystemKeys.length} 个标的</span>
              </div>
            )}
            {tab === "tradfi" && (
              <div className="watch-tools">
                <button onClick={() => setTradfiCollapsed(new Set(TRADFI_GROUPS.map((g) => `tradfi:${g.id}`)))}>全部折叠</button>
                <button onClick={() => setTradfiCollapsed(new Set())}>全部展开</button>
                {marketFocus && <MarketFocusChip focus={marketFocus} onClear={clearMarketFocus} />}
                <span className="dim">{TRADFI_GROUPS.length} 个板块 · 双击简介可编辑</span>
              </div>
            )}
            {(tab === "watch" || tab === "all") && bulkMode && (
              <div className="bulk-bar">
                <b>{selectedCards.size} 已选</b>
                {tab === "all" && (
                  <>
                    <select value={bulkGroup} onChange={(e) => setBulkGroup(e.target.value)}>
                      <option value={DEFAULT_GROUP}>收藏（不分组）</option>
                      {groups.groups.filter((g) => g.id !== DEFAULT_GROUP).map((g) => <option key={g.id} value={g.id}>{g.name}</option>)}
                    </select>
                    <button className="mini" disabled={!selectedCards.size} onClick={() => { void moveSelected(); }}>移动到分组</button>
                  </>
                )}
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
            <div className={tab === "watch" ? "watch-scroll favorites" : "watch-scroll"} ref={watchScrollRef}>
              {(tab === "watch" || tab === "all") && filtered.length === 0 ? (
                query.trim() ? (
                  <EmptyState
                    title="没有匹配的标的"
                    hint={`当前列表里没有包含「${query.trim()}」的代码或名称`}
                    action={{ label: "清空过滤", onClick: () => setQuery("") }}
                  />
                ) : tab === "watch" ? (
                  <EmptyState
                    title="还没有收藏"
                    hint="在「全部」里点星标即可加入收藏；收藏与自选、分组互不影响"
                    action={{ label: "去「全部」看看", onClick: () => setTab("all") }}
                  />
                ) : (
                  <EmptyState title="当前没有可展示的标的" hint="币安官方库为空或数据源未就绪" />
                )
              ) : tab === "watch" ? (
                  groups.groupView ? (
                    <GroupedList
                      sections={sections}
                      pinned={pinned}
                      scrollRef={watchScrollRef}
                      scrollToBucket={scrollReq}
                      selected={selectedCards}
                      selectMode={bulkMode}
                      watchSet={watchSet}
                      favSet={favSet}
                      notes={notes}
                      usExtra={usExtra}
                      hideSectionHeaders
                      onToggleFav={toggleFav}
                      onEditNote={editNote}
                      onToggleSelect={toggleSelect}
                      onToggleCollapse={toggleCollapse}
                      onOpen={openCard}
                      onRemove={remove}
                      onReorder={reorder}
                      motion={motion}
                    />
                  ) : (
                    <GroupedGrid
                      sections={[{ id: "all", name: "全部", keys: flatKeys, collapsed: false }]}
                      showHeaders={false}
                      maxSize={cardMax}
                      usExtra={usExtra}
                      pinned={pinned}
                      selected={selectedCards}
                      selectMode={bulkMode}
                      onToggleSelect={toggleSelect}
                      onToggleCollapse={toggleCollapse}
                      onOpen={openCard}
                      onRemove={remove}
                      onReorder={reorder}
                      motion={motion}
                    />
                  )
                ) : tab === "all" ? (
                  allView === "custom" && sections.length === 0 ? (
                    <EmptyState
                      title="还没有自定义分组"
                      hint="分组只在「全部」页生效，和收藏互不影响。可以用上方的「管理分组」新建，或在「批量」里把标的移动到分组。"
                      action={{ label: "管理分组", onClick: () => setGroupOpen(true) }}
                    />
                  ) : (
                  <GroupedList
                    sections={sections}
                    pinned={pinned}
                    scrollRef={watchScrollRef}
                    scrollToBucket={scrollReq}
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
                    onRemove={deleteFromAll}
                    onReorder={reorder}
                    showRemove
                    dragEnabled={false}
                    motion={motion}
                  />
                  )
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
                    onRemove={remove}
                  />
                )}
            </div>
            <SymbolDetails />
            {tradingDockOpen && (
              <>
                <TradingDock activeSymbol={chartItems[activeChart]?.symbol} />
                <div className="dock-resizer" onPointerDown={resize("dock")} title="拖动调整交易面板高度" />
              </>
            )}
            {newsOpen && (
              <>
                <div className="news-resizer" onPointerDown={resize("news")} title="拖动调整资讯高度" />
                <LiveNews />
              </>
            )}
              </aside>
            </>
          )}
        </div>
      </div>

      {scannerOpen && (
        <Suspense fallback={null}>
          <ScannerModal open onClose={() => setScannerOpen(false)} tradfiKeys={tradfiKeys} onPick={openCard} />
        </Suspense>
      )}
      {calendarOpen && (
        <Suspense fallback={null}>
          <CalendarPanel open onClose={() => setCalendarOpen(false)} />
        </Suspense>
      )}
      {paletteOpen && (
        <Suspense fallback={null}>
        <CommandPalette
          activeChart={activeChart}
          slotCount={4}
          onClose={() => setPaletteOpen(false)}
          onPick={pickFromPalette}
          onAction={runPaletteAction}
          onCycleSlot={cycleChartSlot}
        />
        </Suspense>
      )}
      <HealthDashboard />
      <AlertModal />
      <AlertManager />
      <GroupManager open={groupOpen} onClose={() => setGroupOpen(false)} config={groups} keys={watchKeys} setConfig={setGroups} />
      <Suspense fallback={null}>{dataStudioOpen && <DataStudio open onClose={() => setDataStudioOpen(false)} />}</Suspense>
      <SettingsModal cardSize={cardSize} setCardSize={setCardSize} rowDensity={rowDensity} setRowDensity={setRowDensity} fontFamily={fontFamily} setFontFamily={setFontFamily} fontScale={fontScale} setFontScale={setFontScale} motion={motion} setMotion={setMotion} voiceNews={voiceNews} setVoiceNews={setVoiceNews} ttsVoice={ttsVoice} setTtsVoice={setTtsVoice} ttsRate={ttsRate} setTtsRate={setTtsRate} onOpenHealth={() => { setSettingsOpen(false); setHealthOpen(true); }} />
      <KlineHealthModal open={healthOpen} onClose={() => setHealthOpen(false)} />
      <NewsVoice enabled={voiceNews} voice={ttsVoice} rate={ttsRate} />
      <TradeNotices />
      <div className="toasts">{toasts.map((t, i) => <Toast key={t.alert.id + i} alert={t.alert} value={t.value} onClose={() => setToasts((list) => list.filter((_, j) => j !== i))} />)}</div>
    </div>
  );
}
