import { useEffect, useMemo, useRef, useState } from "react";
import { X } from "lucide-react";
import { useFocusTrap } from "./useFocusTrap";
import { useApp } from "../store";
import { bucketLabel } from "../marketBuckets";
import { fmtCompact, fmtPct, fmtPrice } from "../store";
import { SESSION_LABEL } from "../types";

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

function quoteTime(value: unknown): string {
  const ms = Number(value);
  if (!Number.isFinite(ms) || ms <= 0) return "时间未知";
  return new Date(ms).toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
  });
}

function stockMarket(info: Record<string, any>): "crypto" | "us" | "cn" | "hk" | "other" {
  const currency = String(info.currency || "").toUpperCase();
  const yahoo = String(info.yahoo || "").toUpperCase();
  if (currency === "HKD" || yahoo.endsWith(".HK")) return "hk";
  if (currency === "CNY" || yahoo.endsWith(".SS") || yahoo.endsWith(".SZ")) return "cn";
  if (currency === "USD" || !currency) return "us";
  return "other";
}

function PremiumCompareCard({ id, row, marketSessions, onOpen }: {
  id: string;
  row: PremiumRow;
  marketSessions: any[] | null;
  onOpen: () => void;
}) {
  const info = row.info || {};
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
        <div className="premium-side-head"><b>正股</b><span>Yahoo Finance</span></div>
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
        <div className="premium-side-head"><b>永续</b><span>Binance</span></div>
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

interface Props {
  open: boolean;
  onClose: () => void;
  tradfiKeys: string[];
  onPick: (key: string) => void;
}

/**
 * 扫描器：把已经算好的派生指标集中成可排序的榜单。
 *
 * 溢价数据来自 `/api/premium-batch`（后端已批量预热），涨跌数据直接读快照里的
 * `change_5m` / `change_pct` / `turnover`，不新增行情链路。
 */
export function ScannerModal({ open, onClose, tradfiKeys, onPick }: Props) {
  const meta = useApp((s) => s.meta);
  const ticks = useApp((s) => s.ticks);
  const marketSessions = useApp((s) => s.marketSessions);
  const [tab, setTab] = useState<"premium" | "movers">("premium");
  const [metric, setMetric] = useState<Metric>("5m");
  const [premium, setPremium] = useState<Record<string, any>>({});
  const [expandedPremium, setExpandedPremium] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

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
        if (warming && attempts < 6) timer = window.setTimeout(load, 2_000);
        else setLoading(false);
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

  useEffect(() => {
    if (tab !== "premium") setExpandedPremium(null);
  }, [tab]);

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
    for (const [key, t] of Object.entries(ticks)) {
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
            <button className={tab === "movers" ? "on" : ""} onClick={() => setTab("movers")}>涨跌榜</button>
          </div>
          {tab === "movers" && (
            <div className="seg">
              {([["5m", "5 分钟"], ["24h", "24 小时"], ["turnover", "成交额"]] as [Metric, string][]).map(([v, label]) => (
                <button key={v} className={metric === v ? "on" : ""} onClick={() => setMetric(v)}>{label}</button>
              ))}
            </div>
          )}
          <span className="scanner-count">
            {tab === "premium" ? `${premiumRows.length} 个可计算` : `${moverRows.length} 个标的`}
          </span>
        </div>

        <div className="scanner-body">
          {tab === "premium" ? (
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
