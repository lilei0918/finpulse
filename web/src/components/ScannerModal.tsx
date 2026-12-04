import { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeftRight, Atom, BadgeDollarSign, Blocks, Bot, BrainCircuit, Cable, Car, Cloud, Coins,
  Cpu, CreditCard, Film, Fuel, Gem, Globe, HeartPulse, Landmark, Layers, LayoutGrid, Orbit,
  Package, PieChart, Pill, Rocket, Server, Shield, ShoppingBag, Sparkles, TrendingUp, X, Zap,
  type LucideIcon,
} from "lucide-react";
import { useFocusTrap } from "./useFocusTrap";
import { useApp } from "../store";
import { marketLabel, primaryOf, subOf } from "../classification";
import { bucketLabel, bucketOf, classificationSymbol } from "../marketBuckets";
import { buildHeatmap, productOfSource, type HeatCell, type HeatBasis, type HeatMarket, type HeatProduct, type HeatWindow } from "../heatmap";
import { HEAT_SECTORS, sectorById, sectorFor } from "../heatSectors";
import { fmtCompact, fmtPct, fmtPrice } from "../store";
import { SESSION_LABEL, type Tick } from "../types";

interface PremiumRow {
  key: string;
  symbol: string;
  label: string;
  premium: number | null;
  indexPremium: number | null;
  contract: number | null;
  stock: number | null;
  info: Record<string, any>;
}

type Metric = "5m" | "24h" | "turnover";

function basisLabel(product: "stock" | "perp" | "spot", basis: HeatBasis): string {
  if (product === "stock") return basis.closed > 0 ? `正股收盘${basis.closed}` : "正股";
  return product === "perp" ? "永续" : "现货";
}

function CellBases({ cell, product }: { cell: HeatCell; product: HeatProduct }) {
  const list: [("stock" | "perp" | "spot"), HeatBasis][] = product === "all"
    ? [["stock", cell.stock], ["perp", cell.perp], ...(cell.spot.total > 0 ? [["spot", cell.spot] as ["spot", HeatBasis]] : [])]
    : [[product, cell[product]]];
  return (
    <>
      {list.map(([kind, basis]) => (
        <span className="heat-basis" key={kind}>
          <i>{basisLabel(kind, basis)}</i>
          <b className={basis.median == null ? "flat" : basis.median >= 0 ? "up" : "down"}>
            {basis.median == null ? "—" : fmtPct(basis.median)}
          </b>
          <small>{basis.total > 0 ? `${basis.valid}/${basis.total}` : "0/0"}</small>
        </span>
      ))}
    </>
  );
}

function quoteTime(value: unknown): string {
  const ms = Number(value);
  if (!Number.isFinite(ms) || ms <= 0) return "时间未知";
  return new Date(ms).toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
  });
}

function sourcePrice(info: Record<string, any>, side: "stock" | "contract"): string {
  return side === "stock" ? "Yahoo Finance" : "Binance";
}

function stockMarket(info: Record<string, any>): "crypto" | "us" | "cn" | "hk" | "other" {
  const currency = String(info.currency || "").toUpperCase();
  const yahoo = String(info.yahoo || "").toUpperCase();
  if (currency === "HKD" || yahoo.endsWith(".HK")) return "hk";
  if (currency === "CNY" || yahoo.endsWith(".SS") || yahoo.endsWith(".SZ")) return "cn";
  if (currency === "USD" || !currency) return "us";
  return "other";
}

