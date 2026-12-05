import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChartNoAxesCombined, ExternalLink, RefreshCw } from "lucide-react";
import { fetchHistoryNews, refreshHistoryNews, type HistoryNewsItem, type HistoryNewsResult } from "../api";
import type { MetaItem } from "../types";
import { openExternal } from "../external";

const RANGES = [[1, "24h"], [3, "3天"], [7, "7天"], [14, "14天"], [30, "30天"]] as const;

function relative(ts: number): string {
  const seconds = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (seconds < 60) return "刚刚";
  if (seconds < 3600) return `${Math.floor(seconds / 60)}分钟前`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}小时前`;
  return `${Math.floor(seconds / 86400)}天前`;
}

function clock(ts: number): string {
  return new Date(ts * 1000).toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
  });
}

function dayLabel(ts: number): string {
  // groups.day 已是毫秒时间戳，不能再乘 1000。
  return new Date(ts).toLocaleDateString("zh-CN", {
    month: "2-digit", day: "2-digit", weekday: "short",
  });
}

function languageLabel(lang: string): string {
  return lang === "zh" ? "中文" : "EN";
}

function summaryText(row: HistoryNewsItem): string {
  const raw = String(row.summary || "").replace(/\s+/g, " ").trim();
  if (!raw) return "";
  const titlePrefix = row.title.replace(/\s+/g, " ").trim().slice(0, 18).toLowerCase();
  if (titlePrefix && raw.toLowerCase().startsWith(titlePrefix)) return "";
  return raw.slice(0, 260);
}

/** 个股研究页右下方：Google News 历史资讯。 */
export function StockNewsPanel({ item, onLocate }: { item: MetaItem; onLocate?: (publishedAt: number) => void }) {
  const [days, setDays] = useState(30);
  const [lang, setLang] = useState("all");
  const [query, setQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [direct, setDirect] = useState(false);
  const [hideSimilar, setHideSimilar] = useState(false);
  const [items, setItems] = useState<HistoryNewsItem[]>([]);
  const [result, setResult] = useState<HistoryNewsResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [manualBusy, setManualBusy] = useState(false);
  const requestRef = useRef(0);
  const activeSymbol = useRef(item.symbol);
  activeSymbol.current = item.symbol;

  const load = useCallback(async (offset = 0, append = false) => {
    const requestId = ++requestRef.current;
    const symbol = item.symbol;
    setLoading(true);
    setError("");
    try {
      const data = await fetchHistoryNews(symbol, {
        days, limit: 100, offset, lang, q: appliedQuery, direct, hideSimilar,
        name: item.label, market: item.market,
      });
      if (requestId !== requestRef.current || activeSymbol.current !== symbol) return;
      setResult(data);
      setItems(append ? (prev) => [...prev, ...data.items] : data.items);
      setRefreshing(Boolean(data.refreshing));
    } catch (exc) {
      if (requestId !== requestRef.current || activeSymbol.current !== symbol) return;
      setError(exc instanceof Error ? exc.message : "读取失败");
      setItems([]);
    } finally {
      if (requestId === requestRef.current) setLoading(false);
    }
  }, [item.symbol, days, lang, appliedQuery, direct, hideSimilar]);

  useEffect(() => {
    setItems([]);
    setResult(null);
    setError("");
    setQuery("");
    setAppliedQuery("");
    setDays(30);
    setLang("all");
    setDirect(false);
    setHideSimilar(false);
    // 过滤/股票变化由下方 load effect 触发。
  }, [item.symbol]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    // 当前页面每 15 分钟增量检查一次；切换股票/筛选会重置计时。
    const timer = window.setInterval(() => void load(0, false), 15 * 60_000);
    return () => window.clearInterval(timer);
  }, [load]);

  useEffect(() => {
    if (!refreshing) return;
    const timer = window.setTimeout(() => void load(0, false), 3_000);
    return () => window.clearTimeout(timer);
  }, [refreshing, load]);

  useEffect(() => {
    void load(0, false);
  }, [item.symbol, days, lang, direct, hideSimilar, appliedQuery]); // eslint-disable-line react-hooks/exhaustive-deps

  const refresh = async () => {
    setManualBusy(true);
    setError("");
    try {
      await refreshHistoryNews(item.symbol, item.label, item.market);
      setRefreshing(true);
      await load(0, false);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : "刷新失败");
    } finally {
      setManualBusy(false);
    }
  };

  const groups = useMemo(() => {
    const out: { day: number; rows: HistoryNewsItem[] }[] = [];
    for (const row of items) {
      const key = new Date(row.published_at * 1000).setHours(0, 0, 0, 0);
      const last = out[out.length - 1];
      if (!last || last.day !== key) out.push({ day: key, rows: [row] });
      else last.rows.push(row);
    }
    return out;
  }, [items]);

  const count = result?.total ?? items.length;
  const en = result?.en_count ?? 0;
  const zh = result?.zh_count ?? 0;
  const lastSync = result?.refreshing ? "回补中" : result?.last_sync_at ? clock(result.last_sync_at) : "未回补";
  const backfillError = result?.last_error || "";

  return (
    <section className="stock-news" aria-label="个股历史资讯">
      <div className="sn-head">
        <div className="sn-title"><b>历史资讯</b><span>{item.symbol.replace(/USDT.*/i, "")}</span></div>
        <div className="sn-counts"><span>{count} 条</span><span>EN {en}</span><span>中文 {zh}</span><span>{lastSync}</span></div>
        <button className="mini" title="立即检索/更新" onClick={() => void refresh()} disabled={manualBusy}>
          <RefreshCw size={12} className={manualBusy || refreshing ? "spin" : ""} />刷新
        </button>
      </div>
      <div className="sn-tools">
        <div className="seg">
          {RANGES.map(([value, label]) => (
            <button key={value} className={days === value ? "on" : ""} onClick={() => setDays(value)}>{label}</button>
          ))}
        </div>
        <div className="seg">
          {([["all", "全部"], ["en", "英文"], ["zh", "中文"]] as const).map(([value, label]) => (
            <button key={value} className={lang === value ? "on" : ""} onClick={() => setLang(value)}>{label}</button>
          ))}
        </div>
        <label className="sn-check"><input type="checkbox" checked={direct} onChange={(e) => setDirect(e.target.checked)} />仅直接相关</label>
        <label className="sn-check"><input type="checkbox" checked={hideSimilar} onChange={(e) => setHideSimilar(e.target.checked)} />隐藏相似</label>
        <form className="sn-search" onSubmit={(e) => { e.preventDefault(); setAppliedQuery(query); }}>
          <input aria-label="搜索历史资讯" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="关键词" />
          <button className="mini" type="submit">搜索</button>
        </form>
      </div>
      {(error || backfillError) && (
        <div className="sn-error" role="alert">
          {error || `部分时间窗回补失败：${backfillError}`}
          <button className="mini" onClick={() => void load(0, false)}>重试</button>
        </div>
      )}
      <div className="sn-list">
        {loading && items.length === 0 && <div className="sn-empty">正在读取本地历史资讯…</div>}
        {!loading && !error && items.length === 0 && refreshing && <div className="sn-empty">正在回补最近 {days} 天资讯…</div>}
        {!loading && !error && items.length === 0 && !refreshing && <div className="sn-empty">最近 {days} 天暂无相关资讯</div>}
        {groups.map((group) => (
          <div className="sn-day" key={group.day}>
            <div className="sn-day-head">{dayLabel(group.day)}</div>
            {group.rows.map((row) => (
              <article className={`sn-row ${row.id === items[0]?.id ? "latest" : ""}`} key={row.id}>
                <time title={new Date(row.published_at * 1000).toLocaleString("zh-CN", { hour12: false })}>
                  {clock(row.published_at).split(" ")[1]}<em>{relative(row.published_at)}</em>
                </time>
                <div className="sn-main">
                  <a
                    className="sn-link"
                    href={row.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    title={row.title}
                    onClick={(event) => { event.preventDefault(); openExternal(row.url); }}
                  >
                    {row.title}
                  </a>
                  {summaryText(row) && <p className="sn-summary">{summaryText(row)}</p>}
                </div>
                <span className={`sn-lang ${row.lang}`}>{languageLabel(row.lang)}</span>
                {row.source_url ? (
                  <a
                    className="sn-source"
                    href={row.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    title={`打开 ${row.source} 网站`}
                    onClick={(event) => { event.preventDefault(); openExternal(row.source_url || ""); }}
                  >{row.source || "Google News"}</a>
                ) : (
                  <span className="sn-source" title={row.source}>{row.source || "Google News"}</span>
                )}
                {onLocate && <button className="sn-locate" title="在 K 线中定位发布时间" aria-label="在 K 线中定位发布时间" onClick={() => onLocate(row.published_at * 1000)}><ChartNoAxesCombined size={11} /></button>}
                <a
                  className="sn-open"
                  href={row.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  aria-label="打开原文"
                  onClick={(event) => { event.preventDefault(); openExternal(row.url); }}
                ><ExternalLink size={11} /></a>
              </article>
            ))}
          </div>
        ))}
        {items.length < count && (
          <button className="mini sn-more" onClick={() => void load(items.length, true)} disabled={loading}>加载更多（{items.length}/{count}）</button>
        )}
      </div>
    </section>
  );
}
