import { useEffect, useMemo, useState } from "react";
import { classificationFor } from "../classification";
import { fetchStockProfile, type StockProfile } from "../api";
import { classificationSymbol } from "../marketBuckets";
import { infoFor } from "../info";
import { sectorFor } from "../heatSectors";
import { primaryOf, subOf, marketLabel } from "../classification";
import { fmtCompact, fmtPct, fmtPrice, useTick } from "../store";
import { heatIcon } from "../heatIcons";
import type { MetaItem } from "../types";

function money(value: unknown, currency: string): string {
  const number = Number(value);
  if (!Number.isFinite(number) || number <= 0) return "—";
  const symbol = currency === "CNY" ? "¥" : currency === "HKD" ? "HK$" : "$";
  return `${symbol}${fmtCompact(number)}`;
}

function pct(value: unknown): string {
  const number = Number(value);
  return Number.isFinite(number) ? `${number.toFixed(2)}%` : "—";
}

/** 热力图工作区右侧图下方的个股/合约详情。 */
export function InstrumentDetails({ item }: { item: MetaItem }) {
  const tick = useTick(item.key);
  const extra: Record<string, any> = tick?.extra || {};
  const classification = classificationFor(classificationSymbol(item.symbol || item.key));
  const sector = sectorFor(primaryOf(classificationSymbol(item.symbol || item.key)), subOf(classificationSymbol(item.symbol || item.key)));
  const SectorIcon = heatIcon(sector.icon);
  const isStock = item.source === "global_stock" || item.source === "cn_stock" || item.source === "futu";
  const currency = item.source === "cn_stock" ? "CNY" : String(extra.currency || "USD");
  const quoteSource = item.source === "global_stock" || item.source === "cn_stock" ? "腾讯报价" : tick?.source || "—";
  const [profile, setProfile] = useState<StockProfile | null>(null);
  useEffect(() => {
    setProfile(null);
    if (item.market !== "cn" && item.market !== "hk") return;
    let alive = true;
    fetchStockProfile(item.symbol, item.market).then((data) => {
      if (alive && data.available) setProfile(data);
    });
    return () => { alive = false; };
  }, [item.symbol, item.market]);
  const concepts = useMemo(() => {
    const list = [...(profile?.concepts || []), ...(classification?.theme_tags || [])];
    return [...new Set(list.filter(Boolean))];
  }, [profile, classification]);
  const price = Number(tick?.price ?? 0);
  const high52 = Number(extra.high_52w);
  const low52 = Number(extra.low_52w);
  const position52 = Number.isFinite(high52) && Number.isFinite(low52) && high52 > low52 && price > 0
    ? Math.max(0, Math.min(100, ((price - low52) / (high52 - low52)) * 100))
    : null;
  const rows: [string, string][] = [];
  if (isStock) {
    if (extra.open != null) rows.push(["今开", fmtPrice(extra.open)]);
    if (extra.prev_close != null) rows.push(["昨收", fmtPrice(extra.prev_close)]);
    if (extra.high != null) rows.push(["最高", fmtPrice(extra.high)]);
    if (extra.low != null) rows.push(["最低", fmtPrice(extra.low)]);
    if (extra.market_cap != null) rows.push(["总市值", money(extra.market_cap, currency)]);
    if (extra.float_mcap != null) rows.push(["流通市值", money(extra.float_mcap, currency)]);
    if (extra.pe_ttm != null) rows.push(["PE(TTM)", Number(extra.pe_ttm).toFixed(2)]);
    if (extra.pb != null) rows.push(["PB", Number(extra.pb).toFixed(2)]);
    if (extra.high_52w != null) rows.push(["52周高", fmtPrice(extra.high_52w)]);
    if (extra.low_52w != null) rows.push(["52周低", fmtPrice(extra.low_52w)]);
    if (extra.turnover != null) rows.push(["成交额", money(extra.turnover, currency)]);
    if (extra.volume != null) rows.push(["成交量", fmtCompact(extra.volume)]);
    if (extra.turnover_pct != null) rows.push(["换手率", pct(extra.turnover_pct)]);
    if (extra.amplitude != null) rows.push(["振幅", pct(extra.amplitude)]);
  } else {
    if (extra.high != null) rows.push(["24h高", fmtPrice(extra.high)]);
    if (extra.low != null) rows.push(["24h低", fmtPrice(extra.low)]);
    if (extra.turnover != null) rows.push(["24h成交额", money(extra.turnover, "USD")]);
    if (extra.market_cap != null) rows.push(["市值", money(extra.market_cap, "USD")]);
    if (extra.open_interest != null) rows.push(["OI", `${fmtCompact(Number(extra.open_interest) * price)}`]);
    if (extra.funding_rate != null) rows.push(["资金费率", `${(Number(extra.funding_rate) * 100).toFixed(4)}%`]);
    if (extra.mark_price != null) rows.push(["标记价", fmtPrice(extra.mark_price)]);
    if (extra.index_price != null) rows.push(["指数价", fmtPrice(extra.index_price)]);
  }
  const related = classification?.related_symbols || [];
  return (
    <section className="instrument-details" aria-label="标的详细信息">
      <div className="id-head">
        <span className="heat-icon" style={{ color: sector.color }}><SectorIcon size={13} /></span>
        <b>{item.label || item.symbol}</b>
        <span className="dim">{item.symbol}</span>
        <span className="id-sector">{sector.name}</span>
        <span className={tick?.change_pct == null ? "" : tick?.change_pct >= 0 ? "up" : "down"}>{fmtPct(tick?.change_pct)}</span>
        <span className="id-source">{isStock ? marketLabel(item.market.toUpperCase()) : "永续/合约"} · {quoteSource}{profile ? ` · ${profile.source}` : ""}</span>
      </div>
      <div className="id-body">
        <div className="id-top">
          <p title={profile?.source ? `${profile.source} 公司资料` : undefined}><b>简况</b>{profile?.brief || infoFor(item.symbol)?.brief || item.label || "暂无简介"}</p>
          <p><b>行业</b>{profile?.industry || `${classification?.primary_category || sector.name} / ${classification?.sub_category || "—"}`}</p>
          {position52 != null && (
            <div className="id-52w">
              <span>52周位置</span>
              <div className="id-52w-track"><i style={{ left: `${position52}%` }} /></div>
              <small>{fmtPrice(low52)} — {fmtPrice(high52)}</small>
            </div>
          )}
          <p><b>概念</b>{concepts.length ? concepts.join(" · ") : "暂无概念标签"}</p>
          <p className="id-price"><b>价格</b>{fmtPrice(tick?.price)}<span className="dim"> · {tick?.source || "—"} · {tick?.ts_exchange ? new Date(tick.ts_exchange).toLocaleString("zh-CN", { hour12: false }) : "时间未知"}</span></p>
        </div>
        <div className="id-bottom">
          {(profile?.listing_date || profile?.employees) && (
            <p><b>上市</b>{profile.listing_date || "—"}{profile.employees ? ` · 员工 ${profile.employees}` : ""}{profile.region ? ` · ${profile.region}` : ""}</p>
          )}
          {related.length > 0 && <p><b>相关</b>{related.join(" · ")}</p>}
          <div className="id-grid">
            {rows.map(([label, value]) => <span key={label}><i>{label}</i><b>{value}</b></span>)}
            {rows.length === 0 && <span className="dim">暂无额外行情字段</span>}
          </div>
        </div>
      </div>
    </section>
  );
}