function PremiumCompareCard({ id, row, meta, marketSessions, onOpen }: {
  id: string;
  row: PremiumRow;
  meta: any;
  marketSessions: any[] | null;
  onOpen: () => void;
}) {
  const info = row.info || {};
  const item = meta?.items?.[row.key];
  const bucket = stockMarket(info);
  const marketName = info.currency === "KRW" ? "韩国市场" : bucketLabel(bucket);
  const session = marketSessions?.find((entry) => entry.market === bucket)?.session;
  const stockTime = quoteTime(info.stock_quote_time);
  const contractTime = quoteTime(info.contract_quote_time);
  const recvTime = quoteTime(info.contract_recv_time);
  const fetchedTime = quoteTime(info.fetched_at_ms ?? Number(info.fetched_at) * 1000);
  const localPriced = info.price_mode === "local";
  const contractUnit = localPriced ? (info.currency || "HKD") : "USDT";
  const priceType = info.contract_price_type === "mark" ? "标记价" : "最新成交";
  const stockUnit = info.currency || "—";
  const contractTimeLabel = info.contract_time_kind === "mark" ? "标记价时间 mark_ts"
    : info.contract_time_kind === "exchange" ? "成交价时间"
      : "时间未知";
  const fxRate = Number(info.fx_rate);
  const fxText = Number.isFinite(fxRate) ? fxRate.toFixed(4) : "—";
  const fxLabel = info.fx_direction === "direct"
    ? `1 USD = ${fxText} ${info.currency}`
    : info.fx_direction === "invert"
      ? `1 ${info.currency} = ${fxText} USD`
      : "无需汇率";
  const sessionLabel = session ? (SESSION_LABEL[session] || session) : "时段未知";
  return (
    <div id={id} className="premium-compare" role="region" aria-label={`${row.symbol} 正股与永续对照`}
      onClick={(event) => event.stopPropagation()}>
      <div className="premium-side">
        <div className="premium-side-head"><b>正股</b><span>{sourcePrice(info, "stock")}</span></div>
        <strong className="premium-side-price">{fmtPrice(info.stock_price)} <i>{stockUnit}</i></strong>
        {localPriced
          ? <div className="premium-kv"><span>比较口径</span><b>同一 {stockUnit} 价格</b></div>
          : <div className="premium-kv"><span>折算</span><b>{fmtPrice(info.stock_usdt)} USDT</b></div>}
        {!localPriced && <div className="premium-kv"><span>汇率</span><b>{fxLabel}</b></div>}
        <div className="premium-kv"><span>Yahoo 分钟线</span><b>{stockTime}</b></div>
        <div className="premium-kv"><span>本机取数</span><b>{fetchedTime}</b></div>
        <div className="premium-kv"><span>市场时段</span><b>{marketName} · {sessionLabel}</b></div>
      </div>
      <div className="premium-side">
        <div className="premium-side-head"><b>永续</b><span>{sourcePrice(info, "contract")}</span></div>
        <strong className="premium-side-price">{fmtPrice(info.contract_price)} <i>{contractUnit}</i></strong>
        <div className="premium-kv"><span>价格类型</span><b>{priceType}</b></div>
        <div className="premium-kv"><span>{contractTimeLabel}</span><b>{contractTime}</b></div>
        <div className="premium-kv"><span>接收时间</span><b>{recvTime}</b></div>
        <div className="premium-kv"><span>口径</span><b>{localPriced ? "港币直接计价" : "USDT 换算价"}</b></div>
      </div>
      <div className="premium-compare-foot">
        <span className={`premium-number ${(row.premium ?? 0) >= 0 ? "up" : "down"}`}>溢价 {fmtPct(row.premium)}</span>
        <span className="dim">按 {info.yahoo || "Yahoo"} · {info.quote_time_unit === "ms" ? "毫秒" : "—"}</span>
        <button className="mini" onClick={onOpen}>打开当前图</button>
      </div>
    </div>
  );
}

const HEAT_ICONS: Record<string, LucideIcon> = {
  bitcoin: BadgeDollarSign, cpu: Cpu, cloud: Cloud, brain: BrainCircuit, server: Server,
  cable: Cable, shield: Shield, blocks: Blocks, sparkles: Sparkles, zap: Zap, atom: Atom,
  fuel: Fuel, gem: Gem, globe: Globe, film: Film, shopping: ShoppingBag, car: Car,
  bank: Landmark, card: CreditCard, exchange: ArrowLeftRight, coins: Coins, rocket: Rocket,
  bot: Bot, orbit: Orbit, pill: Pill, heart: HeartPulse, pie: PieChart, layers: Layers,
  trend: TrendingUp, package: Package, currency: Coins, grid: LayoutGrid,
};

interface Props {
  open: boolean;
  onClose: () => void;
  tradfiKeys: string[];
  watchKeys: string[];
  onPick: (key: string) => void;
}

/**
 * 扫描器：把已经算好的派生指标集中成可排序的榜单。
 *
 * 溢价数据来自 `/api/premium-batch`（后端已批量预热），异动数据直接读快照里的
 * `change_5m` / `change_pct` / `turnover`，不新增行情链路。
 */
