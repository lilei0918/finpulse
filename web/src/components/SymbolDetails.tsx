import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { displaySymbol, fmtCompact, fmtPct, fmtPrice, useApp } from "../store";

/** 自选底部的标的速览卡：选中行的 24h 高低/成交额/市值/合约面。 */
export function SymbolDetails() {
  const selectedKey = useApp((s) => s.selectedKey);
  const meta = useApp((s) => s.meta);
  const tick = useApp((s) => (selectedKey ? s.ticks[selectedKey] : undefined));
  const [open, setOpen] = useState(false);
  const item = selectedKey ? meta?.items[selectedKey] : undefined;
  if (!item || !selectedKey) return null;

  const extra: Record<string, any> = tick?.extra || {};
  const isStock = item.source === "global_stock" || item.source === "cn_stock";
  const ccy = item.source === "cn_stock"
    ? "¥"
    : extra.currency === "HKD" ? "HK$" : extra.currency === "CNY" ? "¥" : "$";
  const money = (value: number) => `${ccy}${fmtCompact(value)}`;
  const pct = (value: number) => `${Number(value).toFixed(2)}%`;
  const rows: [string, string][] = [];
  if (isStock) {
    // 腾讯报价字段：开/昨收、日内高低、成交、换手、振幅、估值、市值、52 周区间。
    if (extra.open != null) rows.push(["今开", fmtPrice(extra.open)]);
    if (extra.prev_close != null) rows.push(["昨收", fmtPrice(extra.prev_close)]);
    if (extra.high != null) rows.push(["最高", fmtPrice(extra.high)]);
    if (extra.low != null) rows.push(["最低", fmtPrice(extra.low)]);
    if (extra.turnover != null) rows.push(["成交额", money(extra.turnover)]);
    if (extra.volume != null) rows.push(["成交量", fmtCompact(extra.volume)]);
    if (extra.turnover_pct != null && Number(extra.turnover_pct) > 0) rows.push(["换手", pct(extra.turnover_pct)]);
    if (extra.amplitude != null && Number(extra.amplitude) > 0) rows.push(["振幅", pct(extra.amplitude)]);
    if (extra.pe_ttm != null) rows.push(["PE", Number(extra.pe_ttm).toFixed(2)]);
    if (extra.pb != null) rows.push(["PB", Number(extra.pb).toFixed(2)]);
    if (extra.market_cap != null) rows.push(["市值", money(extra.market_cap)]);
    if (extra.float_mcap != null) rows.push(["流通值", money(extra.float_mcap)]);
    if (extra.high_52w != null) rows.push(["52周高", fmtPrice(extra.high_52w)]);
    if (extra.low_52w != null) rows.push(["52周低", fmtPrice(extra.low_52w)]);
  } else {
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
  }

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
