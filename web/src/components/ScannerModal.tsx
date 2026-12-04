import { useEffect, useMemo, useRef, useState } from "react";
import { X } from "lucide-react";
import { useFocusTrap } from "./useFocusTrap";
import { useApp } from "../store";
import { fmtCompact, fmtPct, fmtPrice } from "../store";

interface PremiumRow {
  key: string;
  symbol: string;
  label: string;
  premium: number | null;
  indexPremium: number | null;
  contract: number | null;
  stock: number | null;
}

type Metric = "5m" | "24h" | "turnover";

interface Props {
  open: boolean;
  onClose: () => void;
  tradfiKeys: string[];
  onPick: (key: string) => void;
}

/**
 * 扫描器：把已经算好的派生指标集中成可排序的榜单。
 *
 * 溢价数据来自 `/api/premium-batch`（后端已批量预热），异动数据直接读快照里的
 * `change_5m` / `change_pct` / `turnover`，不新增行情链路。
 */
export function ScannerModal({ open, onClose, tradfiKeys, onPick }: Props) {
  const meta = useApp((s) => s.meta);
  const ticks = useApp((s) => s.ticks);
  const [tab, setTab] = useState<"premium" | "movers">("premium");
  const [metric, setMetric] = useState<Metric>("5m");
  const [premium, setPremium] = useState<Record<string, any>>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!open || tab !== "premium") return;
    let alive = true;
    setLoading(true);
    const timer = window.setTimeout(async () => {
      try {
        const r = await fetch("/api/premium-batch", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ keys: tradfiKeys.slice(0, 400) }),
        });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const d = await r.json();
        if (alive) { setPremium(d.items || {}); setError(""); }
      } catch (e) {
        if (alive) setError(String(e));
      } finally {
        if (alive) setLoading(false);
      }
    }, 60);
    return () => { alive = false; window.clearTimeout(timer); };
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
            <button className={tab === "movers" ? "on" : ""} onClick={() => setTab("movers")}>异动</button>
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
              <div className="scanner-row head">
                <span>标的</span><span className="num">合约价</span><span className="num">正股价</span><span className="num">溢价</span>
              </div>
              {loading && premiumRows.length === 0 && <div className="scanner-empty">正在预热正股行情…</div>}
              {!loading && premiumRows.length === 0 && (
                <div className="scanner-empty">{error || "暂无可用溢价：正股行情预热中或当前无 TradFi 标的"}</div>
              )}
              {premiumRows.map((r) => (
                <div className="scanner-row" key={r.key} onClick={() => { onPick(r.key); onClose(); }}>
                  <span className="scanner-sym">{r.symbol}<em>{r.label}</em></span>
                  <span className="num mono">{fmtPrice(r.contract)}</span>
                  <span className="num mono dim">{fmtPrice(r.stock)}</span>
                  <span className={`num mono ${(r.premium ?? 0) >= 0 ? "up" : "down"}`}>{fmtPct(r.premium)}</span>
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
