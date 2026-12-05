import { useEffect, useMemo, useState } from "react";
import { fetchStockProfile, type StockProfile } from "../api";
import { classificationFor, primaryOf, subOf } from "../classification";
import { classificationSymbol } from "../marketBuckets";
import { infoFor } from "../info";
import { sectorFor } from "../heatSectors";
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
  const symbol = classificationSymbol(item.symbol || item.key);
  const classification = classificationFor(symbol);
  const sector = sectorFor(primaryOf(symbol), subOf(symbol));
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
  const quoteRows: [string, string][] = [];
  const valuationRows: [string, string][] = [];
  const contractRows: [string, string][] = [];
  if (isStock) {
    if (extra.open != null) quoteRows.push(["今开", fmtPrice(extra.open)]);
    if (extra.prev_close != null) quoteRows.push(["昨收", fmtPrice(extra.prev_close)]);
    if (extra.high != null) quoteRows.push(["最高", fmtPrice(extra.high)]);
    if (extra.low != null) quoteRows.push(["最低", fmtPrice(extra.low)]);
    if (extra.turnover != null) quoteRows.push(["成交额", money(extra.turnover, currency)]);
    if (extra.volume != null) quoteRows.push(["成交量", fmtCompact(extra.volume)]);
    if (extra.turnover_pct != null) quoteRows.push(["换手率", pct(extra.turnover_pct)]);
    if (extra.amplitude != null) quoteRows.push(["振幅", pct(extra.amplitude)]);
    if (extra.market_cap != null) valuationRows.push(["总市值", money(extra.market_cap, currency)]);
    if (extra.float_mcap != null) valuationRows.push(["流通市值", money(extra.float_mcap, currency)]);
    if (extra.pe_ttm != null) valuationRows.push(["PE(TTM)", Number(extra.pe_ttm).toFixed(2)]);
    if (extra.pb != null) valuationRows.push(["PB", Number(extra.pb).toFixed(2)]);
  } else {
    if (extra.high != null) contractRows.push(["24h高", fmtPrice(extra.high)]);
    if (extra.low != null) contractRows.push(["24h低", fmtPrice(extra.low)]);
    if (extra.turnover != null) contractRows.push(["24h成交额", money(extra.turnover, "USD")]);
    if (extra.market_cap != null) contractRows.push(["市值", money(extra.market_cap, "USD")]);
    if (extra.open_interest != null) contractRows.push(["OI", fmtCompact(Number(extra.open_interest) * price)]);
    if (extra.funding_rate != null) contractRows.push(["资金费率", `${(Number(extra.funding_rate) * 100).toFixed(4)}%`]);
    if (extra.mark_price != null) contractRows.push(["标记价", fmtPrice(extra.mark_price)]);
    if (extra.index_price != null) contractRows.push(["指数价", fmtPrice(extra.index_price)]);
  }
  const related = classification?.related_symbols || [];
  const brief = profile?.brief || infoFor(item.symbol)?.brief || item.label || "暂无简介";
  const industry = profile?.industry || `${classification?.primary_category || sector.name} / ${classification?.sub_category || "—"}`;
  const quoteTime = tick?.ts_exchange
    ? new Date(tick.ts_exchange).toLocaleString("zh-CN", { hour12: false })
    : "时间未知";
  const changeClass = tick?.change_pct == null ? "" : tick.change_pct >= 0 ? "up" : "down";

  return (
    <section className="instrument-details" aria-label="标的详细信息">
      <header className="id-head">
        <span className="heat-icon" style={{ color: sector.color }}><SectorIcon size={14} /></span>
        <div className="id-identity">
          <b>{item.label || item.symbol}</b>
          <span className="id-code">{item.symbol}</span>
          <span className="id-sector">{sector.name}</span>
        </div>
        <div className="id-quote">
          <b className="id-price-value">{fmtPrice(tick?.price)}</b>
          <span className={changeClass}>{fmtPct(tick?.change_pct)}</span>
        </div>
      </header>
      <div className="id-top">
        <p className="id-line" title={brief}><i>简况</i><span>{brief}</span></p>
        <p className="id-line" title={industry}><i>行业</i><span>{industry}</span></p>
        {position52 != null && (
          <div className="id-52w">
            <span>52周位置</span>
            <div className="id-52w-track"><i style={{ left: `${position52}%` }} /></div>
            <small>{fmtPrice(low52)} — {fmtPrice(high52)}</small>
          </div>
        )}
        <p className="id-line" title={concepts.join(" · ")}><i>概念</i><span>{concepts.length ? concepts.join(" · ") : "暂无概念标签"}</span></p>
        <p className="id-price"><i>价格</i><b>{fmtPrice(tick?.price)}</b><span className={changeClass}>{fmtPct(tick?.change_pct)}</span><em>{quoteSource} · {quoteTime}</em></p>
      </div>
      <div className="id-groups">
        {quoteRows.length > 0 && (
          <section className="id-group">
            <h4>行情</h4>
            <div className="id-grid">{quoteRows.map(([label, value]) => <span key={label}><i>{label}</i><b>{value}</b></span>)}</div>
          </section>
        )}
        {valuationRows.length > 0 && (
          <section className="id-group">
            <h4>估值</h4>
            <div className="id-grid">{valuationRows.map(([label, value]) => <span key={label}><i>{label}</i><b>{value}</b></span>)}</div>
          </section>
        )}
        {contractRows.length > 0 && (
          <section className="id-group">
            <h4>合约</h4>
            <div className="id-grid">{contractRows.map(([label, value]) => <span key={label}><i>{label}</i><b>{value}</b></span>)}</div>
          </section>
        )}
        {(profile?.listing_date || profile?.employees || related.length > 0) && (
          <section className="id-group id-company">
            <h4>资料</h4>
            {profile?.listing_date && <p><i>上市</i><span>{profile.listing_date}{profile.employees ? ` · 员工 ${profile.employees}` : ""}{profile.region ? ` · ${profile.region}` : ""}</span></p>}
            {related.length > 0 && <p><i>相关</i><span>{related.join(" · ")}</span></p>}
          </section>
        )}
        {quoteRows.length + valuationRows.length + contractRows.length === 0 && !profile?.listing_date && !related.length && (
          <div className="dim id-no-data">暂无额外行情字段</div>
        )}
      </div>
    </section>
  );
}
