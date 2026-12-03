import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { displaySymbol, fmtCompact, fmtPct, fmtPrice, useApp } from "../store";

/** 自选底部的标的速览卡：选中行的 24h 高低/成交额/市值/合约面。 */
export function SymbolDetails() {
  const selectedKey = useApp((s) => s.selectedKey);
  const meta = useApp((s) => s.meta);
  const tick = useApp((s) => (selectedKey ? s.ticks[selectedKey] : undefined));
  const [open, setOpen] = useState(true);
  const item = selectedKey ? meta?.items[selectedKey] : undefined;
  if (!item || !selectedKey) return null;

  const extra: Record<string, any> = tick?.extra || {};
  const rows: [string, string][] = [];
  if (extra.high != null) rows.push(["24h 高", fmtPrice(extra.high)]);
  if (extra.low != null) rows.push(["24h 低", fmtPrice(extra.low)]);
  if (extra.turnover != null) rows.push(["24h 额", `$${fmtCompact(extra.turnover)}`]);
  if (extra.market_cap != null) rows.push(["市值", `$${fmtCompact(extra.market_cap)}`]);
  if (extra.open_interest != null) {
    const notional = Number(extra.open_interest) * Number(tick?.price || 0);
    rows.push(["OI", `$${fmtCompact(notional)}`]);
  }
  if (extra.funding_rate != null) rows.push(["费率", `${(Number(extra.funding_rate) * 100).toFixed(4)}%`]);
  if (extra.mark_price != null) rows.push(["标记", fmtPrice(extra.mark_price)]);
  if (extra.index_price != null) rows.push(["指数", fmtPrice(extra.index_price)]);

  const change = tick?.change_pct;
  return (
    <section className="symbol-details" aria-label="标的详情">
      <button className="sd-head" onClick={() => setOpen((value) => !value)} aria-expanded={open}>
        {open ? <ChevronDown size={11} /> : <ChevronRight size={11} />}
        <b className="sd-sym">{displaySymbol(item)}</b>
        <span className="sd-price">{fmtPrice(tick?.price)}</span>
        <span className={change == null ? "" : change >= 0 ? "up" : "down"}>{fmtPct(change)}</span>
      </button>
      {open && (
        <div className="sd-grid">
          {rows.map(([label, value]) => (
            <span key={label}><i>{label}</i><b>{value}</b></span>
          ))}
        </div>
      )}
    </section>
  );
}