export function ScannerModal({ open, onClose, tradfiKeys, watchKeys, onPick }: Props) {
  const meta = useApp((s) => s.meta);
  const [tab, setTab] = useState<"premium" | "movers" | "heatmap">("premium");
  // 热力图不订阅 ticks；只在 tab 可见时按固定间隔读取共享快照。
  const ticks = useApp((s) => (tab === "premium" || tab === "movers" ? s.ticks : null));
  const [heatSnapshot, setHeatSnapshot] = useState<Record<string, Tick>>({});
  const [heatFeed, setHeatFeed] = useState({ connected: false, snapshotAt: 0 });
  const [heatMarket, setHeatMarket] = useState<HeatMarket>("all");
  const [heatProduct, setHeatProduct] = useState<HeatProduct>("all");
  const [heatWindow, setHeatWindow] = useState<HeatWindow>("24h");
  const [selectedIndustry, setSelectedIndustry] = useState<string | null>(null);
  const [metric, setMetric] = useState<Metric>("5m");
  const [premium, setPremium] = useState<Record<string, any>>({});
  const [expandedPremium, setExpandedPremium] = useState<string | null>(null);
  const marketSessions = useApp((s) => s.marketSessions);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (tab !== "heatmap") return;
    const read = () => {
      const state = useApp.getState();
      setHeatSnapshot(state.ticks);
      setHeatFeed({ connected: state.connected, snapshotAt: state.snapshotAt });
    };
    read();
    const timer = window.setInterval(read, 1000);
    return () => window.clearInterval(timer);
  }, [tab]);

  useEffect(() => {
    if (!open || tab !== "premium") return;
    let alive = true;
    let timer: number | undefined;
    let attempts = 0;
    setLoading(true);
    setPremium({});
    setExpandedPremium(null);
    setError("");
    const load = async () => {
      attempts += 1;
      try {
        const r = await fetch("/api/premium-batch", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ keys: tradfiKeys.slice(0, 400) }),
        });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const d = await r.json();
        if (!alive) return;
        setPremium(d.items || {});
        setError("");
        const items = Object.values(d.items || {}) as Array<{ available?: boolean; reason?: string }>;
        const warming = items.length === 0 || items.some((item) => item.reason === "warming");
        if (warming && attempts < 6) {
          timer = window.setTimeout(load, 2_000);
        } else {
          setLoading(false);
        }
      } catch (e) {
        if (!alive) return;
        setError(String(e));
        if (attempts < 6) timer = window.setTimeout(load, 2_000);
        else setLoading(false);
      }
    };
    timer = window.setTimeout(load, 60);
    return () => {
      alive = false;
      if (timer) window.clearTimeout(timer);
    };
  }, [open, tab, tradfiKeys]);

  const premiumRows = useMemo<PremiumRow[]>(() => {
    if (!meta) return [];
    const rows: PremiumRow[] = [];
    for (const [key, info] of Object.entries(premium)) {
      if (!info?.available) continue;
      const item = meta.items[key];
      rows.push({
        key,
        symbol: info.symbol || item?.symbol || key,
        label: item?.label || key,
        premium: info.premium_pct ?? null,
        indexPremium: info.index_premium_pct ?? null,
        contract: info.contract_price ?? null,
        stock: info.stock_usdt ?? null,
        info,
      });
    }
    return rows.sort((a, b) => (b.premium ?? -1e9) - (a.premium ?? -1e9));
  }, [premium, meta]);

  const moverRows = useMemo(() => {
    const rows: { key: string; symbol: string; label: string; five: number | null; day: number | null; turnover: number }[] = [];
    for (const [key, t] of Object.entries(ticks ?? {})) {
      if (t.price == null) continue;
      const item = meta?.items[key];
      if (!item || item.hidden) continue;
      rows.push({
        key,
        symbol: item.symbol,
        label: item.label,
        five: t.extra?.change_5m ?? null,
        day: t.change_pct ?? null,
        turnover: Number(t.extra?.turnover || 0),
      });
    }
    const value = (r: typeof rows[number]) => metric === "5m" ? (r.five ?? -1e9)
      : metric === "24h" ? (r.day ?? -1e9) : r.turnover;
    return rows.sort((a, b) => value(b) - value(a)).slice(0, 120);
  }, [ticks, meta, metric]);

  const heatCells = useMemo(() => {
    if (tab !== "heatmap" || !meta) return [];
    const categories = HEAT_SECTORS.map((sector) => sector.id);
    const inputs = watchKeys.flatMap((key) => {
      const item = meta.items[key];
      if (!item || item.hidden) return [];
      const symbol = classificationSymbol(item.symbol || item.key);
      const sector = sectorFor(primaryOf(symbol), subOf(symbol));
      return [{
        key,
        symbol: item.symbol,
        label: item.label,
        category: sector.id,
        market: bucketOf(item),
        product: productOfSource(item.source, item.symbol),
      }];
    });
    const live = heatFeed.connected && heatFeed.snapshotAt > 0;
    return buildHeatmap(inputs, heatSnapshot, heatWindow, heatMarket, heatProduct, categories, live);
  }, [tab, meta, heatSnapshot, heatFeed, watchKeys, heatWindow, heatMarket, heatProduct]);
  const heatSummary = useMemo(() => {
    const basis = heatCells.flatMap((cell) => {
      if (heatProduct === "stock") return [cell.stock];
      if (heatProduct === "perp") return [cell.perp];
      if (heatProduct === "spot") return [cell.spot];
      return [cell.stock, cell.perp, cell.spot];
    });
    return {
      valid: basis.reduce((sum, item) => sum + item.valid, 0),
      total: basis.reduce((sum, item) => sum + item.total, 0),
    };
  }, [heatCells, heatProduct]);
  const selectedCell = selectedIndustry ? heatCells.find((cell) => cell.id === selectedIndustry) : null;

  const panelRef = useRef<HTMLDivElement>(null);
  useFocusTrap(panelRef, open);

  if (!open) return null;

  return (
    <div className="modal" onClick={onClose}>
      <div className="modal-panel scanner-panel" ref={panelRef} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h3>扫描器</h3>
          <button className="icon-btn" aria-label="关闭扫描器" title="关闭" onClick={onClose}><X size={14} /></button>
        </div>
        <div className="scanner-tools">
          <div className="seg">
            <button className={tab === "premium" ? "on" : ""} onClick={() => setTab("premium")}>正股溢价</button>
            <button className={tab === "movers" ? "on" : ""} onClick={() => setTab("movers")}>异动</button>
            <button className={tab === "heatmap" ? "on" : ""} onClick={() => setTab("heatmap")}>热力图</button>
          </div>
          {tab === "movers" && (
            <div className="seg">
              {([["5m", "5 分钟"], ["24h", "24 小时"], ["turnover", "成交额"]] as [Metric, string][]).map(([v, label]) => (
                <button key={v} className={metric === v ? "on" : ""} onClick={() => setMetric(v)}>{label}</button>
              ))}
            </div>
          )}
          {tab === "heatmap" && (
            <>
              <select className="select-mini" aria-label="市场" value={heatMarket} onChange={(e) => { setHeatMarket(e.target.value as HeatMarket); setSelectedIndustry(null); }}>
                <option value="all">全部市场</option><option value="us">美股</option><option value="cn">A股</option>
                <option value="hk">港股</option><option value="crypto">加密</option><option value="other">其他</option>
              </select>
              <select className="select-mini" aria-label="产品类型" value={heatProduct} onChange={(e) => { setHeatProduct(e.target.value as HeatProduct); setSelectedIndustry(null); }}>
                <option value="all">全部产品</option><option value="stock">正股</option><option value="perp">永续</option><option value="spot">现货</option>
              </select>
              <div className="seg">
                <button className={heatWindow === "5m" ? "on" : ""} onClick={() => setHeatWindow("5m")}>5m</button>
                <button className={heatWindow === "24h" ? "on" : ""} onClick={() => setHeatWindow("24h")}>24h</button>
              </div>
            </>
          )}
          <span className="scanner-count">
            {tab === "premium" ? `${premiumRows.length} 个可计算`
              : tab === "movers" ? `${moverRows.length} 个标的`
                : `${heatSummary.valid}/${heatSummary.total} 有效报价`}
          </span>
        </div>

        <div className="scanner-body">
          {tab === "heatmap" ? (
            <div className="heatmap-wrap">
              <div className="heatmap-meta">
                当前观察池 {watchKeys.length} 个标的 · 行业格固定分类顺序 ·{" "}
                {heatWindow === "5m"
                  ? "5m 同窗涨跌；仅 live 样本计入"
                  : "正股=当日/上一收盘，永续=滚动 24h；分开着色与覆盖"}
                {!(heatFeed.connected && heatFeed.snapshotAt > 0) && (
                  <b className="heat-cache">
                    {heatFeed.connected ? "已重连，等待新快照；当前显示缓存" : "行情连接断开，显示缓存；实时覆盖暂不计"}
                  </b>
                )}
              </div>
              <div className="heatmap-grid">
                {heatCells.map((cell) => {
                  const sector = sectorById(cell.id);
                  const Icon = HEAT_ICONS[sector.icon] || LayoutGrid;
                  return (
                    <button
                      key={cell.id}
                      className={`heat-cell ${selectedIndustry === cell.id ? "on" : ""}`}
                      onClick={() => setSelectedIndustry(selectedIndustry === cell.id ? null : cell.id)}
                      title={`${sector.name} · ${heatWindow} 分产品口径`}
                    >
                      <span className="heat-head">
                        <span className="heat-icon" style={{ color: sector.color, background: `color-mix(in srgb, ${sector.color} 16%, transparent)` }}>
                          <Icon size={12} />
                        </span>
                        <span className="heat-name">{sector.name}</span>
                      </span>
                      <CellBases cell={cell} product={heatProduct} />
                    </button>
                  );
                })}
              </div>
              {selectedCell && (
                <div className="heat-detail">
                  <div className="heat-detail-head">
                    <b>{sectorById(selectedCell.id).name}</b>
                    <CellBases cell={selectedCell} product={heatProduct} />
                    <button className="icon-btn" aria-label="关闭成分" title="关闭成分" onClick={() => setSelectedIndustry(null)}><X size={13} /></button>
                  </div>
                  {selectedCell.rows.length === 0 && <div className="scanner-empty">当前筛选下暂无标的</div>}
                  {selectedCell.rows.map((row) => (
                    <button className="heat-component" key={row.key} onClick={() => { onPick(row.key); onClose(); }}>
                      <span className="scanner-sym">{row.symbol}<em>{row.label}</em></span>
                      <span className={`num mono ${row.change == null ? "dim" : row.change >= 0 ? "up" : "down"}`}>
                        {row.change == null ? "无有效报价" : `${row.cached ? "缓存 " : ""}${fmtPct(row.change)}`}
                      </span>
                      <span className="dim">
                        {row.cached ? "缓存" : row.valid ? `${row.product === "stock" ? "正股" : row.product === "perp" ? "永续" : "现货"}${row.closed ? "·收盘" : ""}` : "—"}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          ) : tab === "premium" ? (
            <>
              <div className="scanner-row head premium">
                <span>标的</span><span className="num">合约价</span><span className="num">正股价</span><span className="num">溢价</span><span className="num">对照</span>
              </div>
              {loading && premiumRows.length === 0 && <div className="scanner-empty">正在预热正股行情…</div>}
              {!loading && premiumRows.length === 0 && (
                <div className="scanner-empty">{error || "暂无可用溢价：正股行情预热中或当前无 TradFi 标的"}</div>
              )}
              {premiumRows.map((r) => (
                <div className="scanner-row premium" key={r.key} onClick={() => { onPick(r.key); onClose(); }}>
                  <span className="scanner-sym">{r.symbol}<em>{r.label}</em></span>
                  <span className="num mono">{fmtPrice(r.contract)}</span>
                  <span className="num mono dim">{fmtPrice(r.stock)}</span>
                  <span className={`num mono ${(r.premium ?? 0) >= 0 ? "up" : "down"}`}>{fmtPct(r.premium)}</span>
                  <button
                    className="mini premium-toggle"
                    aria-expanded={expandedPremium === r.key}
                    aria-controls={`premium-compare-${r.key}`}
                    onClick={(event) => { event.stopPropagation(); setExpandedPremium(expandedPremium === r.key ? null : r.key); }}
                  >{expandedPremium === r.key ? "收起" : "对照"}</button>
                  {expandedPremium === r.key && (
                    <PremiumCompareCard
                      id={`premium-compare-${r.key}`}
                      row={r}
                      meta={meta}
                      marketSessions={marketSessions}
                      onOpen={() => { onPick(r.key); onClose(); }}
                    />
                  )}
                </div>
              ))}
            </>
          ) : (
            <>
              <div className="scanner-row head">
                <span>标的</span><span className="num">5 分钟</span><span className="num">24 小时</span><span className="num">成交额</span>
              </div>
              {moverRows.length === 0 && <div className="scanner-empty">还没有足够的行情，稍等几秒</div>}
              {moverRows.map((r) => (
                <div className="scanner-row" key={r.key} onClick={() => { onPick(r.key); onClose(); }}>
                  <span className="scanner-sym">{r.symbol}<em>{r.label}</em></span>
                  <span className={`num mono ${(r.five ?? 0) >= 0 ? "up" : "down"}`}>{r.five == null ? "—" : fmtPct(r.five)}</span>
                  <span className={`num mono ${(r.day ?? 0) >= 0 ? "up" : "down"}`}>{fmtPct(r.day)}</span>
                  <span className="num mono dim">{fmtCompact(r.turnover)}</span>
                </div>
              ))}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
